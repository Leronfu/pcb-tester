"""Descarga eletrostática nos conectores: que linhas não têm proteção, e quanto chega aos CIs nas que têm.

O impulso é o da IEC 61000-4-2, nível 4 (8 kV por contacto): 30 A de pico com 0,8 ns de subida, 16 A aos 30 ns e 8 A aos
60 ns. Contas à mão, sem o ngspice (que só aceita um circuito por processo) e sem a IA:

    conector ──────┬──── L2 ──── Rs ──── pino do CI (díodo de proteção: V_DIODO + R_CI · i)
       I(t)        │
                   L1 (o ramal até ao TVS, o próprio TVS e a volta dele à massa)
                   TVS (Vbr + Rd · i)

As indutâncias são as das pistas da placa (microstrip sobre o plano mais perto). O que manda é a indutância em série
com o TVS: com uma subida de 30 A em 0,8 ns, cada nH são uns 30 V. A corrente no pino compara-se com o pico do ensaio
HBM de 2 kV (1,33 A), o que a maioria dos CIs aguenta. É uma estimativa: serve para ver que linhas estão mal, e não
substitui o ensaio com a pistola. Por isso nada aqui dá "falhou".
"""

from __future__ import annotations

import heapq
import math
import re
from dataclasses import dataclass, field

from .biblioteca import Biblioteca, _natural, nao_montado, valor_de
from .cobre import Cap, Cobre
from .nomes import e_massa

# Soma de duas funções de Heidler (n = 1,8), ajustada aos quatro pontos da norma: i1 (A), t1, t2 (ns), i2 (A), t3, t4 (ns).
_ONDA = (33.3615586, 1.08100011, 1.97691978, 18.6037598, 11.9942402, 36.8651683)
_N = 1.8
Q_C = 150e-12 * 8000  # a carga da pistola: 150 pF a 8 kV (C)
V_PISTOLA, R_PISTOLA = 8000.0, 330.0

I_HBM_A = 2000 / 1500  # pico do ensaio HBM a 2 kV
I_30NS_A = 16.0  # a corrente da norma aos 30 ns, quando o TVS já conduz
V_DIODO = 0.7
R_CI = 1.0  # resistência do díodo de proteção do pino (suposto)
R_TVS = 1.0  # resistência dinâmica de um TVS sem ela na ficha (suposto)
L_TVS_NH = 0.5  # indutância do encapsulamento do TVS (suposto)
SOBE_V = 0.5  # quanto um rail pode subir com a descarga sem ser preciso olhar (suposto)
R_SERIE_MAX = 1000.0  # até aqui uma resistência entre o conector e o CI deixa passar a descarga

AVALANCHE = 1.3  # a tensão a que um MOSFET entra em avalanche, sobre o VDS máximo (suposto)

_SEMICONDUTORES = {"led", "diodo", "npn", "pnp", "nmos", "pmos", "opto", "potenciometro", "cristal", "fonte_corrente"}
_CIS = {"mcu", "ci", "buffer", "logica", "ampop", "comparador", "temporizador", "flipflop", "regulador", "sensor", "ecra"}


def onda(t_ns: float) -> float:
    """A corrente da descarga (A) aos `t_ns`."""
    i1, t1, t2, i2, t3, t4 = _ONDA

    def heidler(i, a, b):
        k = math.exp(-(a / b) * (_N * b / a) ** (1 / _N))
        x = (t_ns / a) ** _N
        return i / k * x / (1 + x) * math.exp(-t_ns / b)

    return heidler(i1, t1, t2) + heidler(i2, t3, t4) if t_ns > 0 else 0.0


def impulso(l_tvs: float, l_ci: float, rs: float, vbr: float, rd: float, escala: float = 1.0, dt: float = 0.02, fim: float = 100.0) -> tuple[float, float]:
    """(pico da corrente no pino do CI em A, pico da tensão no pino em V). Indutâncias em nH e tempos em ns: L·di/dt dá V."""
    l = max(l_tvs + l_ci, 1e-3)
    ip = pico = antes = 0.0
    for k in range(1, int(fim / dt) + 1):
        i = escala * onda(k * dt)
        fonte = vbr - V_DIODO + rd * i + l_tvs * (i - antes) / dt
        ip = min(max((ip + dt * fonte / l) / (1 + dt * (rd + rs + R_CI) / l), 0.0), max(i, 0.0))
        pico, antes = max(pico, ip), i
    return pico, V_DIODO + R_CI * pico


