"""Comparar dois resultados do `testar-placa` (`testar_placa.Resultado.para_dict`): o que se resolveu, o que piorou.

Duas provas são a mesma quando têm a mesma área e o mesmo título: o motivo traz números e muda. Exceções:

- os avisos do mesmo tipo partilham o título ("Curto-circuito"): conta também de que peças são e a mensagem sem os
  valores. Os que são de uma net (ligação em falta, queda, cobre fino) reconhecem-se pela net;
- um título que acaba na net ("U2 na entrada (+24V)") é o mesmo com outra net, se não houver dúvida de qual é;
- uma prova não testada junta muitas peças: compara-se peça a peça, e com as outras provas dessa peça na mesma área.

Um problema só conta como resolvido com uma prova de que a verificação se voltou a fazer (`_sem_problema`). Os outros
que já não aparecem ficam em `desapareceu`: pode ser uma correção, ou uma coisa que deixou de se ver. O mesmo ao
contrário: um problema novo só é `pior` se antes se verificou que não o havia.

Não chama a IA, nem lê a placa: só os dois resultados.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from . import testar_placa as tp
from .biblioteca import _natural

TIPOS = {
    "pior": "Pior", "resolvido": "Resolvido", "melhor": "Melhor", "novo": "Novo", "desapareceu": "Desapareceu",
    "valor": "Mesmo estado, outro valor", "por_correr": "Cenários por correr", "continua": "Continua por resolver",
}
DIFERENCAS = tuple(t for t in TIPOS if t != "continua")
MUDA_PCT = 2.0  # uma prova que passou só aparece por mudar de valor a partir disto, em % do limite
MUDA_C = 5.0  # e a partir disto nas temperaturas: mexer numa peça muda um pouco as de todas
_ANTES = {"falhou": "falhava", "ver": "estava a ver", "nao_testado": "não se testava", "passou": "passava"}
_AGORA = {"falhou": "falha", "ver": "está a ver", "nao_testado": "não se testa", "passou": "passa"}
_PROBLEMA = ("falhou", "ver")
_GENERICOS = {tuple(x) for x in tp._DO_AVISO.values()}  # (área, título) que vários avisos partilham
_DAS_LIGACOES = {tp._DO_AVISO[t][1] for t in (*tp._LIGACOES, "ponte", "zona")} | {"Ligações da PCB"}
_DO_ARRANQUE = {"Pino de arranque", "Pinos de arranque"}
_RESUMOS = {"Ligações da PCB", "Pinos de arranque"}  # passam quando não há nenhum aviso da família
# As mensagens que são de uma net -> o título que as identifica (o da queda é o da prova que passa)
_DE_UMA_NET = (
    (re.compile(r"Queda nas pistas: .* dá na (.+?) \(\d"), "Queda na {}"),
    (re.compile(r"Cobre fino: a net (.+?) leva "), "Cobre fino na {}"),
    (re.compile(r"Falta cobre na net (.+?): "), "Ligação em falta na {}"),
    (re.compile(r"\((.+)\) não est(?:ão ligados|á ligado) por cobre"), "Ligação em falta na {}"),
)
_NET_NO_FIM = re.compile(r" \(.*\)$")
_VALOR = re.compile(r"(?<![\w+./-])[-+]?\d+(?:[.,]\d+)?(?= ?(?:%|°C|[munpµkM]?(?:V|A|W|Ω|F|Hz)\b|mm\b|s\b))")


class ErroComparar(Exception):
    """O ficheiro não serve para comparar."""


@lru_cache(maxsize=1)
def marca_codigo() -> str:
    """Impressão do código e das fichas do pcbsim: o número da versão não muda a cada alteração. "" se não se lê."""
    h, pasta = hashlib.sha256(), Path(__file__).parent
    fs = sorted((f.relative_to(pasta).as_posix(), f) for ext in ("py", "toml", "lib") for f in pasta.rglob(f"*.{ext}"))
    for nome, f in fs:
        h.update(nome.encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:16] if fs else ""


def marca_config(cfg) -> str:
    """Impressão do que o .pcb_sim diz e pode mudar os resultados (`ConfigSim`): tudo menos o nome e as notas."""
    from . import perifericos, projeto_sim

    d = projeto_sim.para_dict(cfg)
    if d.get("externo"):  # como fica no ficheiro: o que é igual ao da ficha não se escreve
        d["externo"] = perifericos.reduzir(d["externo"], perifericos.catalogo(cfg.pasta if cfg.caminho else None))
    return hashlib.sha256(json.dumps({k: v for k, v in d.items() if k not in ("nome", "notas")}, sort_keys=True, default=str).encode()).hexdigest()[:16]


def ler(ficheiro: Path | str) -> dict:
    """O resultado guardado pelo `testar-placa --json`."""
    f = Path(ficheiro)
    try:
        d = json.loads(f.read_text(encoding="utf-8"))
    except OSError as e:
        raise ErroComparar(f"não consigo ler {f}: {e.strerror or e}") from e
    except (ValueError, RecursionError) as e:
        raise ErroComparar(f"{f} não é um ficheiro JSON, ou está estragado: {e}") from e
    if not isinstance(d, dict) or not isinstance(d.get("provas"), list) or d.get("formato", tp.FORMATO) != tp.FORMATO:
        raise ErroComparar(f"{f} não é um resultado do testar-placa: escreve-o com `pcbsim testar-placa placa.pcb_sim --json {f.name}`")
    if d.get("versao", 1) != 1:
        raise ErroComparar(f"{f} está num formato que este NeoSim não conhece (versão {d['versao']})")
    textos = lambda x: isinstance(x, list) and all(isinstance(r, str) for r in x)  # noqa: E731
    numero = lambda x: x is None or isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)  # noqa: E731
    for i, p in enumerate(d["provas"], 1):
        if not (isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ("area", "titulo", "motivo")) and p.get("estado") in tp.ESTADOS
                and textos(p.get("refs", [])) and all(numero(p.get(k)) for k in ("valor", "limite", "margem_pct"))):
            raise ErroComparar(f"{f} está estragado: a prova {i} não tem área, título, estado e motivo que se leiam")
    if not all(textos(d.get(k, [])) for k in ("pecas", "nets")):
        raise ErroComparar(f"{f} está estragado: não se leem as peças e as nets da placa")
    return d


@dataclass
class _Item:
    """Uma prova de um dos lados; uma não testada com várias peças dá um item por peça."""

    p: dict
    id: str  # o título que a identifica
    net: str = ""
    generico: bool = False

    @property
    def estado(self) -> str:
        return self.p["estado"]

    @property
    def refs(self) -> list[str]:
        return self.p.get("refs") or []

    @property
    def testado(self) -> bool:
        return self.estado != "nao_testado"

    @property
    def familia(self) -> tuple[str, str]:
        """As provas da mesma verificação, que se substituem umas às outras."""
        area, t = self.p["area"], self.p["titulo"]
        f = ""
        if area == "cobre":
            f = "ligacoes" if t in _DAS_LIGACOES else "pistas" if t.startswith(("Queda", "Pistas")) else t
        elif area == "emc":
            f = "retorno" if t.startswith("Retorno") else "descargas"
        elif area == "firmware":
            f = "cenarios" if t.startswith(("Cenário", "Funcionamento")) else "arranque" if t in _DO_ARRANQUE else t
        return area, f

    def chave(self) -> tuple:
        if self.generico:
            return self.p["area"], self.id, tuple(sorted(self.refs)), _VALOR.sub("#", self.p["motivo"])
        return self.p["area"], self.id, () if self.testado else tuple(self.refs)


def _itens(d: dict) -> list[_Item]:
    out = []
    for p in d["provas"]:
        if p["estado"] == "nao_testado":
            out += [_Item({**p, "refs": rs}, p["titulo"]) for rs in ([[r] for r in p.get("refs") or []] or [[]])]
            continue
        it = _Item(p, p["titulo"], generico=(p["area"], p["titulo"]) in _GENERICOS)
        if it.generico and p["area"] == "cobre":
            for quem, titulo in _DE_UMA_NET:
                if m := quem.search(p["motivo"]):
                    it.id, it.net, it.generico = titulo.format(m[1]), m[1], False
                    break
        out.append(it)
    return out


def _curto(net: str) -> str:
    return net.rsplit("/", 1)[-1]


def _sem_problema(x: _Item, d: dict, itens: list[_Item]) -> dict | None:
    """A prova de que, no resultado `d`, a mesma verificação se fez e não deu este problema ({}: fez-se, e só dá
    provas quando há problemas). None quando não se sabe."""
    if not d.get("pecas") or x.net and _curto(x.net) not in {_curto(n) for n in d.get("nets", [])}:
        return None
    area, f = x.familia
    if area == "isolamento":
        furos = x.id == "Furos de fixação"  # tirar o furo também resolve
        if not (furos or x.id in ("Cobre sem net junto ao TS", "Entre polos do TS") or x.id.endswith(" liga os dois lados")):
            return None
        mediu = any(y.id == "Marcação na serigrafia" and y.testado for y in itens)  # sai sempre que se mediu
        return {} if mediu and (furos or set(x.refs) <= set(d["pecas"])) else None
    if not set(x.refs) <= set(d["pecas"]):
        return None  # a peça não está nesta versão
    familia = [y for y in itens if y.familia == (area, f)]
    if f in ("ligacoes", "arranque"):
        feitas = [y for y in familia if y.testado]
        return next((y.p for y in feitas if y.id in _RESUMOS), {}) if feitas else None
    if x.id.startswith("Cobre fino na "):
        return next((y.p for y in familia if y.id == "Pistas e vias" and y.estado == "passou"), None)
    if f == "retorno" and x.id.startswith("Retorno da "):
        net = x.id.removeprefix("Retorno da ")
        return next((y.p for y in familia if y.estado == "passou" and net in y.p["motivo"].split(": ")[0].split(", ")), None)
    if f == "descargas" and x.id.endswith(" sem proteção") and x.refs:
        do_conector = [y for y in familia if y.refs[:1] == x.refs[:1]]
        solto = any("Ilha-" in y.id + y.p["motivo"] for y in do_conector)  # sem a pista, a descarga não chega ao CI, e o resto também não
        return do_conector[0].p if do_conector and not solto and all(y.estado == "passou" for y in do_conector) else None
    return None


def _mudou(a: dict, b: dict) -> bool | None:
    """Se a prova, no mesmo estado, mudou de valor: True, None (mudou pouco) ou False."""
    igual = all((a.get(k) or None) == (b.get(k) or None) for k in ("valor", "limite", "motivo")) and set(a.get("refs") or []) == set(b.get("refs") or [])
    if igual:
        return False
    va, vb, la, lb = a.get("valor"), b.get("valor"), a.get("limite"), b.get("limite")
    if a["estado"] in _PROBLEMA and a["motivo"] != b["motivo"] or None in (va, vb):
        return True
    if (la is None) != (lb is None) or la is not None and abs(la - lb) > 1e-3 * abs(la):
        return True
    if b.get("unidade") == "°C":
        return abs(va - vb) >= MUDA_C or None
    escala = abs(lb) if lb else max(abs(va), abs(vb))
    return abs(va - vb) >= MUDA_PCT / 100 * escala - 1e-12 and va != vb or None


def _tipo(a: str, b: str) -> str:
    if b == "passou":
        return "resolvido" if a in _PROBLEMA else "melhor"
    if a == "falhou" and b == "ver":
        return "melhor"
    return "pior"  # passava; ou estava a ver e falha; ou não se sabia e há problema; ou deixou de se testar


@dataclass
class Diferenca:
    tipo: str
    antes: dict | None  # as provas, como no JSON; None: não há (num `resolvido`, a verificação fez-se e já não deu nada)
    agora: dict | None

    @property
    def prova(self) -> dict:
        return self.antes if self.antes is not None and (self.agora is None or self.tipo in ("resolvido", "por_correr")) else self.agora

    @property
    def titulo(self) -> str:
        """O da prova, com as peças se nem ele nem a mensagem dizem quais são."""
        p, refs = self.prova, self.prova.get("refs") or []
        return p["titulo"] + (f" {tp._lista(refs)}" if refs and not any(refs[0] in x for x in (p["titulo"], p["motivo"][:40])) else "")

    @property
    def frase(self) -> str:
        """O que mudou no estado: "falhava, agora passa"."""
        a, b, estado = self.antes, self.agora, self.prova["estado"]
        if self.tipo in ("continua", "novo"):
            return _AGORA[estado]
        if self.tipo == "desapareceu":
            return f"{_ANTES[estado]} e já não aparece"
        if self.tipo == "por_correr":
            return f"{_ANTES[a['estado']]}, ainda não correu agora"
        if self.tipo == "valor":
            ma, mb = a.get("margem_pct"), b.get("margem_pct")
            return _AGORA[estado] + (f", com a margem de {tp._n(ma, 0)} % para {tp._n(mb, 0)} %" if None not in (ma, mb) and round(ma) != round(mb) else "")
        return f"{'passava' if a is None else _ANTES[a['estado']]}, agora {'passa' if b is None else _AGORA[b['estado']]}"

    @property
    def textos(self) -> tuple[str, str]:
        """O que a prova dizia antes e o que diz agora. "" do lado em que não há (num `novo` ou `desapareceu`)."""
        outra = lambda q: f"{q['titulo']}: " if q["titulo"] != self.prova["titulo"] else ""  # noqa: E731
        dos_dois = self.tipo not in ("novo", "desapareceu")
        return (outra(self.antes) + self.antes["motivo"] if self.antes is not None else "verificou-se e não havia este problema." if dos_dois else "",
                outra(self.agora) + self.agora["motivo"] if self.agora is not None else "verificou-se outra vez e já não há este problema." if dos_dois else "")


@dataclass
class Comparacao:
    diferencas: list[Diferenca]
    notas: list[str] = field(default_factory=list)
    pequenas: int = 0  # provas que passaram nas duas e mudaram pouco de valor
    dica: str = ""  # o que fazer no terminal quando os resultados são de versões diferentes do pcbsim
    de: str = ""  # com que resultado se comparou

    def de_tipo(self, tipo: str) -> list[Diferenca]:
        return [d for d in self.diferencas if d.tipo == tipo]

    @property
    def iguais(self) -> bool:
        return all(d.tipo == "continua" for d in self.diferencas) and not self.pequenas

    def para_dict(self) -> dict:
        return {"de": self.de, "contagem": {t: len(self.de_tipo(t)) for t in TIPOS}, "tipos": TIPOS, "pequenas": self.pequenas, "notas": self.notas,
                "diferencas": [{"tipo": d.tipo, "titulo": d.titulo, "frase": d.frase, "textos": d.textos, "antes": d.antes, "agora": d.agora} for d in self.diferencas]}

    def texto(self) -> str:
        out = [f"Comparação com {self.de}:" if self.de else "Comparação:"]
        contagem = [f"{TIPOS[t].lower()}: {n}" for t in DIFERENCAS if (n := len(self.de_tipo(t)))]
        out[0] += " " + ("; ".join(contagem) if contagem else "sem diferenças" if self.iguais else "nenhum estado mudou") + "."
        if self.pequenas:
            n = self.pequenas
            out.append(f"{n} {'prova que passou mudou' if n == 1 else 'provas que passaram mudaram'} pouco de valor (menos de {MUDA_PCT:g} % do limite ou de {MUDA_C:g} °C).")
        out += [f"Atenção: {n}" for n in self.notas] + ([self.dica] if self.dica else [])
        for t, nome in TIPOS.items():
            ds = self.de_tipo(t)
            if not ds:
                continue
            out.append(f"\n{nome.upper()} ({len(ds)})")
            passaram = [d for d in ds if t in ("novo", "desapareceu") and d.prova["estado"] == "passou"]
            for d in ds:
                if d not in passaram:
                    out += _linhas(d)
            if passaram:  # só interessa que estão lá
                out.append(f"  {'Passam' if t == 'novo' else 'Passavam'} ({len(passaram)}): " + "; ".join(f"[{_area(d.prova)}] {d.prova['titulo']}" for d in passaram))
        return "\n".join(out)


def _area(p: dict) -> str:
    return tp.AREAS.get(p["area"], p["area"])


def _linhas(d: Diferenca) -> list[str]:
    cab = f"  [{_area(d.prova)}] {d.titulo}: {d.frase}"
    if d.tipo in ("continua", "novo", "desapareceu"):
        return [f"{cab}. {d.prova['motivo']}"]
    return [cab, *(f"      {quando}: {texto}" for quando, texto in zip(("Antes", "Agora"), d.textos))]


def _emparelhar(antes: list[_Item], agora: list[_Item]) -> tuple[list[tuple[_Item, _Item]], list[_Item], list[_Item]]:
    """(os pares, as que só há antes, as que só há agora)."""
    pares: list[tuple[_Item, _Item]] = []
    a_, b_ = list(antes), list(agora)

    def tira(serve) -> None:
        for a in list(a_):
            if (b := next((b for b in b_ if serve(a, b)), None)) is not None:
                pares.append((a, b))
                a_.remove(a)
                b_.remove(b)

    mesma = lambda a, b: (a.p["area"], a.id) == (b.p["area"], b.id)  # noqa: E731
    tira(lambda a, b: a.chave() == b.chave() and a.p["motivo"] == b.p["motivo"])
    tira(lambda a, b: a.chave() == b.chave())
    # A mesma prova que passou a testar-se, ou deixou de se testar.
    tira(lambda a, b: mesma(a, b) and a.testado != b.testado and (set(a.refs) & set(b.refs) or not a.refs or not b.refs))
    # Um aviso que ficou com menos peças, ou com mais: não está resolvido.
    tira(lambda a, b: mesma(a, b) and a.generico and b.generico and a.refs and b.refs and (set(a.refs) <= set(b.refs) or set(b.refs) <= set(a.refs)))
    # O mesmo sítio da peça ligado a outra net: a entrada de um regulador que passou de +24V para +12V.
    sitio = lambda x: (x.p["area"], _NET_NO_FIM.sub("", x.id)) if x.testado and not x.generico else None  # noqa: E731
    na, nb = Counter(map(sitio, a_)), Counter(map(sitio, b_))
    tira(lambda a, b: sitio(a) is not None and sitio(a) == sitio(b) and na[sitio(a)] == nb[sitio(b)] == 1)
    # Deixou de se testar, com outro título ("D1, LED" -> "Corrente máxima", D1). Uma não testada pode levar várias.
    levam = []
    for a in [a for a in a_ if a.testado]:
        b = next((b for b in b_ if not b.testado and b.familia == a.familia and (not a.refs or not b.refs or b.refs == a.refs[:1])), None)
        if b is not None:
            pares.append((a, b))
            a_.remove(a)
            levam.append(id(b))
    b_ = [b for b in b_ if id(b) not in levam]
    # E o contrário: passou a testar-se. Com várias provas da peça, fica a pior.
    for a in [a for a in a_ if not a.testado and a.refs]:
        cs = [b for b in b_ if b.testado and b.familia == a.familia and b.refs[:1] == a.refs]
        if cs:
            b = min(cs, key=lambda b: tp.ESTADOS.index(b.estado))
            pares.append((a, b))
            a_.remove(a)
            b_.remove(b)
    # Os cenários que estavam por correr ("Cenários"), ou que não havia ("Funcionamento"), e agora correram.
    for a in [a for a in a_ if not a.testado and a.familia == ("firmware", "cenarios")]:
        if cs := [b for b in b_ if b.testado and b.familia == a.familia]:
            pares += [(a, b) for b in cs]
            a_.remove(a)
            b_ = [b for b in b_ if b not in cs]
    return pares, a_, b_


def _juntar(ds: list[Diferenca]) -> list[Diferenca]:
    """As peças com a mesma diferença numa prova não testada voltam a ficar numa só."""
    out: dict[tuple, Diferenca] = {}
    for d in ds:
        lados = [x for x in (d.antes, d.agora) if x is not None]
        if any(x["estado"] != "nao_testado" for x in lados):
            out[("", id(d))] = d
            continue
        chave = (d.tipo, *((x["area"], x["titulo"], x["motivo"]) for x in lados))
        if chave not in out:
            out[chave] = d
        else:
            for x, y in ((out[chave].antes, d.antes), (out[chave].agora, d.agora)):
                if x is not None:
                    x["refs"] = sorted({*x["refs"], *y["refs"]}, key=_natural)
    return list(out.values())


def comparar(antes: dict, agora: dict, de: str = "") -> Comparacao:
    """As diferenças entre dois resultados em dicionário (`Resultado.para_dict`, ou `ler`)."""
    ia, ib = _itens(antes), _itens(agora)
    pares, so_antes, so_agora = _emparelhar(ia, ib)
    # Com outra versão do pcbsim, um problema que aparece ou desaparece pode ser da verificação: não se conclui nada.
    mesmo = bool(antes.get("codigo")) and antes.get("codigo") == agora.get("codigo")
    ds, pequenas = [], 0
    for a, b in pares:
        if a.estado != b.estado:
            # Um cenário que há para correr não deixou de se testar: falta corrê-lo.
            por_correr = a.testado and b.id == "Cenários" and not b.testado
            ds.append(Diferenca("por_correr" if por_correr else _tipo(a.estado, b.estado), a.p, b.p))
        elif a.testado:
            m = _mudou(a.p, b.p)
            if m:
                ds.append(Diferenca("valor", a.p, b.p))
            elif a.estado in _PROBLEMA:
                ds.append(Diferenca("continua", a.p, b.p))
            elif m is None:
                pequenas += 1
    ditos = set()  # as famílias em que os problemas já dizem o que o resumo ("Ligações da PCB") dizia
    provas = []  # as que mostram que um problema se resolveu, ou que não o havia: não são novas nem desapareceram
    for x in [x for x in so_antes if x.estado in _PROBLEMA]:
        s = _sem_problema(x, agora, ib) if mesmo else None
        ds.append(Diferenca("desapareceu" if s is None else "resolvido", x.p, s or None))
        ditos |= {x.familia} if s is not None else set()
        provas.append(s)
    for x in [x for x in so_agora if x.estado in _PROBLEMA]:
        s = _sem_problema(x, antes, ia) if mesmo else None
        ds.append(Diferenca("novo" if s is None else "pior", s or None, x.p))
        ditos |= {x.familia} if s is not None else set()
        provas.append(s)
    # Um LED do circuito entra e sai das não testadas com o cenário que o vê, e esse já está nas diferenças.
    certos = lambda xs: {x.id for x in xs if x.id.startswith("Cenário «") and x.estado == "passou"}  # noqa: E731
    dos_cenarios = set(antes.get("pecas") or []) & set(agora.get("pecas") or []) if certos(ia) != certos(ib) else set()
    for tipo, xs in (("desapareceu", so_antes), ("novo", so_agora)):
        for x in xs:
            if x.id == tp.LEDS_DO_CIRCUITO and set(x.refs) <= dos_cenarios:
                continue
            if x.estado not in _PROBLEMA and not (x.id in _RESUMOS and x.familia in ditos) and not any(x.p is s for s in provas):
                ds.append(Diferenca(tipo, x.p, None) if tipo == "desapareceu" else Diferenca(tipo, None, x.p))
    ds = _juntar(ds)
    ordem, tipos = list(tp.AREAS), list(TIPOS)
    area = lambda d: ordem.index(d.prova["area"]) if d.prova["area"] in ordem else len(ordem)  # noqa: E731
    ds.sort(key=lambda d: (tipos.index(d.tipo), tp.ESTADOS.index((d.agora or d.antes)["estado"]), area(d)))
    dica = "" if mesmo else "Para ter a certeza, volta a testar a placa antiga com esta versão (--json) e compara com esse ficheiro."
    return Comparacao(ds, _notas(antes, agora, mesmo), pequenas, dica, de)


def _notas(antes: dict, agora: dict, mesmo: bool) -> list[str]:
    notas = []
    if not mesmo:
        quem = "O resultado de antes não diz com que versão do NeoSim se fez" if not antes.get("codigo") else "Os dois resultados são de versões diferentes do NeoSim"
        notas.append(f"{quem}: as diferenças podem vir do programa e não da placa.")
    if antes.get("config") and agora.get("config") and antes["config"] != agora["config"]:
        notas.append("O .pcb_sim também mudou: parte das diferenças pode vir daí e não da placa.")
    pa, pb = set(antes.get("pecas") or []), set(agora.get("pecas") or [])
    if pa and pb and pa != pb:
        partes = [f"{oque} {tp._lista(sorted(x, key=_natural), 12)}" for oque, x in (("só antes:", pa - pb), ("só agora:", pb - pa)) if x]
        notas.append(f"As peças não são as mesmas ({'; '.join(partes)}). Uma peça que mudou de referência conta como duas diferentes.")
    return notas
