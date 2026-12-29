"""Distâncias entre a alta tensão (TS) e a baixa tensão (LV) da placa, medidas no cobre.

Quatro distâncias, entre cobre de um lado e do outro:

- no ar (clearance): a direito, na mesma face;
- pela superfície (creepage): o caminho mais curto pelas faces da placa, à volta dos rasgos e dos furos com
  pelo menos `RASGO_MM` de largura e pelos bordos de uma face para a outra. A máscara de solda não conta;
- dentro da placa: na mesma camada interior;
- através da placa: entre camadas, pela profundidade de cada uma no empilhamento.

Cobre que não é de lado nenhum (sem net, ou de uma net que não se liga a nada) é metal no caminho: atravessa-se
sem somar distância, como manda o pior caso.

O lado TS começa nas nets com nome de alta tensão (`TS_POS`, `HV-`, `DC_LINK`...), ou nas do `.pcb_sim`, e
espalha-se pelas peças que não isolam (resistências, fusíveis, díodos, transístores). Uma peça com pinos dos dois
lados é uma barreira, e o que ela isola por dentro não se vê no cobre.

Os limites são os da Formula Student (`FAIXAS`), ou os do `[isolamento]` do `.pcb_sim`.
"""

from __future__ import annotations

import fnmatch
import heapq
import math
import re
import threading
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .biblioteca import _natural, nao_montado
from .cobre import Cap, Cobre
from .nomes import _palavras, e_massa, escrita, nome, tensao

RASGO_MM = 1.5  # largura mínima de um rasgo ou furo para contar no caminho pela superfície
# Tensão máxima do TS (V) -> no ar, pela superfície e com revestimento (mm)
FAIXAS = ((50, 1.0, 4.0, 1.0), (150, 1.0, 5.0, 1.0), (300, 1.5, 10.0, 2.0), (600, 3.0, 20.0, 4.0))
FONTE = "Formula Student Rules 2027 v1.1, EV 4.3.6 (tabela 3)"
V_MAX_FS = 600.0  # EV 4.1.1: o máximo que as regras deixam
LV_MAX_V = 60.0
BORDO_MM = 0.5  # passo dos pontos do bordo por onde se passa de uma face para a outra
SALTO_MM = 5.0  # entre dois bocados de cobre sem net só se contam saltos até aqui
JUNTOS_MM = 5.0  # dois sítios a menos do que isto contam como um
_TS = re.compile(r"(?:TS|HV|HVDC|DCLINK|DCBUS|TRACTION|TRACAO)(?:P|N|POS|NEG|PLUS|MINUS|OUT|IN|VEH|BAT|ACC)?\d*")
_POLO = frozenset("P N POS NEG PLUS MINUS OUT IN DC BUS LINK VEH BAT ACC".split())
_CONDUZEM = frozenset("npn pnp nmos pmos jumper resistencia fusivel diodo led bobine botao interruptor protecao potenciometro".split())
_ISOLAM = frozenset("opto rele conector mcu mecanico".split())  # também não passam: os CIs com pinos dos dois lados


@dataclass
class Limites:
    ar: float
    superficie: float
    interior: float
    tensao_v: float
    suposta: bool  # não há `tensao_v` no .pcb_sim: usou-se o máximo das regras
    revestida: bool
    origem: str


@dataclass
class Sitio:
    mm: float
    ts: str
    lv: str
    camada: str
    linha: list[float]  # o caminho: x1, y1, x2, y2, ... (mm)
    solto: bool = False  # passa por cobre sem net


@dataclass
class Peca:
    ref: str
    mm: float
    pinos: tuple[str, str]
    linha: list[float]


@dataclass
class Resultado:
    ts: list[str]  # nets
    lv: list[str]
    limites: Limites
    ar: list[Sitio] = field(default_factory=list)  # o pior sítio primeiro; vazio = nada abaixo do limite
    superficie: list[Sitio] = field(default_factory=list)
    interior: list[Sitio] = field(default_factory=list)
    entre: list[Sitio] = field(default_factory=list)
    pecas: list[Peca] = field(default_factory=list)  # com pinos dos dois lados
    ligam: list[tuple[str, str, str]] = field(default_factory=list)  # (peça, net TS, net LV): não há isolamento
    furos: list[tuple[str, float, list[float]]] = field(default_factory=list)  # furos de fixação perto do TS
    soltos: list[tuple[str, float, float]] = field(default_factory=list)  # (o que é, x, y): cobre sem net perto do TS
    estreitos: int = 0  # rasgos com menos de RASGO_MM
    polos: list[Sitio] = field(default_factory=list)  # entre nets TS que vão a conectores (aqui `lv` também é TS)


# --- limites ------------------------------------------------------------------------


def erros_config(c) -> str:
    """O que está mal na tabela [isolamento] do .pcb_sim ('' se nada)."""
    if not isinstance(c, dict):
        return "isolamento tem de ser uma tabela: [isolamento] com tensao_v = 600"
    for k, v in c.items():
        if k in ("tensao_v", "ar_mm", "superficie_mm", "interior_mm"):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < math.inf:
                return f"[isolamento] {k} tem de ser um número maior do que 0"
        elif k == "revestida":
            if not isinstance(v, bool):
                return "[isolamento] revestida tem de ser true ou false"
        elif k in ("ts", "lv"):
            if not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                return f"[isolamento] {k} tem de ser uma lista de nets: {k} = [\"TS_POS\"]"
        else:
            return f"[isolamento] não tem o campo {k} (tem tensao_v, revestida, ar_mm, superficie_mm, interior_mm, ts e lv)"
    v = c.get("tensao_v", 0)
    if v > V_MAX_FS and not {"ar_mm", "superficie_mm", "interior_mm"} <= set(c):
        return f"[isolamento] acima de {V_MAX_FS:g} V as regras não dão distâncias: escreve ar_mm, superficie_mm e interior_mm"
    return ""