@dataclass
class Linha:
    """Um pino de um conector que se pode tocar."""

    pino: str  # "J1.2"
    net: str
    tipo: str  # "sem" | "impulso" | "rail" | "grampo" | "aguenta" | "tvs_sem_ficha" | "tvs_sem_massa" | "sem_percurso" | "sem_ci"
    cis: list[str] = field(default_factory=list)
    tvs: str = ""
    i_a: float | None = None  # o pico no pino do CI
    v: float | None = None  # a tensão no pino do CI, ou quanto o rail sobe
    c_f: float = 0.0  # num rail, a capacidade à massa
    limite: float | None = None  # num "grampo", o pico que a ficha dele diz
    motivo: str = ""  # num "aguenta", porquê
    como: str = ""


# --- indutância dos percursos ---------------------------------------------------------------------------------


def nh_por_mm(largura: float, altura: float, espessura: float = 0.035) -> float:
    """Microstrip (IPC-2141): L' = Z0 · tpd ≈ 0,2 · ln(5,98 h / (0,8 w + t)) nH/mm."""
    return 0.2 * math.log(max(5.98 * altura / (0.8 * largura + espessura), 1.2))


class _Percursos:
    """O cobre como um grafo: nos nós os contactos entre itens, nos arcos a indutância de um contacto ao outro."""

    def __init__(self, cb: Cobre, z: dict[str, float]):
        self.cb, self.z = cb, z
        com_massa = {c for it in cb.itens if it.tipo == "zona" and e_massa(it.net_ficheiro) for c in it.camadas if c in z}
        self.espessura = max(z.values(), default=1.6) or 1.6
        self.h = {c: min((abs(z[c] - z[m]) for m in com_massa if m != c), default=10.0) for c in z}  # sem plano: volta a 10 mm
        self.pads = cb.pads()

    def _ponto(self, i: int, j: int) -> tuple[float, float]:
        """Onde estes dois itens se tocam."""
        a, b = self.cb.itens[i], self.cb.itens[j]
        for x, y in ((a, b), (b, a)):
            if x.tipo in ("via", "pad") and y.tipo != "zona" or x.tipo == "via":
                f = x.formas[0]
                return (f.seg[0] + f.seg[2]) / 2 if isinstance(f, Cap) else x.x or (f.bbox[0] + f.bbox[2]) / 2, (
                    (f.seg[1] + f.seg[3]) / 2 if isinstance(f, Cap) else x.y or (f.bbox[1] + f.bbox[3]) / 2)
        melhor = None
        for f in a.formas:
            for g in b.formas:
                for p, q in ((f, g), (g, f)):
                    if isinstance(p, Cap):
                        for x, y in (p.seg[:2], p.seg[2:]):
                            d = _fora(q, x, y)
                            if melhor is None or d < melhor[0]:
                                melhor = (d, (x, y))
        if melhor is None:  # dois polígonos
            u, v = a.bbox, b.bbox
            return (max(u[0], v[0]) + min(u[2], v[2])) / 2, (max(u[1], v[1]) + min(u[3], v[3])) / 2
        return melhor[1]

    def _custo(self, i: int, p, q, ca: str, cb: str) -> float:
        """nH dentro do item `i`, do ponto p (na camada ca) ao ponto q (na cb)."""
        it = self.cb.itens[i]
        if ca != cb and ca in self.z and cb in self.z:
            h = abs(self.z[ca] - self.z[cb])
            d = it.broca or 0.3
            return 0.2 * h * (math.log(max(4 * h / d, 1.0)) + 1)
        if it.tipo in ("pista", "desenho") and isinstance(it.formas[0], Cap):
            return nh_por_mm(2 * it.formas[0].r, self.h.get(ca, 10.0)) * math.dist(p, q)
        lado = max(min(it.bbox[2] - it.bbox[0], it.bbox[3] - it.bbox[1]), 0.3) if it.tipo == "pad" else 5.0
        return nh_por_mm(min(lado, 5.0), self.h.get(ca, 10.0)) * math.dist(p, q) if it.tipo == "zona" else 0.0

    def nh(self, de: tuple[str, str], para: set[int]) -> float | None:
        """A menor indutância do pad `de` até um dos itens `para`; None se não estão ligados."""
        itens = self.cb.itens
        fila = []
        for i in self.pads.get(de, ()):
            for c in itens[i].camadas:
                fila.append((0.0, i, self._centro(i), c))
        custo: dict[tuple, float] = {}
        while fila:
            d, i, p, cam = heapq.heappop(fila)
            chave = (i, round(p[0], 2), round(p[1], 2), cam)
            if custo.get(chave, math.inf) <= d:
                continue
            custo[chave] = d
            if i in para:
                return d
            for j in self.cb.contactos.get(i, ()):
                q = self._ponto(i, j)
                for c in itens[i].camadas & itens[j].camadas:
                    novo = d + self._custo(i, p, q, cam, c)
                    if custo.get((j, round(q[0], 2), round(q[1], 2), c), math.inf) > novo:
                        heapq.heappush(fila, (novo, j, q, c))
        return None

    def _centro(self, i: int) -> tuple[float, float]:
        b = self.cb.itens[i].bbox
        return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    def entre(self, a: tuple[str, str], b: tuple[str, str]) -> float | None:
        return self.nh(a, set(self.pads.get(b, ())))

    def ate_a_massa(self, tvs: tuple[str, str]) -> float:
        """Do pad de massa do TVS ao plano; sem plano, 10 mm de pista fina (suposto)."""
        zonas = {i for i, it in enumerate(self.cb.itens) if it.tipo == "zona" and e_massa(it.net_ficheiro)}
        d = self.nh(tvs, zonas) if zonas else None
        return nh_por_mm(0.3, 10.0) * 10 if d is None else d


