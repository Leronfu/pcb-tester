"""Avarias de propósito numa cópia da placa: uma pista cortada, dois pads em curto, um valor trocado, uma fonte com a tensão errada.

Servem para saber se a verificação e os cenários (`testar.py`) as apanham. Os ficheiros do KiCad só se leem:
o que muda é uma cópia numa pasta à parte, que se volta a ler do princípio como se fosse outra placa.

    cortar +3V3          uma pista ou via dessa net (a que separa pinos); sem nenhuma que chegue sozinha, as
                         que tocam num pino, ou todo o cobre da net
    curto U1.3 U1.4      uma ponte de solda entre estes dois pinos, no sítio onde os pads estão mais perto
    valor R5 = 100k      o valor da peça no esquemático
    tensao J1 = 24       a tensão de uma fonte ou bateria externa do .pcb_sim (V)
"""

from __future__ import annotations

import copy
import math
import os
import re
import shutil
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import cobre, kicad

CURTO_MM = 0.5  # pads a esta distância ou menos podem ficar com uma ponte de solda (suposto)
PONTE_MM = 0.1  # largura do cobre que faz a ponte

_TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|[()]', re.S)
_CABECA = re.compile(r"\(\s*([^\s()\"]+)")
_TEXTO = re.compile(r'\s+("(?:\\.|[^"\\])*"|[^\s()"]+)', re.S)


class ErroAvaria(ValueError):
    pass


@dataclass
class Placa:
    """Os ficheiros de que a simulação parte (os do projeto, ou a cópia estragada)."""

    cfg: object
    sch: Path
    pcb: Path | None
    feito: list[str] = field(default_factory=list)  # o que se estragou, por palavras


def ler(texto: str) -> tuple[str, str, str]:
    """"valor R5 = 100k" -> ("valor", "R5", "100k"); "cortar +3V3" -> ("cortar", "+3V3", "")."""
    tipo, _, resto = str(texto).strip().partition(" ")
    if tipo == "cortar" and resto.strip():
        return tipo, resto.strip(), ""
    if tipo == "curto" and len(pinos := resto.split()) == 2 and all("." in p for p in pinos):
        return tipo, pinos[0], pinos[1]
    alvo, igual, valor = (x.strip() for x in resto.partition("="))
    if tipo in ("valor", "tensao") and alvo and igual and valor:
        if tipo == "tensao":
            try:
                float(valor.replace(",", "."))
            except ValueError:
                raise ErroAvaria(f"{texto!r}: a tensão tem de ser um número, em volts") from None
        return tipo, alvo, valor
    raise ErroAvaria(f"não percebo a avaria {texto!r}: usa \"cortar NET\", \"curto REF.pino REF.pino\", \"valor REF = X\" ou \"tensao ID = V\"")


# --- editar o texto dos ficheiros do KiCad sem mexer no resto -------------------------------------------------


def filhos(texto: str, inicio: int = 0) -> list[tuple[str, int, int]]:
    """As listas diretamente dentro da que começa em `inicio`: (nome, início, fim)."""
    out, nivel, abre = [], 0, 0
    for m in _TOKEN.finditer(texto, texto.index("(", inicio)):
        c = m.group()
        if c == "(":
            nivel += 1
            if nivel == 2:
                abre = m.start()
        elif c == ")":
            if nivel == 2:
                nome = _CABECA.match(texto, abre)
                out.append((nome.group(1) if nome else "", abre, m.end()))
            nivel -= 1
            if nivel == 0:
                break
    return out


def sem(texto: str, trocos: list[tuple[int, int]]) -> str:
    """O texto sem estes troços."""
    for a, b in sorted(trocos, reverse=True):
        texto = texto[:a] + texto[b:]
    return texto


def _argumento(texto: str, inicio: int, n: int = 1) -> tuple[str, int, int] | None:
    """O n-ésimo argumento de texto da lista que começa em `inicio`: (valor, início, fim) com as aspas dentro."""
    m = _CABECA.match(texto, inicio)
    pos = m.end() if m else inicio
    for _ in range(n):
        m = _TEXTO.match(texto, pos)
        if m is None:
            return None
        pos = m.end()
    v = m.group(1)
    if v.startswith('"'):
        v = re.sub(r"\\(.)", r"\1", v[1:-1], flags=re.S)
    return v, m.start(1), m.end(1)