def limites(c: dict | None) -> Limites:
    c = c or {}
    v = float(c.get("tensao_v", V_MAX_FS))
    _, ar, sup, rev = next((f for f in FAIXAS if v <= f[0]), FAIXAS[-1])
    revestida = bool(c.get("revestida", False))
    proprios = [k for k in ("ar_mm", "superficie_mm", "interior_mm") if k in c]
    origem = FONTE if len(proprios) < 3 else ""
    if proprios:
        origem += (" e " if origem else "") + ".pcb_sim (" + ", ".join(proprios) + ")"
    return Limites(float(c.get("ar_mm", ar)), float(c.get("superficie_mm", rev if revestida else sup)), float(c.get("interior_mm", rev)),
                   v, "tensao_v" not in c, revestida, origem)


# --- de que lado está cada net ---------------------------------------------------------


def nome_ts(net: str | None) -> bool:
    """O nome é do sistema de tração: TS+, TS_NEG, HV-, HV_BUS, DC_LINK, GND_TS. `HV` sozinho não chega (os
    conversores de nível chamam assim ao lado dos 5 V)."""
    n = nome(net).upper()
    p = _palavras(n)
    if not p:
        return False
    if (v := escrita(net)) is not None and v > LV_MAX_V:
        return True
    if e_massa(net) and {"TS", "HV"} & set(p):
        return True
    if p[0] == "DC" and len(p) > 1 and p[1] in ("LINK", "BUS"):
        return True
    if not _TS.fullmatch(p[0]):
        return False
    return p[0] not in ("TS", "HV", "HVDC") or n[-1] in "+-" or len(p) > 1 and p[1].rstrip("0123456789") in _POLO


def _da_lista(net: str, padroes: list[str]) -> bool:
    n = net.lstrip("/")
    return any(fnmatch.fnmatchcase(n, x.lstrip("/")) or n.rsplit("/", 1)[-1] == x.lstrip("/") for x in padroes)


def _nc(net: str | None) -> bool:
    return not net or net.startswith("unconnected-")


def lados(nl, bib, rails: dict[str, float], c: dict | None = None) -> tuple[dict[str, str], list[tuple[str, str, str]]]:
    """(net -> "ts" ou "lv", as peças que ligam um lado ao outro). As nets de que não se sabe o lado não vêm."""
    c = c or {}
    nets = {p.net for x in nl.components.values() for p in x.pins.values() if not _nc(p.net)}
    # A massa do lado isolado de um conversor pode ser do TS: diz-se pelo que se liga a ela.
    isoladas = {p.net for x in nl.components.values() if (r := bib.identificar(x)) is not None and r.tipo == "regulador" and (p := r.pino("massa_saida")) is not None}
    fixas: dict[str, str] = {}
    for n in nets:
        if _da_lista(n, c.get("ts", [])):
            fixas[n] = "ts"
        elif _da_lista(n, c.get("lv", [])):
            fixas[n] = "lv"
        elif nome_ts(n) and not c.get("ts") or rails.get(n, 0.0) > LV_MAX_V:
            fixas[n] = "ts"
        elif e_massa(n) and n not in isoladas or 0 < (tensao(n) or rails.get(n) or 0) <= LV_MAX_V:
            fixas[n] = "lv"
    if "ts" not in fixas.values():
        return {}, []
    lado = dict(fixas)
    conduzem, condensadores, cis, conectores = [], [], [], []
    for x in sorted(nl.components.values(), key=lambda x: _natural(x.ref)):
        ns = sorted({p.net for p in x.pins.values() if not _nc(p.net)})
        if nao_montado(x) or len(ns) < 2:
            continue
        t = bib.tipo(x)
        if t == "condensador" or re.match(r"C\d", x.ref) and len(ns) == 2:
            condensadores.append((x, ns))
        elif t in _CONDUZEM or len(ns) == 2 and t not in _ISOLAM:
            conduzem.append((x, ns))
        elif t == "conector":
            conectores.append((x, ns))
        elif t != "mecanico":
            cis.append((x, ns))
    ligam: dict[str, tuple[str, str, str]] = {}

    def espalha(pecas, conta: bool) -> bool:
        mudou = False
        # Uma camada de cada vez: assim a fronteira fica a meio e não onde a lista de peças calhou.
        novos: dict[str, str] = {}
        for x, ns in pecas:
            tem = {lado[n]: n for n in ns if n in lado}
            if len(tem) == 2:
                if conta:
                    ligam.setdefault(x.ref, (x.ref, tem["ts"], tem["lv"]))
            elif tem:
                novos.update({n: next(iter(tem)) for n in ns if n not in lado and n not in novos})
        for n, s in novos.items():
            lado[n], mudou = s, True
        return mudou

    while espalha(conduzem, True) or espalha(condensadores, False) or espalha(cis, False) or espalha(conectores, False):
        pass
    return lado, list(ligam.values())


# --- geometria --------------------------------------------------------------------------


@dataclass
class _Segs:
    """Os contornos de cobre de uma camada, em segmentos com raio, cada um do seu grupo."""

    s: np.ndarray  # n x 4
    r: np.ndarray
    g: np.ndarray
    cheios: list = field(default_factory=list)  # (grupo, forma): polígonos preenchidos
    um: np.ndarray | None = None  # o primeiro segmento de cada forma