def _fora(f, x: float, y: float) -> float:
    """Distância de um ponto a uma forma; 0 ou menos lá dentro."""
    from .cobre import _pt_seg

    if isinstance(f, Cap):
        return _pt_seg(x, y, *f.seg) - f.r
    return -1.0 if f.contains(x, y) else min((_pt_seg(x, y, *e) for e in f.edges_near((x - 1, y - 1, x + 1, y + 1))), default=1.0)


# --- as linhas da placa ----------------------------------------------------------------------------------------


def _tvs(c, r, pino: str) -> tuple[float, float, bool] | None:
    """(Vbr, resistência dinâmica, se a resistência é suposta) de uma proteção neste pino; None sem a tensão de rutura na ficha."""
    extra = str((getattr(r.peca, "spice", None) or {}).get("extra", ""))
    do_modelo = {k: float(v) for k, v in re.findall(r"(\w+)=([\d.]+(?:e-?\d+)?)(?![\w.])", extra)}
    vbr = r.do_pino("vbr_pinos_v", pino) or r.limite("vbr_v") or do_modelo.get("vbr")
    rd = r.do_pino("r_din_pinos_ohm", pino) or r.limite("r_din_ohm") or do_modelo.get("r_din")
    return (float(vbr), float(rd or R_TVS), rd is None) if vbr else None


def linhas(nl, bib: Biblioteca, rails: dict[str, float], cb: Cobre | None, z: dict[str, float] | None) -> list[Linha]:
    """Os pinos dos conectores que não são massa: uma linha por net."""
    pecas = {c.ref: (c, bib.identificar(c)) for c in nl.components.values() if not nao_montado(c)}
    tipo = {ref: r.tipo if r else "" for ref, (_, r) in pecas.items()}
    percursos = _Percursos(cb, z) if cb is not None and z else None
    out, vistas = [], set()
    for ref in sorted((x for x, t in tipo.items() if t == "conector"), key=_natural):
        for num, p in sorted(pecas[ref][0].pins.items(), key=lambda x: _natural(x[0])):
            if not p.net or p.net in vistas or p.net.startswith("unconnected-") or e_massa(p.net):
                continue
            vistas.add(p.net)
            out.append(_linha((ref, num), p.net, nl, bib, pecas, tipo, rails, percursos))
    return out


