"""Condensadores: a tensão que cada um leva contra a nominal, e a polaridade dos que a têm.

A tensão é a maior da solução DC nos estados de `dc.estados` (repouso, cada saída a 0 e a 1, cada botão fechado,
cada entrada externa no máximo, tudo ligado). Não conta picos: ao ligar uma ficha com cabo comprido, a tensão
de uma entrada pode chegar perto do dobro. A nominal lê-se do valor ("10uF 25V"), de um campo da peça
(Voltage, Tensão...) ou do número do fabricante, nas séries de que se conhece o código. Sem ela, não se supõe
nenhuma: o condensador fica por testar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .biblioteca import Biblioteca, _natural, textos_valor
from .board import Ambiente, Aviso
from .netlist import Component
from .nomes import e_massa

FOLGA = 0.8  # acima desta parte da nominal avisa-se (regra de projeto, não é um limite da datasheet)
V_INVERSA = 0.5  # um eletrolítico ou de tântalo com mais do que isto ao contrário (suposto)

_VOLTS = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(k?)V(?:DC|dc)?(?![\w])")
_CAMPO = re.compile(r"volt|tens[aã]o|v[ _-]?(?:rated|rating|nom|max)|rated[ _-]?v", re.I)
_POLAR = re.compile(r"polari[sz]ed|(?:^|[:_])CP\d?(?:_|$)|tantal", re.I)
_SEM_POLAR = re.compile(r"unpolari[sz]ed|non[ -]?polari[sz]ed|n[aã]o polari[sz]ad", re.I)

# O código da tensão dentro do número da peça. Fontes: catálogo MLCC da Samsung (a letra a seguir à tolerância),
# da Yageo (o algarismo a seguir ao dielétrico) e tabela da EIA que a Murata usa (dois caracteres a seguir ao dielétrico).
_SERIES = [
    (re.compile(r"^CL\d\d[A-Z](?:\d{3}|\dR\d)[A-Z]([A-Z])", re.I),
     {"S": 2.5, "R": 4, "Q": 6.3, "P": 10, "O": 16, "A": 25, "L": 35, "B": 50, "T": 75, "C": 100, "E": 250, "H": 630, "I": 1000}),
    (re.compile(r"^CC\d{4}[A-Z]R(?:X5R|X7R|X7S|X6S|Y5V|NPO)(\d)", re.I), {"5": 6.3, "6": 10, "7": 16, "8": 25, "9": 50}),
    (re.compile(r"^GRM\w{2,3}[1-9A-F](?:R\d|C\d|[5CX]\w|\w\w)(\d[A-Z]|YA)(?:\d{3}|\dR\d)[A-Z]", re.I),
     {"0E": 2.5, "0G": 4, "0J": 6.3, "1A": 10, "1C": 16, "1E": 25, "YA": 35, "1H": 50, "1J": 63, "1K": 80, "2A": 100, "2E": 250, "2W": 450,
      "2J": 630, "3A": 1000}),
    # TDK, série C (não a CGA, automóvel): C, tamanho, característica térmica, dois caracteres da tensão, capacidade e tolerância.
    # Códigos dos catálogos (mesma pasta: _general_en até 75 V, _midvoltage_en de 100 a 630 V, _highvoltage_en de 1 a 3 kV):
    # https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/catalog/mlcc_commercial_general_en.pdf
    # https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/catalog/mlcc_commercial_midvoltage_en.pdf
    # https://product.tdk.com/system/files/dam/doc/product/capacitor/ceramic/mlcc/catalog/mlcc_commercial_highvoltage_en.pdf
    (re.compile(r"^C(?:0402|0510|0603|1005|1608|2012|3216|3225|4520|4532|5750|7563)(?:C0G|NP0|CH|JB|SL|X5R|X5S|X6S|X7R|X7S|X7T|X8R|X8L|Y5V)"
                r"([0-3][A-Z])(?:\d{3}|\dR\d)[A-Z]", re.I),
     {"0E": 2.5, "0G": 4, "0J": 6.3, "1A": 10, "1C": 16, "1E": 25, "1V": 35, "1H": 50, "1N": 75, "2A": 100, "2E": 250, "2V": 350,
      "2W": 450, "2J": 630, "3A": 1000, "3B": 1250, "3D": 2000, "3F": 3000}),
]


@dataclass
class TensaoNoCondensador:
    ref: str
    v: float | None  # a maior diferença entre os terminais (V); None: um deles fica solto
    nominal: float | None
    de_onde: str = ""  # onde se leu a nominal
    quando: str = ""
    v_inversa: float = 0.0  # num polarizado, quanto o + chega a ficar abaixo do -
    quando_inversa: str = ""
    sem_v: str = ""  # porque é que não há tensão
    do_ci: str = ""  # a tensão não é da solução DC: é o máximo que este CI põe entre os dois pinos (ficha)

    @property
    def estado(self) -> str:
        """"erro", "aviso", "ok" ou "" (não se sabe)."""
        if self.v_inversa > V_INVERSA:
            return "erro"
        if self.v is None or self.nominal is None:
            return ""
        return "erro" if self.v > self.nominal * (1 + 1e-6) else "aviso" if self.v > FOLGA * self.nominal * (1 + 1e-6) else "ok"

    @property
    def mensagem(self) -> str:
        if self.v_inversa > V_INVERSA:
            return f"{self.ref}: condensador polarizado ao contrário, com {_v(self.v_inversa)} inversos{self.quando_inversa}. Na placa real pode rebentar."
        base = f"{self.ref}: fica com {_v(self.v)}{self.quando}"
        if self.estado == "erro":
            return f"{base}, acima da tensão nominal dele ({_v(self.nominal)}, {self.de_onde}). Na placa real pode entrar em curto."
        return f"{base}, a mais de {100 * FOLGA:.0f} % da tensão nominal ({_v(self.nominal)}, {self.de_onde}): sobra pouca folga para picos."


def _v(x: float) -> str:
    return f"{round(x, 2):g} V".replace(".", ",")


def _ler(texto: str) -> float | None:
    m = _VOLTS.search(texto or "")
    return float(m[1].replace(",", ".")) * (1000 if m[2] else 1) if m else None


def nominal(c: Component) -> tuple[float | None, str]:
    """A tensão nominal de um condensador (V) e onde está escrita."""
    if v := _ler(c.value):
        return v, "no valor"
    for nome, texto in c.fields.items():
        if _CAMPO.search(nome) and (v := _ler(texto) or (float(texto.strip().replace(",", ".")) if re.fullmatch(r"\s*\d+(?:[.,]\d+)?\s*", texto or "") else None)):
            return v, f"no campo {nome}"
    for texto in textos_valor(c):
        for padrao, codigos in _SERIES:
            if (m := padrao.search((texto or "").strip())) and (v := codigos.get(m[1].upper())):
                return float(v), f"no número {texto.strip()}"
    for nome, texto in c.fields.items():
        if nome.lower() in ("description", "descrição", "descricao", "part description", "mpn description") and (v := _ler(texto)):
            return v, f"no campo {nome}"
    return None, ""


def polarizado(c: Component) -> bool:
    texto = f"{c.lib_id} {c.fields.get('Description', '')}"
    return not _SEM_POLAR.search(texto) and bool(_POLAR.search(texto) or _POLAR.search(c.footprint.rsplit(":", 1)[-1]))


def tensoes(placa, amb: Ambiente, bib: Biblioteca, comandos: dict | None = None) -> list[TensaoNoCondensador]:
    """A pior tensão em cada condensador montado."""
    from . import dc
    from .biblioteca import nao_montado

    conds: dict[str, tuple[TensaoNoCondensador, str, str, bool]] = {}
    isolada = (dc._tracao(placa, amb) or ("", "", 0.0))[1]
    for c in sorted(placa.nl.components.values(), key=lambda c: _natural(c.ref)):
        r = bib.identificar(c)
        if r is None or r.tipo != "condensador" or nao_montado(c):
            continue
        t = TensaoNoCondensador(c.ref, None, *nominal(c))
        ab = r.terminais()
        conds[c.ref] = (t, ab[0].net if ab else "", ab[1].net if ab else "", polarizado(c))
        if ab is None or not ab[0].net or not ab[1].net:
            t.sem_v = "tem um terminal sem ligação"
        elif ab[0].net != ab[1].net and e_massa(ab[0].net) and e_massa(ab[1].net):
            t.sem_v = "está entre duas massas: a tensão entre elas vem de fora da placa"
        elif isolada and {ab[0].net, ab[1].net} & {isolada} and any(e_massa(p.net) for p in ab):
            t.sem_v = f"está entre a massa e o {isolada.lstrip('/')}, que é isolado dela: a tensão entre os dois vem de fora da placa"
    porver = {ref: x for ref, x in conds.items() if not x[0].sem_v}
    if porver:
        for quando, sol in dc.estados(placa, amb, comandos, externas=True):
            for t, a, b, polar in porver.values():
                va, vb = (0.0 if e_massa(n) else sol.nets.get(n) for n in (a, b))
                if va is None or vb is None:
                    continue
                d = va - vb
                if t.v is None or abs(d) > 1.02 * t.v + 1e-6:  # outra situação só conta se for claramente pior
                    t.v, t.quando = abs(d), quando
                if polar and -d > 1.02 * t.v_inversa + 1e-6:
                    t.v_inversa, t.quando_inversa = -d, quando
    dos_cis = _entre_pinos(placa, bib) if any(x[0].v is None for x in porver.values()) else {}
    for t, a, b, _ in porver.values():
        if t.v is None and (x := dos_cis.get(frozenset((a, b)))):
            t.v, t.do_ci = x
        elif t.v is None:
            t.sem_v = "a solução DC não dá tensão a um dos terminais (net solta, ou a saída de um CI que não se simula)"
    return [x[0] for x in conds.values()]


def _entre_pinos(placa, bib: Biblioteca) -> dict[frozenset, tuple[float, str]]:
    """Par de nets -> (a maior tensão que um CI põe entre elas, de que pinos é): a bomba do BST, o SS, uma saída isolada."""
    from .biblioteca import nao_montado

    out: dict[frozenset, tuple[float, str]] = {}
    for c in placa.nl.components.values():
        r = bib.identificar(c) if not nao_montado(c) else None
        for a, b, v in r.entre_pinos() if r is not None else []:
            par = frozenset((a.net, b.net))
            if a.net and b.net and len(par) == 2 and v > out.get(par, (0.0, ""))[0]:
                out[par] = (v, f"{c.ref}, entre o {a.name or a.number} e o {b.name or b.number}")
    return out


def avisos(placa, amb: Ambiente, bib: Biblioteca, comandos: dict | None = None) -> list[Aviso]:
    amb.medidas["condensadores"] = lista = tensoes(placa, amb, bib, comandos)
    return [Aviso(t.estado, t.mensagem, [t.ref], "condensador") for t in lista if t.estado in ("erro", "aviso")]