def _pt_segs(p: np.ndarray, s: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distância de cada ponto (…, 2) a cada segmento (…, 4), e o ponto mais perto."""
    a, d = s[..., :2], s[..., 2:] - s[..., :2]
    L = (d * d).sum(-1)
    t = np.clip(((p - a) * d).sum(-1) / np.where(L == 0, 1, L), 0, 1)
    q = a + t[..., None] * d
    return np.hypot(*np.moveaxis(p - q, -1, 0)), q


def _cruza(a: np.ndarray, b: np.ndarray, estrito: float = 0.0) -> np.ndarray:
    """Os segmentos `a` e `b` (…, 4) cruzam-se por dentro?"""
    d1, d2 = a[..., 2:] - a[..., :2], b[..., 2:] - b[..., :2]
    w = b[..., :2] - a[..., :2]
    den = d1[..., 0] * d2[..., 1] - d1[..., 1] * d2[..., 0]
    seguro = np.where(np.abs(den) < 1e-12, 1.0, den)
    t = (w[..., 0] * d2[..., 1] - w[..., 1] * d2[..., 0]) / seguro
    u = (w[..., 0] * d1[..., 1] - w[..., 1] * d1[..., 0]) / seguro
    return (np.abs(den) >= 1e-12) & (t > estrito) & (t < 1 - estrito) & (u > estrito) & (u < 1 - estrito)


def _dist(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distância entre os segmentos a[i] e b[i] e a linha mais curta de um ao outro."""
    casos = []
    for p, s, troca in ((a[:, :2], b, False), (a[:, 2:], b, False), (b[:, :2], a, True), (b[:, 2:], a, True)):
        d, q = _pt_segs(p, s)
        casos.append((d, np.concatenate([q, p] if troca else [p, q], axis=1)))
    ds = np.stack([d for d, _ in casos])
    k = ds.argmin(0)
    linhas = np.stack([x for _, x in casos])[k, np.arange(len(a))]
    return np.where(_cruza(a, b), 0.0, ds[k, np.arange(len(a))]), linhas


def _contem(poly: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Que pontos (n, 2) estão dentro do polígono (m, 2)."""
    x1, y1 = poly[:, 0], poly[:, 1]
    x2, y2 = np.roll(x1, -1), np.roll(y1, -1)
    px, py = p[:, :1], p[:, 1:]
    dy = np.where(y2 == y1, 1.0, y2 - y1)
    return (((y1 > py) != (y2 > py)) & (px < x1 + (py - y1) * (x2 - x1) / dy)).sum(1) % 2 == 1


def _arestas(poly: np.ndarray) -> np.ndarray:
    return np.concatenate([poly, np.roll(poly, -1, axis=0)], axis=1)


def _largura(poly: np.ndarray) -> float:
    """A largura de um rasgo: duas vezes a maior distância de um ponto de dentro ao bordo (certa a 0,05 mm)."""
    (x1, y1), (x2, y2) = poly.min(0), poly.max(0)
    passo = max(min(x2 - x1, y2 - y1) / 40, 0.02)
    xs, ys = np.arange(x1 + passo / 2, x2, max(passo, (x2 - x1) / 400)), np.arange(y1 + passo / 2, y2, max(passo, (y2 - y1) / 400))
    p = np.stack(np.meshgrid(np.append(xs, (x1 + x2) / 2), np.append(ys, (y1 + y2) / 2)), -1).reshape(-1, 2)
    p = p[_contem(poly, p)]
    if not len(p):
        return 0.0
    ar = _arestas(poly)
    return 2 * max(float(_pt_segs(b[:, None], ar[None])[0].min(1).max()) for b in np.array_split(p, len(p) // 2000 + 1))


class _Placa:
    """O que tapa o caminho pela superfície: o bordo da placa, os rasgos e os furos sem cobre."""

    def __init__(self, contorno, recortes, furos):
        limpa = lambda ps: np.array([p for p, q in zip(ps, [*ps[1:], ps[0]]) if math.dist(p, q) > 1e-4], float)  # noqa: E731
        self.contorno = limpa(contorno)
        larguras = [(limpa(r), 0.0) for r in recortes]
        larguras = [(p, _largura(p)) for p, _ in larguras if len(p) > 2]
        self.estreitos = sum(w < RASGO_MM - 0.01 for _, w in larguras)
        self.buracos = [p for p, w in larguras if w >= RASGO_MM - 0.01] + [p for p in furos if _largura(p) >= RASGO_MM - 0.03]
        todos = [self.contorno, *self.buracos]
        self.arestas = np.concatenate([_arestas(p) for p in todos])
        lados = [(x[2:] - x[:2]) for x in _arestas(self.contorno)]
        giros = [u[0] * v[1] - u[1] * v[0] for u, v in zip(lados, lados[1:] + lados[:1])]
        self.convexo = min(giros) >= -1e-9 or max(giros) <= 1e-9  # uma linha entre dois pontos de dentro nunca sai
        # Cada obstáculo: contorno, lados e caixa
        self.tapam = [(p, _arestas(p), np.array([*p.min(0), *p.max(0)])) for p in ([] if self.convexo else [self.contorno]) + self.buracos]
        self.vertices = np.concatenate(todos)
        # Por onde se passa de uma face para a outra: os vértices e, nos lados compridos, um ponto de meio em meio milímetro.
        pts = []
        for x1, y1, x2, y2 in self.arestas:
            n = max(int(math.hypot(x2 - x1, y2 - y1) / BORDO_MM), 1)
            pts += [(x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n) for k in range(1, n)]
        self.bordos = np.array(pts, float).reshape(-1, 2)

    def livre(self, linhas: np.ndarray) -> np.ndarray:
        """Que linhas (n, 4) se fazem a direito sem sair da placa nem atravessar um rasgo."""
        out = np.ones(len(linhas), bool)
        for i in range(0, len(linhas), 4000):
            x = linhas[i:i + 4000]
            ok = np.ones(len(x), bool)
            x1, y1 = np.minimum(x[:, 0], x[:, 2]), np.minimum(x[:, 1], x[:, 3])
            x2, y2 = np.maximum(x[:, 0], x[:, 2]), np.maximum(x[:, 1], x[:, 3])
            comprida = np.hypot(x[:, 2] - x[:, 0], x[:, 3] - x[:, 1]) > 1e-6
            for n, (poly, lados, c) in enumerate(self.tapam):
                k = np.flatnonzero(ok & comprida & (x1 <= c[2]) & (x2 >= c[0]) & (y1 <= c[3]) & (y2 >= c[1]))
                if not len(k):
                    continue
                corta = _cruza(x[k, None], lados[None], 1e-7).any(1)
                ok[k[corta]] = False
                k = k[~corta]
                # Uma linha entre dois cantos do rasgo pode atravessá-lo sem cruzar nenhum lado: vê-se pelos pontos do meio.
                pega = (_pt_segs(x[k, None, :2], lados[None])[0].min(1) < 1e-5) | (_pt_segs(x[k, None, 2:], lados[None])[0].min(1) < 1e-5)
                k = k[pega]
                for t in (0.5, 0.31, 0.77):
                    m = x[k, :2] + t * (x[k, 2:] - x[k, :2])
                    mal = _contem(poly, m) == (self.convexo or n > 0)  # fora do contorno, ou dentro de um rasgo
                    ok[k[mal & (_pt_segs(m[:, None], lados[None])[0].min(1) > 1e-6)]] = False
            out[i:i + 4000] = ok
        return out


def _formas(itens, ids, camada, grupo_de) -> _Segs:
    ss, rr, gg, cheios, um = [], [], [], [], []
    for i in ids:
        it, g = itens[i], grupo_de[i]
        fs = it.formas
        if it.furo is not None and camada in it.sem_anel:
            fs = [it.furo]
        for f in fs:
            um.append(len(ss))
            if isinstance(f, Cap):
                ss.append(f.seg)
                rr.append(f.r)
                gg.append(g)
            else:
                ss += f.edges
                rr += [0.0] * len(f.edges)
                gg += [g] * len(f.edges)
                cheios.append((g, f))
    return _Segs(np.array(ss, float).reshape(-1, 4), np.array(rr, float), np.array(gg, int), cheios, np.array(um, int))


def _caixas(x: _Segs) -> np.ndarray:
    return np.stack([np.minimum(x.s[:, 0], x.s[:, 2]) - x.r, np.minimum(x.s[:, 1], x.s[:, 3]) - x.r,
                     np.maximum(x.s[:, 0], x.s[:, 2]) + x.r, np.maximum(x.s[:, 1], x.s[:, 3]) + x.r], 1)


def _exata(a: _Segs, i: np.ndarray, b: _Segs, j: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Distância entre o cobre de a[i] e o de b[j], de bordo a bordo, e a linha entre eles."""
    d, linha = _dist(a.s[i], b.s[j])
    v = (linha[:, 2:] - linha[:, :2]) / np.where(d == 0, 1, d)[:, None]
    ra, rb = np.minimum(a.r[i], d), np.minimum(b.r[j], d)
    linha = np.concatenate([linha[:, :2] + v * ra[:, None], linha[:, 2:] - v * rb[:, None]], 1)
    return np.maximum(d - a.r[i] - b.r[j], 0.0), linha


def _folga(ca: np.ndarray, cb: np.ndarray) -> np.ndarray:
    """A distância entre cada caixa de `ca` e cada caixa de `cb`: nunca acima da distância certa."""
    fx = np.maximum(0, np.maximum(ca[:, None, 0] - cb[None, :, 2], cb[None, :, 0] - ca[:, None, 2]))
    fy = np.maximum(0, np.maximum(ca[:, None, 1] - cb[None, :, 3], cb[None, :, 1] - ca[:, None, 3]))
    return np.sqrt(fx * fx + fy * fy)


def _pontas(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """A distância entre o começo de cada segmento de `a` e o de cada um de `b`: nunca abaixo da certa."""
    x, y = a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1]
    return np.sqrt(x * x + y * y)


def _vizinhos(caixas: np.ndarray, ids: np.ndarray, quantos: int = 100):
    """Os índices `ids` em grupos de segmentos vizinhos, com a caixa de cada grupo."""
    if not len(ids):
        return
    x, y = caixas[ids, 0] // 4, caixas[ids, 1] // 4
    ids = ids[np.lexsort((x, y))]
    for k in range(0, len(ids), quantos):
        q = ids[k:k + quantos]
        yield q, np.array([[*caixas[q, :2].min(0), *caixas[q, 2:].max(0)]])


def _mais_perto(a: _Segs, b: _Segs, ate: float, placa: _Placa | None = None, custo: np.ndarray | None = None,
                por_grupo: bool = False) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Para cada segmento de `a`, o de `b` com menor distância + `custo` (o que falta andar a partir dele) abaixo de
    `ate` e que se alcança a direito. Dá (total, índice em `b` ou -1, linha). Com `por_grupo`, só interessa o melhor
    de cada grupo de `a` (os outros segmentos podem ficar sem resposta)."""
    n = len(a.s)
    total, qual, linhas = np.full(n, math.inf), np.full(n, -1), np.zeros((n, 4))
    if not n or not len(b.s):
        return total, qual, linhas
    custo = np.zeros(len(b.s)) if custo is None else custo
    ca, cb = _caixas(a), _caixas(b)
    baixo, limite = np.zeros(n), np.zeros(n)
    for q, caixa in _vizinhos(ca, np.arange(n)):
        # O mais perto de qualquer segmento deste canto da placa está entre estes
        longe = np.hypot(np.maximum(abs(b.s[:, 0] - caixa[0, 0]), abs(b.s[:, 0] - caixa[0, 2])), np.maximum(abs(b.s[:, 1] - caixa[0, 1]), abs(b.s[:, 1] - caixa[0, 3])))
        serve = np.flatnonzero(_folga(caixa, cb)[0] + custo <= (longe + custo).min() + 1e-6)
        baixo[q] = (_folga(ca[q], cb[serve]) + custo[serve]).min(1)
        limite[q] = (_pontas(a.s[q], b.s[serve]) + custo[serve]).min(1) + 1e-6
    _, grupo = np.unique(a.g, return_inverse=True) if por_grupo else (None, np.arange(n))
    n_g = int(grupo.max()) + 1
    lim_g = np.full(n_g, math.inf)
    np.minimum.at(lim_g, grupo, limite)
    lim_g = np.minimum(lim_g, ate)
    ativo = np.ones(n_g, bool)
    # Primeiro só os que podem ser o mais perto; se um rasgo os tapa, vai-se alargando a procura.
    while ativo.any():
        falta = np.flatnonzero(ativo[grupo] & (baixo <= lim_g[grupo]) & (baixo < ate))
        for f, caixa in _vizinhos(ca, falta):
            serve = np.flatnonzero(_folga(caixa, cb)[0] + custo <= lim_g[grupo[f]].max())
            i, j = np.nonzero(_folga(ca[f], cb[serve]) + custo[serve] <= lim_g[grupo[f]][:, None])
            if not len(i):
                continue
            i, j = f[i], serve[j]
            d, linha = _exata(a, i, b, j)
            d = d + custo[j]
            ok = d < ate
            i, j, d, linha = i[ok], j[ok], d[ok], linha[ok]
            ordem = np.lexsort((d, i))
            i, j, d, linha = i[ordem], j[ordem], d[ordem], linha[ordem]
            por_ver = np.ones(len(i), bool)
            while por_ver.any():
                idx = np.flatnonzero(por_ver)
                novo = np.ones(len(idx), bool)
                novo[1:] = i[idx][1:] != i[idx][:-1]
                ver = idx[np.arange(len(idx)) - np.maximum.accumulate(np.where(novo, np.arange(len(idx)), 0)) < 16]
                livre = np.ones(len(ver), bool) if placa is None else placa.livre(linha[ver])
                for q in ver[livre][::-1]:  # do pior para o melhor: fica o melhor
                    if d[q] <= total[i[q]]:
                        total[i[q]], qual[i[q]], linhas[i[q]] = d[q], j[q], linha[q]
                por_ver[ver] = False
                por_ver &= np.isinf(total[i])
        melhor = np.full(n_g, math.inf)
        np.minimum.at(melhor, grupo, total)
        ativo &= (melhor > lim_g) & (lim_g < ate)
        lim_g = np.where(ativo, np.minimum(lim_g * 1.5 + 0.1, ate), lim_g)
    return total, qual, linhas


# --- caminhos -----------------------------------------------------------------------------


def _tira(x: _Segs, quais: np.ndarray) -> _Segs:
    um = None
    if x.um is not None and quais.dtype == bool:
        um = (np.cumsum(quais) - 1)[x.um[quais[x.um]]]
    return _Segs(x.s[quais], x.r[quais], x.g[quais], um=um)


def _junta(*xs: _Segs) -> _Segs:
    return _Segs(np.concatenate([x.s for x in xs]), np.concatenate([x.r for x in xs]), np.concatenate([x.g for x in xs]))


class _Rede:
    """O caminho que falta até ao LV a partir de cada nó: o cobre solto e, pela superfície, os cantos dos rasgos e os
    bordos da placa em cada face. Os nós são números; `linha` guarda cada ligação."""

    def __init__(self, segs: dict[str, _Segs], classe: np.ndarray, ate: float, soltos: bool, placa: _Placa | None = None, espessura: float = 0.0):
        self.segs, self.placa, self.ate = segs, placa, ate
        faces = list(segs)
        self.lv = {f: _tira(x, classe[x.g] == 1) for f, x in segs.items()}
        self.solto = {f: _tira(x, (classe[x.g] == 2) & soltos) for f, x in segs.items()}
        self.n_g = len(classe)
        self.arcos: dict[int, list] = defaultdict(list)
        self.linha: dict[tuple[int, int], tuple] = {}
        self.dist: dict[int, float] = {}
        self.seg: dict[int, int | None] = {}  # o nó a seguir (None: chegou ao LV)
        self.fim: dict[int, tuple] = {}  # nó -> (linha até ao LV, grupo LV)
        base: dict[int, float] = {}

        def chega(no, d, linha, g):
            if d < base.get(no, ate):
                base[no], self.fim[no] = d, (tuple(linha), int(g))

        for f, x in self.solto.items():
            t, j, linhas = _mais_perto(x, self.lv[f], ate, placa, por_grupo=True)
            for k in np.flatnonzero(j >= 0):
                chega(int(x.g[k]), float(t[k]), linhas[k], self.lv[f].g[j[k]])
            self._soltos(x)
        self.pontos = np.empty((0, 2))
        if placa is not None:
            self._bordos(faces, chega, espessura)
        fila = [(d, n, None) for n, d in base.items()]
        heapq.heapify(fila)
        while fila:
            d, n, por = heapq.heappop(fila)
            if n in self.dist:
                continue
            self.dist[n], self.seg[n] = d, por
            for m, w in self.arcos[n]:
                if m not in self.dist and d + w < ate:
                    heapq.heappush(fila, (d + w, m, n))

    def _liga(self, a: int, b: int, d: float, linha) -> None:
        self.arcos[a].append((b, d))
        self.arcos[b].append((a, d))
        linha = tuple(linha)
        for k, ln in (((a, b), linha), ((b, a), (*linha[2:], *linha[:2]))):
            self.linha[k] = ln

    def _pares(self, a: _Segs, b: _Segs, ate: float, mesmos: bool):
        """A ligação mais curta entre cada grupo de `a` e cada grupo de `b`, se se faz a direito."""
        ordem_b = np.argsort(b.g, kind="stable")
        b = _tira(b, ordem_b)
        ca, cb = _caixas(a), _caixas(b)
        pior: dict[tuple[int, int], tuple] = {}
        for q, caixa in _vizinhos(ca, np.arange(len(a.s))):
            serve = np.flatnonzero(_folga(caixa, cb)[0] < ate)
            if not len(serve):
                continue
            _, comeca = np.unique(b.g[serve], return_index=True)
            baixo = _folga(ca[q], cb[serve])
            # Só os que podem ser o mais perto de cada grupo
            teto = np.repeat(np.minimum.reduceat(_pontas(a.s[q], b.s[serve]), comeca, axis=1), np.diff(np.append(comeca, len(serve))), axis=1) + 1e-6
            i, j = np.nonzero((baixo < ate) & (baixo <= teto) & ((a.g[q, None] < b.g[serve][None]) if mesmos else True))
            i, j = q[i], serve[j]
            for bloco in np.array_split(np.arange(len(i)), len(i) // 300_000 + 1):
                if not len(bloco):
                    continue
                ii, jj = i[bloco], j[bloco]
                d, linha = _exata(a, ii, b, jj)
                chave = a.g[ii] * 1_000_000 + b.g[jj]
                ordem = np.lexsort((d, chave))
                _, um = np.unique(chave[ordem], return_index=True)
                for q in ordem[um]:
                    par = (int(a.g[ii[q]]), int(b.g[jj[q]]))
                    if d[q] < pior.get(par, (ate,))[0]:
                        pior[par] = (float(d[q]), linha[q])
        if pior and self.placa is not None:
            ok = self.placa.livre(np.array([ln for _, ln in pior.values()]))
            pior = {k: v for (k, v), livre in zip(pior.items(), ok) if livre}
        return pior

    def _soltos(self, x: _Segs) -> None:
        for (a, b), (d, linha) in self._pares(x, x, min(self.ate, SALTO_MM), True).items():
            self._liga(a, b, d, linha)

    def _bordos(self, faces, chega, espessura) -> None:
        placa, ate = self.placa, self.ate
        self.pontos = np.concatenate([placa.vertices, placa.bordos]) if len(faces) == 2 else placa.vertices
        n, nv = len(self.pontos), len(placa.vertices)
        for q, f in enumerate(faces):
            nos = _Segs(np.concatenate([self.pontos, self.pontos], 1), np.zeros(n), self.n_g + q * n + np.arange(n))
            t, j, linhas = _mais_perto(nos, self.lv[f], ate, placa)
            for k in np.flatnonzero(j >= 0):
                chega(int(nos.g[k]), float(t[k]), linhas[k], self.lv[f].g[j[k]])
            for (a, b), (d, linha) in self._pares(nos, self.solto[f], ate, False).items():
                self._liga(a, b, d, linha)
        if nv > 1:
            a, b = np.triu_indices(nv, 1)
            linha = np.concatenate([placa.vertices[a], placa.vertices[b]], 1)
            d = np.hypot(linha[:, 2] - linha[:, 0], linha[:, 3] - linha[:, 1])
            k = np.flatnonzero(d < ate)
            k = k[placa.livre(linha[k])]
            for x in k:
                for q in range(len(faces)):
                    self._liga(self.n_g + q * n + int(a[x]), self.n_g + q * n + int(b[x]), float(d[x]), linha[x])
        if len(faces) == 2:
            for p in range(n):
                self._liga(self.n_g + p, self.n_g + n + p, espessura, (*self.pontos[p], *self.pontos[p]))

    def sitios(self, ts: dict[str, _Segs], nomes) -> list[Sitio]:
        """De cada pedaço de cobre TS ao LV pelo caminho mais curto."""
        out = []
        n = len(self.pontos)
        for q, f in enumerate(self.segs):
            nos = np.arange(n)
            nos = nos[[self.n_g + q * n + k in self.dist for k in nos]] if n else nos
            sol = _tira(self.solto[f], np.array([g in self.dist for g in self.solto[f].g], bool))
            alvo = _junta(self.lv[f], sol, _Segs(np.concatenate([self.pontos[nos], self.pontos[nos]], 1), np.zeros(len(nos)), self.n_g + q * n + nos))
            custo = np.array([0.0] * len(self.lv[f].s) + [self.dist[int(g)] for g in alvo.g[len(self.lv[f].s):]])
            t, j, linhas = _mais_perto(ts[f], alvo, self.ate, self.placa, custo)
            for k in np.flatnonzero(j >= 0):
                linha, g, solto = list(linhas[k]), int(alvo.g[j[k]]), False
                no = None if j[k] < len(self.lv[f].s) else g
                while no is not None:
                    solto |= no < self.n_g
                    if (por := self.seg[no]) is None:
                        ln, g = self.fim[no]
                    else:
                        ln = self.linha[no, por]
                    linha += ln if math.dist(linha[-2:], ln[:2]) > 1e-6 else ln[2:]
                    no = por
                out.append(Sitio(float(t[k]), nomes[int(ts[f].g[k])][1], nomes[g][1], f, [round(float(v), 3) for v in linha], solto))
        return _separar(out)


def _separar(sitios: list[Sitio]) -> list[Sitio]:
    """Um por sítio: o pior de cada zona da placa."""
    out: list[Sitio] = []
    for s in sorted(sitios, key=lambda s: s.mm):
        if all(math.dist(s.linha[-2:], o.linha[-2:]) >= JUNTOS_MM and math.dist(s.linha[:2], o.linha[:2]) >= JUNTOS_MM for o in out):
            out.append(s)
    return out


def _furo(h: dict) -> np.ndarray:
    """O contorno de um furo (redondo ou alongado), por dentro dele: o caminho à volta nunca sai mais comprido."""
    w, a = h["w"] / 2, h["h"] / 2
    r, rot = min(w, a), math.radians(h.get("rot") or 0)
    out = []
    for k in range(12):
        t = 2 * math.pi * k / 12
        x, y = r * math.cos(t) + math.copysign(w - r, math.cos(t)), r * math.sin(t) + math.copysign(a - r, math.sin(t))
        out.append((h["x"] + x * math.cos(rot) + y * math.sin(rot), h["y"] - x * math.sin(rot) + y * math.cos(rot)))
    return np.array(out)


def analisar(nl, bib, cb: Cobre, z: dict[str, float], fisica: dict, rails: dict[str, float], c: dict | None = None) -> Resultado | None:
    """`fisica`: o `kicad_pcb.parse_pcb` da placa; `z`: a profundidade de cada camada. None = não há lado TS."""
    lado, ligam = lados(nl, bib, rails, c)
    if "ts" not in lado.values() or "lv" not in lado.values():
        return None
    lim = limites(c)
    itens = cb.itens
    net_pad = {(x.ref, p.number): p.net for x in nl.components.values() for p in x.pins.values()}
    da_ilha: dict[int, Counter] = defaultdict(Counter)
    for i, it in zip(cb.ilha, itens):
        n = net_pad.get((it.ref, it.pad)) if it.tipo == "pad" else None
        # Um pad que as pistas não ligam à net dele (net "Ilha-...") continua a ser do lado que o ficheiro diz.
        n = it.net_ficheiro if n is None or n not in lado and it.net_ficheiro in lado else n
        if not _nc(n):
            da_ilha[i][n] += 1000 if it.tipo == "pad" else 1
    # Pinos sem net de um CI: são do lado dos vizinhos. Numa barreira, do pad com lado mais próximo.
    por_ref: dict[str, list[int]] = defaultdict(list)
    for i, it in enumerate(itens):
        if it.tipo == "pad" and it.ref:
            por_ref[it.ref].append(i)
    nets: dict[int, tuple[str, str]] = {}  # ilha -> (lado, nome)
    for i, cnt in da_ilha.items():
        com = [(k, n) for n, k in cnt.items() if n in lado]
        if com:
            n = max(com)[1]
            nets[i] = (lado[n], n)
    for ref, ids in por_ref.items():
        com = [i for i in ids if cb.ilha[i] in nets]
        for i in ids:
            if cb.ilha[i] not in nets and itens[i].pad in getattr(nl.components.get(ref), "pins", {}) and com:
                j = min(com, key=lambda j: math.dist((itens[i].x, itens[i].y), (itens[j].x, itens[j].y)))
                nets[cb.ilha[i]] = (nets[cb.ilha[j]][0], f"{ref}.{itens[i].pad}")
    # Grupos: um por net (lado TS primeiro) e um por cada ilha solta
    nomes = sorted(set(nets.values()), key=lambda x: (x[0] != "ts", x[1]))
    num = {n: k for k, n in enumerate(nomes)}
    n_ts = sum(s == "ts" for s, _ in nomes)
    n_nets = len(nomes)
    soltas = {i: n_nets + k for k, i in enumerate(sorted({i for i in cb.ilha if i not in nets}))}
    grupo = [num[nets[i]] if i in nets else soltas[i] for i in cb.ilha]
    n_g = n_nets + len(soltas)
    classe = np.array([0 if g < n_ts else 1 if g < n_nets else 2 for g in range(n_g)])

    res = Resultado(sorted(n for n, s in lado.items() if s == "ts"), sorted(n for n, s in lado.items() if s == "lv"), lim, ligam=ligam)
    camadas = sorted(z, key=z.get)
    por_camada = {lay: _formas(itens, [i for i, it in enumerate(itens) if lay in it.camadas], lay, grupo) for lay in camadas}
    placa = _Placa(fisica["contorno"], fisica["recortes"], [_furo(h) for h in _sem_cobre(fisica)])
    res.estreitos = placa.estreitos
    ts = {lay: _tira(x, classe[x.g] == 0) for lay, x in por_camada.items()}
    faces = list(dict.fromkeys((camadas[0], camadas[-1])))
    das_faces = {f: por_camada[f] for f in faces}
    # Primeiro sem o cobre solto e depois com ele: um plano sem net encurta quase tudo e escondia os outros sítios.
    for soltos in (False, True):
        fica = lambda xs: [x for x in xs if x.solto == soltos]  # noqa: E731
        res.ar += _separar([x for f in faces for x in fica(_Rede({f: por_camada[f]}, classe, lim.ar, soltos).sitios(ts, nomes))])
        res.superficie += fica(_Rede(das_faces, classe, lim.superficie, soltos, placa, z[camadas[-1]] - z[camadas[0]]).sitios(ts, nomes))
        res.interior += _separar([x for lay in camadas[1:-1] for x in fica(_Rede({lay: por_camada[lay]}, classe, lim.interior, soltos).sitios(ts, nomes))])
        if not (classe == 2).any():
            break
    for xs in (res.ar, res.superficie, res.interior):
        xs.sort(key=lambda x: x.mm)
    lv = {lay: _tira(x, classe[x.g] == 1) for lay, x in por_camada.items()}
    res.entre = _entre_camadas(por_camada, ts, lv, camadas, z, lim.interior, classe, nomes)

    _barreiras(res, nl, itens, cb, nets, por_ref)
    _polos(res, nl, bib, ts, nomes, lim)
    _furos(res, fisica, ts, faces, lim)
    _soltos(res, itens, grupo, por_camada, ts, classe, lim)
    return res


def _sem_cobre(fisica: dict) -> list[dict]:
    """Os furos sem cobre à volta (os outros são cobre)."""
    com = {(round(p["x"], 3), round(p["y"], 3)) for c in fisica["componentes"] for p in c.get("pads", []) if p["tipo"] == "thru_hole"}
    return [h for h in fisica["furos"] if (round(h["x"], 3), round(h["y"], 3)) not in com]


def _entre_camadas(por_camada, ts, lv, camadas, z, ate, classe, nomes) -> list[Sitio]:
    out = []
    for la in camadas:
        for lb in camadas:
            dz = abs(z[lb] - z[la])
            if la == lb or dz >= ate or not len(ts[la].s) or not len(lv[lb].s):
                continue
            onde = " e ".join(sorted((la, lb), key=z.get))
            t, j, linhas = _mais_perto(ts[la], lv[lb], math.sqrt(ate * ate - dz * dz))
            for k in np.flatnonzero(j >= 0):
                out.append(Sitio(math.hypot(t[k], dz), nomes[int(ts[la].g[k])][1], nomes[int(lv[lb].g[j[k]])][1], onde, [round(float(v), 3) for v in linhas[k]]))
            # Um plano por cima de cobre mais pequeno do outro lado: os contornos podem estar longe um do outro.
            for plano, outro, c, troca in ((la, lv[lb], 0, False), (lb, ts[la], 1, True)):  # basta um ponto de cada forma
                p = outro.s[outro.um, :2]
                for g, f in por_camada[plano].cheios:
                    b = f.bbox
                    k = np.flatnonzero((p[:, 0] > b[0]) & (p[:, 0] < b[2]) & (p[:, 1] > b[1]) & (p[:, 1] < b[3])) if classe[g] == c else ()
                    if not len(k):
                        continue
                    poly = np.array(f.pts)
                    for bloco in np.array_split(k, len(k) // 500 + 1):
                        for q in bloco[_contem(poly, p[bloco])]:
                            deles = int(outro.g[outro.um[q]])
                            a, b_ = (deles, g) if troca else (g, deles)
                            out.append(Sitio(dz, nomes[a][1], nomes[b_][1], onde, [round(float(v), 3) for v in (*p[q], *p[q])]))
    return _separar(out)


def _barreiras(res: Resultado, nl, itens, cb, nets, por_ref) -> None:
    for ref, ids in sorted(por_ref.items(), key=lambda x: _natural(x[0])):
        dos = {"ts": [], "lv": []}
        for i in ids:
            if cb.ilha[i] in nets and nets[cb.ilha[i]][0] in dos:
                dos[nets[cb.ilha[i]][0]].append(i)
        if not dos["ts"] or not dos["lv"] or any(x[0] == ref for x in res.ligam):
            continue
        k = {i: n for n, i in enumerate(ids)}
        s = {t: _formas(itens, v, None, k) for t, v in dos.items()}
        d, j, linha = _mais_perto(s["ts"], s["lv"], 1e4)
        q = int(d.argmin())
        pinos = tuple(itens[ids[g]].pad for g in (s["ts"].g[q], s["lv"].g[j[q]]))
        res.pecas.append(Peca(ref, float(d[q]), pinos, [round(float(v), 3) for v in linha[q]]))


def _polos(res, nl, bib, ts, nomes, lim) -> None:
    """Entre as nets TS que saem por conectores pode estar a tensão toda (TS+ e TS-)."""
    de_fora = {p.net for c in nl.components.values() if bib.tipo(c) == "conector" and not nao_montado(c) for p in c.pins.values()}
    grupos = [g for g, (lado, n) in enumerate(nomes) if lado == "ts" and n in de_fora]
    out = []
    for lay, x in ts.items():
        for g in grupos[:-1]:
            a, b = _tira(x, x.g == g), _tira(x, np.isin(x.g, [q for q in grupos if q > g]))
            d, j, linhas = _mais_perto(a, b, lim.ar)
            out += [Sitio(float(d[k]), nomes[g][1], nomes[int(b.g[j[k]])][1], lay, [round(float(v), 3) for v in linhas[k]]) for k in np.flatnonzero(j >= 0)]
    res.polos = _separar(out)


def _furos(res, fisica, ts, faces, lim) -> None:
    """Furos de fixação (de um footprint sem pinos ligados): o parafuso é metal, e costuma ir dar à caixa."""
    for c in fisica["componentes"]:
        pads = c.get("pads", [])
        furos = [p for p in pads if p["tipo"] == "np_thru_hole" and p.get("furo") and min(p["furo"][:2]) >= 2.0]
        if not furos or any(p["net"] for p in pads):
            continue
        for p in furos:
            pior = None
            for f in faces:
                s = ts[f]
                if len(s.s):
                    d, q = _pt_segs(np.array([p["x"], p["y"]]), s.s)
                    d = d - s.r
                    m = int(d.argmin())
                    if pior is None or d[m] < pior[0]:
                        pior = (float(d[m]), [round(p["x"], 3), round(p["y"], 3), *(round(float(v), 3) for v in q[m])])
            if pior and (mm := max(pior[0] - min(p["furo"][:2]) / 2, 0.0)) < lim.superficie:
                res.furos.append((c["ref"], mm, pior[1]))


def _soltos(res, itens, grupo, por_camada, ts, classe, lim) -> None:
    perto: set[int] = set()
    for lay, x in por_camada.items():
        s = _tira(x, classe[x.g] == 2)
        _, j, _ = _mais_perto(s, ts[lay], lim.interior)
        perto |= set(s.g[j >= 0].tolist())
    for it, g in zip(itens, grupo):
        if g in perto:
            res.soltos.append((f"{it.ref}.{it.pad}" if it.tipo == "pad" else it.tipo, round(it.x, 3), round(it.y, 3)))


# --- o resultado de uma placa, guardado ------------------------------------------------------

_GUARDADO: dict[tuple, Resultado | None] = {}
_TRANCA = threading.Lock()


def da_placa(nl, bib, cb: Cobre, z: dict[str, float], pcb, rails: dict[str, float], c: dict | None = None) -> Resultado | None:
    """`analisar` com o ficheiro da placa. Leva segundos numa placa com planos, e a janela pede-o muitas vezes: só se
    refaz quando muda a placa, as ligações, os rails ou o [isolamento]."""
    from .kicad_pcb import parse_pcb

    ligacoes = frozenset((x.ref, p.number, p.net, bib.tipo(x), nao_montado(x)) for x in nl.components.values() for p in x.pins.values())
    altos = frozenset((n, v > LV_MAX_V) for n, v in rails.items() if v > 0)
    chave = (str(pcb), Path(pcb).stat().st_mtime_ns, ligacoes, altos, repr(sorted((c or {}).items())))
    with _TRANCA:
        if chave not in _GUARDADO:
            r = analisar(nl, bib, cb, z, parse_pcb(pcb), rails, c)
            while len(_GUARDADO) >= 4:
                _GUARDADO.pop(next(iter(_GUARDADO)))
            _GUARDADO[chave] = r
        return _GUARDADO[chave]


def marcas(pcb) -> set[str]:
    """Que lados estão escritos na serigrafia: {"TS", "LV"}."""
    from . import sexpr as sx
    from .kicad_pcb import _layer

    root = sx.ler(pcb)
    textos = [(t[1], t) for t in sx.children(root, "gr_text")]
    for fp in sx.children(root, "footprint"):
        textos += [(t[2], t) for t in sx.children(fp, "fp_text") if len(t) > 2 and t[1] == "user"]
    palavras = {w for texto, t in textos if _layer(t).endswith(".SilkS") for w in re.split(r"[^A-Z]+", str(texto).upper())}
    return {lado for lado, nomes in (("TS", {"TS", "HV"}), ("LV", {"LV", "LVS", "GLV"})) if palavras & nomes}