def _linha(con, net: str, nl, bib, pecas, tipo, rails, percursos) -> Linha:
    aqui = [(ref, pin) for ref, pin in nl.nets[net] if ref in pecas]
    x = Linha(".".join(con), net, "sem_ci")
    # Do outro lado de uma proteção que a linha atravessa (USBLC6: pinos 1 e 6) e de uma resistência em série.
    alcance: list[tuple[str, float, tuple | None, tuple | None]] = [(net, 0.0, None, None)]  # net, Rs, pad onde sai, pad onde entra
    protecao = None
    for ref, pin in aqui:
        c = pecas[ref][0]
        if tipo[ref] == "protecao" and protecao is None:
            massa = next((n for n, q in c.pins.items() if e_massa(q.net)), None)
            protecao = (ref, pin, massa)
            nome = c.pins[pin].name
            alcance += [(q.net, 0.0, (ref, pin), (ref, n)) for n, q in c.pins.items() if nome and nome == q.name and q.net not in ("", net) and not e_massa(q.net)]
    for n, _, _, _ in list(alcance):
        for ref, pin in nl.nets.get(n, ()):
            if tipo.get(ref) == "resistencia" and (v := valor_de(pecas[ref][0], "R")) is not None and v <= R_SERIE_MAX:
                alcance += [(q.net, v, (ref, pin), (ref, m)) for m, q in pecas[ref][0].pins.items()
                            if q.net and q.net not in (n, net) and q.net not in rails and not e_massa(q.net)]
    # Uma proteção do lado do CI, depois da resistência, também conta.
    if protecao is None:
        for n, _, _, _ in alcance[1:]:
            for ref, pin in nl.nets.get(n, ()):
                if tipo.get(ref) == "protecao" and protecao is None:
                    protecao = (ref, pin, next((m for m, q in pecas[ref][0].pins.items() if e_massa(q.net)), None))
    alvos = [(ref, pin, rs, sai, entra) for n, rs, sai, entra in alcance for ref, pin in nl.nets.get(n, ()) if tipo.get(ref) in _CIS]
    x.cis = sorted({a[0] for a in alvos}, key=_natural)
    if protecao:
        x.tvs = protecao[0]
    longe = protecao is not None and pecas[x.tvs][0].pins[protecao[1]].net != net  # do outro lado da resistência
    if longe and any(a[3] is None for a in alvos):  # há um CI antes da resistência: a esse, a proteção não serve
        alvos, protecao, x.tvs, longe = [a for a in alvos if a[3] is None], None, "", False
    dados = _tvs(*pecas[x.tvs], protecao[1]) if x.tvs else None
    if net in rails:
        x.tipo = "rail"
        x.c_f = sum(valor_de(pecas[ref][0], "F") or 0.0 for ref, _ in aqui
                    if tipo[ref] == "condensador" and any(e_massa(q.net) for q in pecas[ref][0].pins.values()))
        x.v = Q_C / x.c_f if x.c_f else None
        if dados and protecao[2]:
            x.i_a, x.v = 0.0, min(x.v if x.v is not None else math.inf, max(0.0, dados[0] + dados[1] * I_30NS_A - rails[net]))
        return x
    aguentam = {(ref, pin): v for ref, pin, *_ in alvos if (v := pecas[ref][1].esd_contacto(pin)) >= V_PISTOLA}
    if aguentam and len(aguentam) == len({a[:2] for a in alvos}):  # a datasheet garante-o: a estimativa não acrescenta nada
        x.tipo, x.motivo = "aguenta", " e ".join(dict.fromkeys(f"o {ref} aguenta {_n(v / 1000, 0)} kV por contacto" for (ref, _), v in aguentam.items()))
        x.como = "; ".join(dict.fromkeys(f"{ref}: {_n(v / 1000, 0)} kV por contacto na ficha (IEC 61000-4-2)" for (ref, _), v in aguentam.items()))
        return x
    alvos = [a for a in alvos if a[:2] not in aguentam]
    if not alvos:
        return _sem_ci(x, nl, pecas, tipo, rails)
    if not protecao:
        rs = min(a[2] for a in alvos)
        x.tipo, x.i_a = "sem", onda_pico() * R_PISTOLA / (R_PISTOLA + rs)
        x.como = f"{_n(V_PISTOLA / 1000, 0)} kV por {_n(R_PISTOLA, 0)} Ω da pistola" + (f" mais {_n(rs, 0)} Ω em série" if rs else "") + ", sem nada que a desvie do CI."
        return x
    if protecao[2] is None:
        x.tipo = "tvs_sem_massa"
        return x
    if dados is None and (pico := pecas[x.tvs][1].limite("ifsm_a")):  # díodos de sinal às alimentações, e não um TVS
        rs = min(a[2] for a in alvos) if longe else 0.0
        x.tipo, x.i_a, x.limite = "grampo", onda_pico() * R_PISTOLA / (R_PISTOLA + rs), pico
        x.como = (f"{_n(V_PISTOLA / 1000, 0)} kV por {_n(R_PISTOLA, 0)} Ω da pistola" + (f" mais {_n(rs, 0)} Ω em série" if rs else "")
                  + f"; máximo: corrente de pico não repetitiva da ficha do {x.tvs}, que é para impulsos muito mais longos.")
        return x
    if dados is None:
        x.tipo = "tvs_sem_ficha"
        return x
    x.tipo = "impulso"
    vbr, rd, suposta = dados
    pior = None
    for ref, pin, rs, sai, entra in alvos:
        ramos = _ramos(percursos, con, protecao, (ref, pin), sai, entra) if percursos else None
        if ramos is None:
            continue
        l1, l2 = ramos
        l1 += L_TVS_NH + percursos.ate_a_massa((protecao[0], protecao[2]))
        # Com o TVS depois da resistência, ela limita a descarga toda e já não está entre o TVS e o CI.
        i, v = impulso(l1, l2, 0.0, vbr, rd, R_PISTOLA / (R_PISTOLA + rs)) if longe else impulso(l1, l2, rs, vbr, rd)
        if pior is None or i > pior[0]:
            pior = (i, v, ref, l1, l2, rs)
    if pior is None:
        x.tipo = "sem_percurso"
        return x
    x.i_a, x.v, ci, l1, l2, rs = pior
    x.cis = [ci]
    x.como = (f"IEC 61000-4-2, 8 kV por contacto (30 A em 0,8 ns). {x.tvs}: {_n(vbr, 1)} V + {_n(rd, 2)} Ω{' supostos' if suposta else ''}, com {_n(l1, 1)} nH "
              f"no ramal e na volta à massa; até ao {ci}, {_n(l2, 1)} nH{f' e {_n(rs, 0)} Ω' if rs and not longe else f' (os {_n(rs, 0)} Ω em série estão antes do TVS)' if rs else ''} e um díodo de {_n(R_CI, 0)} Ω no pino (suposto). "
              "Limite: pico do ensaio HBM de 2 kV, 2000 V / 1500 Ω.")
    return x


