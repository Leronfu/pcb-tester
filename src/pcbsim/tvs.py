"""Os TVS contra as peças que protegem: a que tensão limitam, e se ficam sem conduzir em funcionamento normal.

Um TVS bem ligado não protege nada se limitar acima do máximo absoluto das peças da linha: elas estragam-se primeiro.

    V = Vbr + Rd · I        contra o menor máximo das peças da linha

O I é a corrente de pico que a sobretensão mete no TVS. Vem de fora da placa (um cabo comprido, um motor, uma descarga):
é o `i_pico_a` do `[tvs]` do .pcb_sim ou, sem ele, a da IEC 61000-4-2 aos 30 ns (`esd.I_30NS_A`), e diz-se que é suposta.

A linha é a net do TVS e as que ficam do outro lado de um fusível, de uma bobine, de uma resistência de menos de `R_FIO_OHM`
ou de uma proteção que ela atravessa (USBLC6: pinos 1 e 6): uma sobretensão lenta chega lá inteira. Atrás de outra
resistência ou de um díodo a tensão no pino é outra, e não se compara. Um máximo que a ficha não diz fica por testar.

Um pino do MCU nunca dá "falhou", só "ver": um TVS que não conduza a 3,3 V só tem 0,3 V até ao máximo do pino, e para
limitar aí 16 A precisava de menos de 0,02 Ω. Supõe-se que os díodos internos do pino levam o que ele deixa passar, como
no `esd.py`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from .biblioteca import Biblioteca, _natural, ligado, nao_montado, valor_de
from .esd import _CIS, I_30NS_A, _tvs
from .nomes import e_massa

R_FIO_OHM = 0.1  # uma resistência abaixo disto (0 Ω, um shunt) não segura nada
V_NADA = 0.01  # uma linha que a solução DC deixa a zero não prova nada
_TRANSISTORES = {"nmos", "pmos", "npn", "pnp"}
_ESTADOS = ("falhou", "ver", "passou")  # do pior para o melhor


@dataclass
class Pino:
    """Um pino ligado à linha de um TVS."""

    ref: str
    onde: str  # "na alimentação", "no GPIO19", "no CANH"
    maximo: float | None  # em relação à massa (V); None: não se sabe
    campo: str  # o campo da ficha que o diz ou que falta; "ficha": falta a ficha toda; "": depende dos outros pinos

    @property
    def do_mcu(self) -> bool:
        """Um GPIO ou o EN do MCU (a alimentação dele não é)."""
        return self.campo == "v_max_pino_v"


@dataclass
class Linha:
    """Um TVS e uma das linhas a que está ligado."""

    tvs: str
    net: str
    nets: list[str]  # a linha toda, com a do TVS primeiro
    problema: str = ""  # "sem_massa" | "ao_contrario" | "grampo" | "sem_ficha": não se sabe a que tensão limita
    vbr: float = 0.0  # tensão de rutura típica (V)
    vbr_max: float | None = None
    rd: float = 0.0
    rd_suposta: bool = False
    vrwm: float | None = None  # até aqui não conduz
    i_a: float = I_30NS_A
    i_suposta: bool = True
    pinos: list[Pino] = field(default_factory=list)
    acima: list[str] = field(default_factory=list)  # os outros TVS da linha, que limitam mais acima
    protege: bool = True  # False: outro TVS da mesma linha limita mais abaixo

    @property
    def v_tipica(self) -> float:
        return self.vbr + self.rd * self.i_a

    @property
    def v_limite(self) -> float:
        """No pior caso: com a tensão de rutura máxima, se a ficha a diz."""
        return max(self.vbr, self.vbr_max or 0.0) + self.rd * self.i_a

    def estado_de(self, p: Pino) -> str:
        """"falhou" se já a rutura passa do máximo, ou se passa dele com a corrente do .pcb_sim; "ver" se só passa com
        valores supostos ou com a rutura no máximo dela, e sempre que passa num pino do MCU."""
        if self.v_limite <= p.maximo:
            return "passou"
        certo = self.vbr > p.maximo or self.v_tipica > p.maximo and not self.i_suposta and not self.rd_suposta
        return "falhou" if certo and not p.do_mcu else "ver"

    @property
    def fraco(self) -> Pino | None:
        """O pino que decide, dos que têm o máximo na ficha: o de pior estado e, com o mesmo, o que aguenta menos."""
        return min((p for p in self.pinos if p.maximo is not None), key=lambda p: (_ESTADOS.index(self.estado_de(p)), p.maximo), default=None)

    @property
    def estado(self) -> str:
        return self.estado_de(self.fraco)


# --- o [tvs] do .pcb_sim -----------------------------------------------------------------------------------------


def erros_config(c) -> str:
    """O que está mal na tabela [tvs] do .pcb_sim ('' se nada)."""
    if not isinstance(c, dict):
        return "tvs tem de ser uma tabela: [tvs] com i_pico_a = 16"
    if fora := sorted(set(c) - {"i_pico_a"}):
        return f"[tvs] não tem o campo {fora[0]} (só tem i_pico_a)"
    i = c.get("i_pico_a", 1)
    for v in i.values() if isinstance(i, dict) else [i]:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 < v < math.inf:
            return "[tvs] i_pico_a tem de ser um número maior do que 0 (A), ou um por TVS: i_pico_a = { D1 = 20 }"
    return ""


def corrente(c: dict | None, ref: str) -> tuple[float, bool]:
    """(a corrente de pico neste TVS em A, se é suposta)."""
    i = (c or {}).get("i_pico_a")
    if isinstance(i, dict):
        i = i.get(ref)
    return (I_30NS_A, True) if i is None else (float(i), False)


# --- as linhas da placa ------------------------------------------------------------------------------------------


def linhas(nl, bib: Biblioteca, amb) -> list[Linha]:
    """Cada TVS montado, uma vez por linha a que está ligado."""
    out: list[Linha] = []
    for c in sorted(nl.components.values(), key=lambda c: _natural(c.ref)):
        r = bib.identificar(c) if not nao_montado(c) else None
        if r is None or r.tipo != "protecao":
            continue
        com_massa, vistas = any(e_massa(p.net) for p in c.pins.values()), set()
        for num, p in sorted(c.pins.items(), key=lambda x: _natural(x[0])):
            if not ligado(p.net) or e_massa(p.net) or p.net in vistas:
                continue
            x = Linha(c.ref, p.net, _linha(p.net, nl, bib))
            vistas.update(x.nets)
            out.append(x)
            dados = _tvs(c, r, num)
            if not com_massa:
                x.problema = "sem_massa"
            elif _ao_contrario(r, x.nets):
                x.problema = "ao_contrario"
            elif dados is None:
                x.problema = "grampo" if r.limite("ifsm_a") else "sem_ficha"
            else:
                x.vbr, x.rd, x.rd_suposta = dados
                x.vbr_max, x.vrwm = r.limite("vbr_max_v"), r.limite("v_rwm_v")
                x.i_a, x.i_suposta = corrente(amb.tvs, c.ref)
                x.pinos = _pinos(x.nets, nl, bib, amb)
    # Com dois na mesma linha, quem a segura é o que limita mais abaixo.
    por_linha: dict[frozenset, list[Linha]] = {}
    for x in out:
        if not x.problema:
            por_linha.setdefault(frozenset(x.nets), []).append(x)
    for xs in por_linha.values():
        melhor = min(xs, key=lambda x: x.v_limite)
        melhor.acima = [x.tvs for x in xs if x is not melhor]
        for x in xs:
            x.protege = x is melhor
    return out


def _linha(net: str, nl, bib: Biblioteca) -> list[str]:
    nets, fila = [net], [net]
    while fila:
        for c, p in nl.members(fila.pop(0)):
            r = bib.identificar(c) if not nao_montado(c) else None
            t, lados = r.tipo if r is not None else None, ()
            if t == "protecao":
                # Um «K» ou um «NC» repetido são linhas diferentes (NUP2105L); um «I/O1» é a mesma dos dois lados.
                lados = [q for q in c.pins.values() if q.name == p.name] if len(p.name) > 1 and p.name.upper() != "NC" else ()
            elif t in ("fusivel", "bobine") or t == "resistencia" and (ohm := valor_de(c, "R")) is not None and ohm < R_FIO_OHM:
                lados = r.terminais() or ()
            for q in lados:
                if ligado(q.net) and not e_massa(q.net) and q.net not in nets:
                    nets.append(q.net)
                    fila.append(q.net)
    return nets


def _ao_contrario(r, nets: list[str]) -> bool:
    """Um TVS de um só sentido com o ânodo na linha e o cátodo à massa: com tensão positiva conduz como um díodo."""
    a, k = r.pino("anodo"), r.pino("catodo")
    return a is not None and k is not None and a.net in nets and e_massa(k.net) and not r.bidirecional()


def _pinos(nets: list[str], nl, bib: Biblioteca, amb) -> list[Pino]:
    """Os pinos da linha que uma sobretensão estraga: os dos CIs, os dos transístores e os das peças sem ficha."""
    out: dict[tuple[str, str], Pino] = {}
    for n in nets:
        for c, p in nl.members(n):
            if nao_montado(c):
                continue
            r = bib.identificar(c)
            if r is None or r.tipo in _CIS | _TRANSISTORES or r.alimentacao()[0] is not None:
                x = _pino(c, r, p, amb)
                out.setdefault((x.ref, x.onde), x)
    return sorted(out.values(), key=lambda x: (_natural(x.ref), x.onde))


def _pino(c, r, p, amb) -> Pino:
    """O que este pino aguenta em relação à massa, pela ficha da peça."""
    onde = f"no {p.name}" if p.name else f"no pino {p.number}"
    if r is None:
        return Pino(c.ref, onde, None, "ficha")
    if (v := r.v_max_pino(p.number)) is not None:
        return Pino(c.ref, onde, v, "v_max_pinos_v")
    ent = r.pino("entrada")
    if r.tipo == "regulador":  # o EN ligado à entrada tem um máximo próprio
        if ent is not None and p.net == ent.net and (p is ent or p.name and p.name == ent.name):
            return Pino(c.ref, "na entrada", r.limite("v_max_entrada_v"), "v_max_entrada_v")
        return Pino(c.ref, onde, None, "v_max_pinos_v")
    if r.tipo in _TRANSISTORES:
        if r.tipo == "nmos" and any((d := u.get("d")) is not None and d.net == p.net and (s := u.get("s")) is not None and e_massa(s.net) for u in r.unidades()):
            return Pino(c.ref, "no dreno", r.limite("v_ds_max_v"), "v_ds_max_v")
        return Pino(c.ref, onde, None, "")
    alim, baixo = r.alimentacao()
    if alim is not None and alim.net == p.net:
        piso = 0.0 if baixo is None or e_massa(baixo.net) else amb.dc.rails.get(baixo.net)
        if piso is None:  # um ampop entre +12 V e -12 V: o máximo é entre os dois, e não à massa
            return Pino(c.ref, "na alimentação", None, "")
        m = r.limite("v_max_alim_v")
        return Pino(c.ref, "na alimentação", None if m is None else m + piso, "v_max_alim_v")
    if r.tipo == "mcu" and p is not ent:
        g = amb.mcu.gpio_por_pino.get(p.number) if amb.mcu is not None and amb.mcu.ref == c.ref else None
        return Pino(c.ref, onde if g is None else f"no GPIO{g}", r.limite("v_max_pino_v"), "v_max_pino_v")
    return Pino(c.ref, onde, None, "v_max_pinos_v")


# --- a tensão em funcionamento normal -----------------------------------------------------------------------------


def tensoes(placa, amb, bib: Biblioteca, comandos: dict | None = None) -> dict[str, tuple[float, str]]:
    """A maior tensão DC de cada linha com TVS que não é uma alimentação: net -> (V, em que situação)."""
    from . import dc

    nets = {n for x in linhas(placa.nl, bib, amb) if not any(placa.rails.get(n) for n in x.nets) for n in x.nets}
    out: dict[str, tuple[float, str]] = {}
    for quando, sol in dc.estados(placa, amb, comandos, externas=True) if nets else ():
        for n in nets:
            v = sol.nets.get(n)
            if v is not None and v > 1.02 * out.get(n, (0.0, ""))[0] + 1e-6:  # outra situação só conta se for claramente pior
                out[n] = (v, quando)
    return out


def trabalho(x: Linha, amb) -> tuple[float | None, str]:
    """(a maior tensão da linha em funcionamento normal, de onde vem); None se não se sabe."""
    v = max((amb.dc.rails.get(n) or 0.0 for n in x.nets), default=0.0)
    if v > V_NADA:
        return v, "tensão da alimentação sem carga"
    v, quando = max((amb.medidas.get("tvs", {}).get(n, (0.0, "")) for n in x.nets), default=(0.0, ""))
    return (v, f"maior tensão da solução DC{quando or ' em repouso'}, entre todos os estados das saídas, dos botões e das entradas") if v > V_NADA else (None, "")