def _aspas(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def trocar_valor(texto: str, ref: str, valor: str) -> tuple[str, int]:
    """O valor da peça `ref` num .kicad_sch ou .net: (texto novo, em quantos símbolos se trocou)."""
    trocas: list[tuple[int, int]] = []
    raiz = filhos(texto)
    if texto.lstrip().startswith("(export"):
        for nome, a, _ in raiz:
            for _, c, _ in filhos(texto, a) if nome == "components" else []:
                partes = {n: p for n, p, _ in filhos(texto, c)}
                if "ref" in partes and _argumento(texto, partes["ref"])[0] == ref and "value" in partes:
                    trocas.append(_argumento(texto, partes["value"])[1:])
    else:
        for nome, a, b in raiz:
            if nome != "symbol":
                continue
            props = {}
            for n, p, _ in filhos(texto, a):
                if n == "property":
                    props[_argumento(texto, p)[0]] = _argumento(texto, p, 2)
            instancias = re.findall(r'\(reference\s+"((?:\\.|[^"\\])*)"\)', texto[a:b])
            quem = instancias or [props["Reference"][0]] if props.get("Reference") else instancias
            if ref in quem and props.get("Value"):
                trocas.append(props["Value"][1:])
    for a, b in sorted(trocas, reverse=True):
        texto = texto[:a] + _aspas(valor) + texto[b:]
    return texto, len(trocas)


# --- escolher onde cortar ------------------------------------------------------------------------------------


@dataclass
class Corte:
    origens: set[tuple[str, int]]  # elementos do .kicad_pcb a tirar
    descricao: str


def nets_cortaveis(nl, cb: cobre.Cobre) -> list[str]:
    """As nets do esquemático com pelo menos dois pinos que têm pad na PCB."""
    com_pad = set(cb.pads())
    out = [net for net, pinos in nl.nets.items()
           if net and not net.startswith("unconnected-") and len({p for p in pinos if tuple(p) in com_pad}) > 1]
    return sorted(out)


def _separa(cb: cobre.Cobre, pads: dict, itens_pino: dict, nomes: dict, fora: set[int], dentro: set[int]) -> int:
    """Quantos pinos deixam de chegar ao resto sem os itens `fora` (0 = nenhum que faça falta).

    Os pads do mesmo pino e os pinos com o mesmo nome de uma peça estão ligados por dentro dela: tirar um deles
    não muda nada na placa, por isso não conta."""
    uf: dict = {}

    def raiz(a):
        while uf.setdefault(a, a) != a:
            uf[a] = uf[uf[a]]
            a = uf[a]
        return a

    for i in dentro - fora:
        for j in cb.contactos.get(i, ()):
            if j in dentro and j not in fora:
                uf[raiz(i)] = raiz(j)
    grupos: dict = defaultdict(set)
    for itens in pads.values():  # também os de uma peça de passagem (um botão com dois pads do mesmo número)
        for i in itens[1:]:
            uf[raiz(i)] = raiz(itens[0])
    for pino, itens in itens_pino.items():
        grupos[raiz(itens[0])].add(pino)
    if len(grupos) < 2:
        return 0
    maior = max(grupos.values(), key=lambda g: (len(g), sorted(g)))
    ligados = {nomes[p] for p in maior}
    return sum(1 for g in grupos.values() if g is not maior for p in g if nomes[p] not in ligados)


def onde_cortar(nl, cb: cobre.Cobre, net: str) -> Corte | None:
    """O corte mais pequeno que separa pinos desta net; None se nenhum separa (pads encostados uns aos outros)."""
    pads = cb.pads()
    itens_pino, nomes = {}, {}
    for ref, num in nl.nets.get(net, []):
        if idx := pads.get((ref, num)):
            itens_pino[(ref, num)] = idx
            comp = nl.components[ref]
            nome = comp.pins[num].name
            junto = nome and not cobre._contactos_separados(comp)
            nomes[(ref, num)] = (ref, nome) if junto else (ref, num, "")
    if len(itens_pino) < 2:
        return None
    ilhas = {cb.ilha[i] for idx in itens_pino.values() for i in idx}
    dentro = {i for i, ilha in enumerate(cb.ilha) if ilha in ilhas}
    base = _separa(cb, pads, itens_pino, nomes, set(), dentro)  # > 0: já falta cobre nesta net; conta o que piora
    por_origem: dict[tuple[str, int], set[int]] = defaultdict(set)
    for i in dentro:
        if (o := cb.itens[i].origem) is not None:
            por_origem[o].add(i)
    um_a_um = sorted(o for o in por_origem if o[0] != "zone")
    melhor = None
    for o in um_a_um:
        n = _separa(cb, pads, itens_pino, nomes, por_origem[o], dentro)
        if n > base and (melhor is None or n > melhor[0]):
            melhor = (n, o)
    if melhor is not None:
        it = cb.itens[next(iter(por_origem[melhor[1]]))]
        que = "uma via" if it.tipo == "via" else f"uma pista ({', '.join(sorted(it.camadas))})"
        return Corte({melhor[1]}, f"{que} em ({it.x:.2f}; {it.y:.2f}) mm".replace(".", ","))
    for pino in sorted(itens_pino):  # tudo o que não é zona e toca num pino
        o = {cb.itens[j].origem for i in itens_pino[pino] for j in cb.contactos.get(i, ())} - {None}
        o = {x for x in o if x[0] != "zone"}
        if o and _separa(cb, pads, itens_pino, nomes, set().union(*(por_origem[x] for x in o)), dentro) > base:
            return Corte(o, f"as {len(o)} pistas e vias que tocam no pino {pino[0]}.{pino[1]}")
    tudo = set(por_origem)
    if tudo and _separa(cb, pads, itens_pino, nomes, set().union(*por_origem.values()), dentro) > base:
        zonas = sum(o[0] == "zone" for o in tudo)
        return Corte(tudo, f"todo o cobre da net ({len(tudo) - zonas} pistas e vias, {zonas} zonas): nenhuma pista sozinha a separa")
    return None


# --- pontes de solda ------------------------------------------------------------------------------------------


@dataclass
class Ponte:
    a: tuple[str, str]  # (ref, pino)
    b: tuple[str, str]
    mm: float  # distância entre os pads
    camada: str
    linha: tuple[float, float, float, float]  # de um pad ao outro, no sítio mais perto


def _mais_perto(f, g) -> tuple[float, tuple[float, float, float, float]]:
    """A distância entre duas formas de cobre e a linha mais curta de uma à outra."""
    fa, ga = ([(x.seg, x.r)] if isinstance(x, cobre.Cap) else [(e, 0.0) for e in x.edges] for x in (f, g))
    melhor = (math.inf, (0.0, 0.0, 0.0, 0.0))
    for (s, r), (t, q) in ((x, y) for x in fa for y in ga):
        for (px, py), (ax, ay, bx, by), troca in ((s[:2], t, False), (s[2:], t, False), (t[:2], s, True), (t[2:], s, True)):
            c2 = (bx - ax) ** 2 + (by - ay) ** 2
            u = max(0.0, min(1.0, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / c2)) if c2 else 0.0
            qx, qy = ax + u * (bx - ax), ay + u * (by - ay)
            d = math.hypot(px - qx, py - qy) - r - q
            if d < melhor[0]:
                melhor = (d, (qx, qy, px, py) if troca else (px, py, qx, qy))
    return melhor


def ponte(cb: cobre.Cobre, a: tuple[str, str], b: tuple[str, str], pads: dict | None = None) -> Ponte | None:
    """Onde uma ponte de solda junta estes pinos sem passar por cobre de outra net; None se não há sítio."""
    pads = pads or cb.pads()
    ops = []
    for i in pads.get(a, ()):
        for j in pads.get(b, ()):
            x, y = cb.itens[i], cb.itens[j]
            for c in sorted(x.camadas & y.camadas & {"F.Cu", "B.Cu"}):
                ops += [(*_mais_perto(f, g), c, i, j) for f in x.formas for g in y.formas]
    for d, linha, c, i, j in sorted(ops):
        troco = cobre.Cap(*linha, PONTE_MM / 2)
        ilhas = {cb.ilha[i], cb.ilha[j]}
        if not any(c in it.camadas and cb.ilha[k] not in ilhas and it.so_net is None and any(cobre._touch(troco, f) for f in it.formas)
                   for k, it in enumerate(cb.itens) if cobre._bbox_hit(troco.bbox, it.bbox)):
            return Ponte(a, b, max(d, 0.0), c, linha)
    return None


def vizinhos(nl, cb: cobre.Cobre, perto_mm: float = CURTO_MM) -> list[Ponte]:
    """Os pares de nets com pads tão perto que a solda os pode juntar: uma ponte por par, a mais curta."""
    net_de = {(c.ref, p.number): p.net for c in nl.components.values() for p in c.pins.values() if p.net and not p.net.startswith("unconnected-")}
    pads = cb.pads()
    por_celula: dict[tuple[int, int], list] = defaultdict(list)
    for pino, idx in pads.items():
        for i in idx if pino in net_de else ():
            x1, y1, x2, y2 = cb.itens[i].bbox
            for cx in range(int((x1 - perto_mm) // 5), int((x2 + perto_mm) // 5) + 1):
                for cy in range(int((y1 - perto_mm) // 5), int((y2 + perto_mm) // 5) + 1):
                    por_celula[(cx, cy)].append((pino, i))
    pares: dict[frozenset, dict[tuple, float]] = defaultdict(dict)
    for la in por_celula.values():
        for n, (p, i) in enumerate(la):
            for q, j in la[n + 1:]:
                x, y = cb.itens[i], cb.itens[j]
                if net_de[p] == net_de[q] or cb.ilha[i] == cb.ilha[j] or not x.camadas & y.camadas or not cobre._bbox_hit(x.bbox, y.bbox, perto_mm):
                    continue
                d = min(_mais_perto(f, g)[0] for f in x.formas for g in y.formas)
                if d <= perto_mm:
                    par, chave = pares[frozenset((net_de[p], net_de[q]))], tuple(sorted((p, q)))
                    par[chave] = min(d, par.get(chave, d))
    out = []
    for par in pares.values():
        for (p, q), _ in sorted(par.items(), key=lambda x: (x[1], x[0])):
            if (x := ponte(cb, p, q, pads)) is not None:
                out.append(x)
                break
    return sorted(out, key=lambda x: (x.a, x.b))


# --- fazer a cópia -------------------------------------------------------------------------------------------


def aplicar(avarias: list[str], cfg, sch: Path, pcb: Path | None, pasta: Path, nl=None, cb=None, externos=None) -> Placa:
    """Copia a placa para `pasta` com estas avarias. `nl` e `cb`: o esquemático e o cobre, se já se leram.
    `externos`: função que dá os [[externo]] da placa quando o .pcb_sim não os tem."""
    pedidos = [(a, *ler(a)) for a in avarias]
    cfg = copy.deepcopy(cfg)
    folhas = kicad.folhas(sch)
    pcb = Path(pcb) if pcb is not None else None
    ficheiros = [Path(os.path.abspath(f)) for f in folhas if f.exists()]
    raiz = Path(os.path.commonpath([str(f.parent) for f in ficheiros] + ([str(Path(os.path.abspath(pcb)).parent)] if pcb else [])))
    novo = lambda f: pasta / Path(os.path.abspath(f)).relative_to(raiz)  # noqa: E731
    pasta.mkdir(parents=True, exist_ok=True)
    textos = {novo(f): f.read_text(encoding="utf-8") for f in ficheiros}
    placa = Placa(cfg, novo(sch), novo(pcb) if pcb else None)
    if pcb:
        textos[placa.pcb] = pcb.read_text(encoding="utf-8")

    fora: set[tuple[str, int]] = set()
    novas: list[str] = []
    for texto, tipo, alvo, valor in pedidos:
        if tipo == "cortar":
            if pcb is None:
                raise ErroAvaria(f"{texto!r}: o projeto não tem PCB onde cortar")
            nl = nl or kicad.load(sch)
            cb = cb or cobre.load_copper(pcb)
            net = next((n for n in nl.nets if n.lstrip("/") == alvo.lstrip("/")), None)
            if net is None:
                raise ErroAvaria(f"{texto!r}: não há a net {alvo} no esquemático")
            corte = onde_cortar(nl, cb, net)
            if corte is None:
                raise ErroAvaria(f"{texto!r}: nenhum corte separa pinos desta net")
            fora |= corte.origens
            placa.feito.append(f"cortar {alvo}: {corte.descricao}")
        elif tipo == "curto":
            if pcb is None:
                raise ErroAvaria(f"{texto!r}: o projeto não tem PCB onde fazer a ponte")
            cb = cb or cobre.load_copper(pcb)
            pinos = [tuple(p.split(".", 1)) for p in (alvo, valor)]
            if faltam := [".".join(p) for p in pinos if p not in cb.pads()]:
                raise ErroAvaria(f"{texto!r}: não há o pad {faltam[0]} na PCB")
            p = ponte(cb, *pinos)
            if p is None:
                raise ErroAvaria(f"{texto!r}: nenhuma ponte junta estes pads sem tocar noutra net")
            x1, y1, x2, y2 = p.linha
            novas.append(f'(gr_line (start {x1:.5f} {y1:.5f}) (end {x2:.5f} {y2:.5f}) (stroke (width {PONTE_MM}) (type solid)) (layer "{p.camada}"))')
            placa.feito.append(f"curto entre {alvo} e {valor}: pads a " + f"{p.mm:.2f} mm".replace(".", ","))
        elif tipo == "valor":
            n = 0
            for f, t in textos.items():
                if f != placa.pcb:
                    textos[f], quantos = trocar_valor(t, alvo, valor)
                    n += quantos
            if not n:
                raise ErroAvaria(f"{texto!r}: não há a peça {alvo} no esquemático")
            placa.feito.append(f"valor de {alvo}: {valor}")
        else:
            v = float(valor.replace(",", "."))
            if cfg.externos is None or not any(str(e["id"]) == alvo for e in cfg.externos):
                cfg.externos = [*(cfg.externos or []), *(e for e in (externos() if externos else []) if str(e["id"]) == alvo)]
            e = next((e for e in cfg.externos if str(e["id"]) == alvo), None)
            if e is None:
                raise ErroAvaria(f"{texto!r}: não há a fonte {alvo}")
            if not e.get("ligado", True):
                raise ErroAvaria(f"{texto!r}: a fonte {alvo} está desligada no .pcb_sim")
            e["parametros"] = {**(e.get("parametros") or {}), "tensao_v": v}
            placa.feito.append(f"{alvo} a {v:g} V".replace(".", ","))
    if fora:
        t = textos[placa.pcb]
        contagem: dict[str, int] = defaultdict(int)
        trocos = []
        for nome, a, b in filhos(t):
            if (nome, contagem[nome]) in fora:
                trocos.append((a, b))
            contagem[nome] += 1
        if len(trocos) != len(fora):
            raise ErroAvaria("não encontrei no .kicad_pcb o cobre a cortar")
        textos[placa.pcb] = sem(t, trocos)
    if novas:
        t = textos[placa.pcb].rstrip()
        textos[placa.pcb] = t[:-1] + "\n".join(novas) + "\n)\n"
    for f, t in textos.items():
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(t, encoding="utf-8")
    _ao_lado(Path(sch), placa.sch.parent)
    valores = {alvo: valor for _, tipo, alvo, valor in pedidos if tipo == "valor"}
    if valores:
        lido = kicad.load(placa.sch)
        for ref, valor in valores.items():
            c = lido.components.get(ref)
            if c is None or c.value != valor:
                raise ErroAvaria(f"o valor de {ref} não mudou na cópia (ficou {c.value if c else 'sem a peça'!r})")
    return placa


def _ao_lado(sch: Path, destino: Path) -> None:
    """O que o pcbsim e o KiCad leem ao lado do esquemático: as fichas do projeto e os modelos SPICE."""
    if (bib := sch.parent / "pcbsim-biblioteca").is_dir():
        shutil.copytree(bib, destino / bib.name, ignore=shutil.ignore_patterns("modelos3d"), dirs_exist_ok=True)
    for f in sch.parent.iterdir():
        if f.is_file() and (f.suffix.lower() in (".lib", ".mod", ".sub", ".cir", ".spice", ".kicad_pro") or f.name == "sym-lib-table"):
            shutil.copy(f, destino / f.name)