def _sem_ci(x: Linha, nl, pecas, tipo, rails) -> Linha:
    """Uma linha sem CI a menos de 1 kΩ: "aguenta" se nada do que lá está se estraga com a descarga, senão fica "sem_ci"."""
    # A menor resistência em série até cada net; não se passa por um rail nem pela massa, que a descarga carrega por inteiro.
    menor, fila = {}, [(0.0, x.net)]
    while fila:
        r, n = heapq.heappop(fila)
        if n in menor:
            continue
        menor[n] = r
        for ref, pin in nl.nets.get(n, ()):
            if tipo.get(ref) not in ("resistencia", "fusivel"):
                continue
            v = 0.0 if tipo[ref] == "fusivel" else valor_de(pecas[ref][0], "R")
            for m, q in pecas[ref][0].pins.items():
                if v is not None and m != pin and q.net and q.net not in menor and q.net not in rails and not e_massa(q.net):
                    heapq.heappush(fila, (r + v, q.net))
    porque, contas, longe = [], [], None
    for n, rs in menor.items():
        for ref, pin in nl.nets.get(n, ()):
            t, r = tipo.get(ref), pecas[ref][1] if ref in pecas else None
            if r is None:
                if ref in pecas:
                    return x  # uma peça que não se conhece
                continue
            if t in ("protecao", "conector", "resistencia", "fusivel", "mecanico", "jumper", "botao", "interruptor"):
                continue
            if rs > R_SERIE_MAX:
                if t in _CIS or t in _SEMICONDUTORES:
                    longe = min(longe or (rs, ref), (rs, ref))
                continue
            if t == "condensador" and rs > 0:
                continue
            i = onda_pico() * R_PISTOLA / (R_PISTOLA + rs)
            if t == "nmos" and (d := r.pino("d")) is not None and d.net == n:
                vds, energia, i_max = (r.limite(k) for k in ("v_ds_max_v", "e_avalanche_j", "i_avalanche_a"))
                e = Q_C * AVALANCHE * (vds or 0.0)
                if not (vds and energia and i_max) or i > i_max or e > energia:
                    return x
                porque.append(f"o {ref} absorve-a em avalanche")
                contas.append(f"{ref}: {_n(i, 0)} A de pico (ensaiado a {_n(i_max, 0)} A) e E = {_n(Q_C * 1e6, 1)} µC · {_n(AVALANCHE, 1)} · {_n(vds, 0)} V = "
                              f"{_n(e * 1e3, 2)} mJ, com {_n(energia * 1e3, 0)} mJ de máximo")
            elif t == "diodo" and (pico := r.limite("ifsm_a")) and i <= pico:
                porque.append(f"o {ref} aguenta o pico")
                contas.append(f"{ref}: {_n(i, 0)} A de pico, com {_n(pico, 0)} A de máximo não repetitivo")
            else:
                return x
    if longe is not None:
        i = V_PISTOLA / (R_PISTOLA + longe[0])
        if i > I_HBM_A:
            return x
        porque.append(f"até ao {longe[1]} há {_ohm(longe[0])} em série")
        contas.append(f"{longe[1]}: 8 kV / (330 Ω + {_ohm(longe[0])}) = {_n(i * 1e3, 1)} mA, com {_n(I_HBM_A, 2)} A do ensaio HBM de 2 kV, "
                      "se não saltar um arco por cima das resistências")
    x.tipo, x.motivo, x.como = "aguenta", " e ".join(porque) or "não chega a nenhum semicondutor", "; ".join(contas)
    return x


def _ohm(r: float) -> str:
    return f"{r / 1e6:.3g} MΩ".replace(".", ",") if r >= 1e6 else f"{r / 1e3:.3g} kΩ".replace(".", ",")


def onda_pico() -> float:
    return max(onda(k * 0.02) for k in range(1, 200))


def _ramos(p: _Percursos, con, protecao, ci, sai, entra) -> tuple[float, float] | None:
    """(nH do ramal até ao TVS, nH até ao CI); None se o cobre não os liga. Com as três distâncias entre conector, TVS e CI, o ponto onde a pista se
    divide fica a (d_ct + d_ti - d_ci) / 2 do TVS."""
    tvs = protecao[:2]
    if sai is not None and sai[0] == protecao[0]:  # a linha passa pelos pads do TVS: não há ramal
        d = p.entre(entra, ci)
        return (0.0, d) if d is not None else None
    if sai is not None:  # resistência em série entre o conector e o CI
        depois = p.entre(entra, ci) or 0.0
        if (d_ti := p.entre(tvs, sai)) is None:  # o TVS está do lado do CI
            d_ti, d_ci = p.entre(tvs, ci), depois
            d_te = p.entre(tvs, entra)
            if d_ti is None or d_te is None:
                return None
            ramal = max(0.0, (d_te + d_ti - d_ci) / 2)
            return ramal, max(0.0, d_ti - ramal)
        d_ct, d_cr = p.entre(con, tvs), p.entre(con, sai)
        if d_ct is None or d_cr is None:
            return None
        ramal = max(0.0, (d_ct + d_ti - d_cr) / 2)
        return ramal, max(0.0, d_ti - ramal) + depois
    d_ct, d_ti, d_ci = p.entre(con, tvs), p.entre(tvs, ci), p.entre(con, ci)
    if d_ct is None or d_ti is None or d_ci is None:
        return None
    ramal = max(0.0, (d_ct + d_ti - d_ci) / 2)
    return ramal, max(0.0, d_ti - ramal)


def _n(x: float, casas: int = 2) -> str:
    return f"{x:.{casas}f}".replace(".", ",")
