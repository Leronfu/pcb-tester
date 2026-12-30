"""Testar a placa: tudo o que se verificou nela, o que falhou e o que ficou por testar.

Os avisos do `cli._montar` só dizem o que está mal. Uma peça sem o máximo na ficha, ou que não se simula, não
dava aviso nenhum e parecia bem. Aqui cada verificação dá uma `Prova`, com um de quatro estados:

- `falhou`: a placa não aguenta ou não funciona (os avisos com gravidade "erro");
- `ver`: funciona, mas há alguma coisa a confirmar (os avisos com gravidade "aviso");
- `nao_testado`: não se verificou, com o motivo e o que falta para se verificar;
- `passou`: verificou-se, com o valor e o limite quando os há.

Nenhum erro nem aviso se perde: os que não são de nenhuma prova com medidas entram como provas próprias.
As contas são as do `cli._montar` (`Ambiente.medidas`); aqui não se resolve nada de novo e não se corre o
firmware. Os cenários (`testar.py`) contam como não testados até se correrem.

Não chama a IA nem o QEMU.
"""

from __future__ import annotations

import copy
import re
import threading
import time
from dataclasses import asdict, dataclass, field
from functools import lru_cache
from pathlib import Path

from .biblioteca import _natural, nao_montado
from .board import Ambiente, nome_familia, nome_gpio
from .nomes import e_massa

FORMATO = "testar-placa"  # do JSON, com a versão 1: quem o lê é o `comparar_placa.py`
ESTADOS = ("falhou", "ver", "nao_testado", "passou")  # do que interessa mais para o que interessa menos
NOMES = {"falhou": "Falhou", "ver": "A ver", "nao_testado": "Não testado", "passou": "Passou"}
AREAS = {
    "cobre": "Cobre", "alimentacao": "Alimentação", "tensao": "Tensões", "corrente": "Correntes", "calor": "Calor",
    "circuito": "Circuito", "isolamento": "Isolamento TS/LV", "emc": "Interferências", "firmware": "Firmware", "modelo": "Peças e ficheiros",
}
# Tipo do aviso -> (área, título da prova quando não é de nenhuma medida)
_DO_AVISO = {
    "aberto": ("cobre", "Ligação em falta"), "curto": ("cobre", "Curto-circuito"), "solto": ("cobre", "Pinos sem ligação"),
    "falta": ("cobre", "Peça ou pino em falta"), "ponte": ("cobre", "Ponte de cobre"), "zona": ("cobre", "Zonas de cobre"),
    "avaria": ("cobre", "Não vai funcionar"), "diferente": ("cobre", "PCB diferente do esquemático"), "cobre": ("cobre", "Pistas"),
    "alimentacao": ("alimentacao", "Alimentação"), "energia": ("corrente", "Consumo"), "sobretensao": ("tensao", "Sobretensão"),
    "condensador": ("tensao", "Tensão dos condensadores"), "tolerancias": ("tensao", "Tolerâncias"), "termica": ("calor", "Temperatura"), "eletrico": ("circuito", "Circuito"),
    "strapping": ("firmware", "Pino de arranque"), "firmware": ("firmware", "Firmware"), "qemu": ("firmware", "QEMU"),
    "biblioteca": ("modelo", "Ficha da peça"), "config": ("modelo", "Ficheiro do projeto"),
}
_LIGACOES = ("aberto", "curto", "solto", "falta", "diferente", "avaria")
_NAO_SAO_CIRCUITO = {"conector", "mecanico", "jumper", "botao", "interruptor", "mcu"}
_SO_NO_TEMPO = {"temporizador", "ampop", "comparador", "logica", "flipflop"}  # na solução DC as saídas ficam soltas
LEDS_DO_CIRCUITO = "LEDs e relés do circuito"  # não testados, até um cenário os ver trabalhar (`_Provas.vistos`)
I_NADA_A = 1e-6  # menos do que isto é só a fuga das junções
P_SEM_FICHA_W = 0.05  # uma peça sem ficha térmica que gasta menos do que isto não aquece


@dataclass
class Prova:
    area: str
    titulo: str
    estado: str
    motivo: str  # numa frase: o que se viu, ou porque é que não se testou
    refs: list[str] = field(default_factory=list)
    valor: float | None = None
    limite: float | None = None
    unidade: str = ""
    como: str = ""  # de onde vem o valor: a conta, a situação da placa e o que se supôs
    falta: str = ""  # num `nao_testado`: o que fazer para se testar
    pontos: list = field(default_factory=list)  # onde está na placa (mm), como nos avisos
    linhas: list = field(default_factory=list)

    @property
    def margem_pct(self) -> float | None:
        """Quanto falta para o limite, em % dele (negativo: passou)."""
        if self.valor is None or not self.limite or self.unidade == "°C":  # 0 °C não é "sem calor": a % não diz nada
            return None
        if self.unidade == "mm":  # numa distância o limite é o mínimo
            return 100 * (self.valor - self.limite) / self.limite
        return 100 * (self.limite - self.valor) / self.limite

    def para_dict(self) -> dict:
        r = lambda x: None if x is None else round(x, 4)  # noqa: E731
        return {**asdict(self), "valor": r(self.valor), "limite": r(self.limite),
                "margem_pct": None if self.margem_pct is None else round(self.margem_pct, 1)}


@dataclass
class Resultado:
    provas: list[Prova]
    notas: list[str] = field(default_factory=list)  # os avisos "info": o que a simulação supôs
    pecas: list[str] = field(default_factory=list)  # as peças e as nets da placa, para comparar com outra versão dela
    nets: list[str] = field(default_factory=list)
    config: str = ""  # a do .pcb_sim com que se testou (`comparar_placa.marca_config`)

    def contar(self) -> dict[str, int]:
        return {e: sum(p.estado == e for p in self.provas) for e in ESTADOS}

    @property
    def falhou(self) -> bool:
        return any(p.estado == "falhou" for p in self.provas)

    def veredicto(self) -> str:
        """Uma frase. Nunca diz que a placa está boa: só o que se verificou e o que ficou por verificar."""
        n = self.contar()
        s = lambda k, um, varios: f"{k} {um if k == 1 else varios}"  # noqa: E731
        partes = [s(n["falhou"], "falha", "falhas")] if n["falhou"] else ["Sem falhas no que se testou"]
        if n["ver"]:
            partes.append(s(n["ver"], "ponto a ver", "pontos a ver"))
        partes.append(s(n["passou"], "prova passou", "provas passaram"))
        if n["nao_testado"]:
            partes.append(s(n["nao_testado"], "ficou por testar", "ficaram por testar"))
        return ", ".join(partes) + "."

    def para_dict(self) -> dict:
        from . import __version__
        from .comparar_placa import marca_codigo

        return {"formato": FORMATO, "versao": 1, "pcbsim": __version__, "codigo": marca_codigo(),
                "veredicto": self.veredicto(), "falhou": self.falhou, "contagem": self.contar(), "estados": NOMES, "areas": AREAS,
                "provas": [p.para_dict() for p in self.provas], "notas": self.notas, "pecas": self.pecas, "nets": self.nets, "config": self.config}

    def texto(self, tudo: bool = True) -> str:
        """Para o terminal e para o MCP, por estado e por área. Sem `tudo`, as que passaram só se contam."""
        out = [self.veredicto()]
        for e in ESTADOS:
            do_estado = [p for p in self.provas if p.estado == e]
            if not do_estado or (e == "passou" and not tudo):
                continue
            out.append(f"\n{NOMES[e].upper()} ({len(do_estado)})")
            for p in do_estado:
                quem = f" {_lista(p.refs, 8)}" if p.refs and not any(p.refs[0] in x for x in (p.titulo, p.motivo[:40])) else ""
                out.append(f"  [{AREAS[p.area]}] {p.titulo}{quem}: {p.motivo}")
                if p.margem_pct is not None and p.estado == "passou":
                    out[-1] += f" Margem de {_n(p.margem_pct, 0)} %."
                if p.como:
                    out.append(f"      Conta: {p.como}")
                if p.falta:
                    out.append(f"      Para testar: {p.falta}")
        if self.notas:
            out.append(f"\nO QUE A SIMULAÇÃO SUPÔS OU ASSINALA ({len(self.notas)})")
            out += [f"  {x}" for x in self.notas]
        return "\n".join(out)


def _n(x: float, casas: int = 2) -> str:
    return f"{x:.{casas}f}".replace(".", ",")


def _v(x: float) -> str:
    return f"{round(x, 2):g} V".replace(".", ",")


def _i(x: float) -> str:
    return f"{_n(x)} A" if abs(x) >= 1 else f"{_n(x * 1000, 1)} mA" if abs(x) >= 1e-4 else f"{_n(x * 1e6, 1)} µA"


def _w(x: float) -> str:
    return f"{_n(x)} W" if x >= 1 else f"{_n(x * 1000, 1)} mW"


def _lista(refs: list[str], n: int = 8) -> str:
    return ", ".join(refs[:n]) + (f" e mais {len(refs) - n}" if len(refs) > n else "")


@lru_cache(maxsize=4)
def _ler_pcb(caminho: str, _mudou: int):
    """O cobre da placa e a profundidade de cada camada (guardados até o ficheiro mudar)."""
    from . import cobre, pistas
    from . import sexpr as sx

    cb = cobre.load_copper(caminho)
    # As camadas que o ficheiro declara: uma sem cobre também conta para saber quais são vizinhas.
    camadas = [c[1] for c in sx.child(sx.ler(caminho), "layers")[1:] if str(c[1]).endswith(".Cu")]
    ordem = sorted(camadas, key=lambda c: (c != "F.Cu", c == "B.Cu", int("".join(x for x in c if x.isdigit()) or 0)))
    return cb, pistas.empilhamento(sx.ler(caminho), ordem).z


class _Provas:
    def __init__(self, amb: Ambiente, corridos: list[dict] | None = None):
        self.amb = amb
        self.vistos = {ref for r in corridos or [] for ref in r.get("refs", [])}  # os cenários viram-nos fazer o que deviam
        self.nl = amb.dc.nl if amb.dc is not None else None
        self.bib = amb.bib
        self.out: list[Prova] = []
        self.por_testar: dict[tuple, Prova] = {}
        fam = amb.mcu.familia if amb.mcu else "esp32"
        # As mensagens dos avisos já trazem os nomes dos pinos do STM32 (`cli._montar`): fazer o mesmo às daqui.
        self.pinos = (lambda t: re.sub(r"\bGPIO(\d+)\b", lambda m: nome_gpio(fam, int(m[1])), t)) if fam.startswith("stm32") else (lambda t: t)

    def junta(self, area: str, titulo: str, estado: str, motivo: str, refs=(), **k) -> Prova:
        p = Prova(area, self.pinos(titulo), estado, self.pinos(motivo), list(refs), **k)
        p.como = self.pinos(p.como)
        self.out.append(p)
        return p

    def sem_teste(self, area: str, titulo: str, motivo: str, refs=(), falta: str = "") -> None:
        """Um `nao_testado`; as peças com o mesmo motivo ficam numa só prova."""
        chave = (area, titulo, motivo)
        if chave in self.por_testar:
            p = self.por_testar[chave]
            p.refs = sorted({*p.refs, *refs}, key=_natural)
        else:
            self.por_testar[chave] = self.junta(area, titulo, "nao_testado", motivo, sorted(set(refs), key=_natural), falta=falta)

    def pecas(self):
        """(componente, tipo) das peças montadas, por ordem."""
        for c in sorted(self.nl.components.values(), key=lambda c: _natural(c.ref)):
            if not nao_montado(c):
                yield c, self.bib.tipo(c)

    def cis_sem_consumo(self) -> list[str]:
        """Os CIs a que a solução DC não dá potência nenhuma: nem consumo próprio nem elementos no circuito."""
        temps = self.amb.medidas.get("temperaturas") or {}
        return [c.ref for c, t in self.pecas() if t in ("ci", "buffer", *_SO_NO_TEMPO) and temps.get(c.ref, {}).get("p_w", 0.0) < 1e-6]

    # --- as verificações com medidas ---------------------------------------------------
    def cobre(self) -> None:
        if self.amb.origem != "cobre da PCB":
            self.sem_teste("cobre", "Ligações da PCB", "A simulação usa as ligações do esquemático: uma pista em falta ou um curto passavam sem se ver.",
                           falta="indica a .kicad_pcb em [placa] e usa ligacoes = \"cobre\".")
            return
        if not any(a.tipo in _LIGACOES and a.gravidade != "info" for a in self.amb.avisos):
            self.junta("cobre", "Ligações da PCB", "passou", "Cada net do esquemático está ligada no cobre, sem curtos entre nets.",
                       como=f"ilhas de cobre da .kicad_pcb contra as {len(self.nl.nets)} nets do esquemático.")
        q = self.amb.quedas
        if q is None or not q.redes:
            self.sem_teste("cobre", "Quedas nas pistas", "Não se calculou a resistência das pistas desta placa.")
            return
        from .quedas import AQUECE_AVISO_C, QUEDA_AVISO

        vistas = set()
        for x in q.pecas:  # da maior queda para a menor: a primeira de cada net
            if x.net in vistas or not x.v_rail:
                continue
            vistas.add(x.net)
            if x.v <= QUEDA_AVISO * x.v_rail:
                self.junta("cobre", f"Queda na {x.net.lstrip('/')}", "passou", f"o {x.ref} recebe menos {_n(x.v * 1000, 1)} mV do que o {x.fonte} dá.", [x.ref],
                           valor=x.v, limite=QUEDA_AVISO * x.v_rail, unidade="V",
                           como=f"R·I nas pistas entre o {x.fonte} e o {x.ref} e na volta pela massa, com {_i(x.i_a)}{x.quando}; limite de "
                                f"{_n(100 * QUEDA_AVISO, 0)} % dos {_v(x.v_rail)}.")
        frias = [f for f in q.fios if f.dt_c <= AQUECE_AVISO_C]
        if frias:  # uma prova só, com a que mais aquece: há uma por net
            f = frias[0]
            p = self.junta("cobre", "Pistas e vias", "passou", f"das {len(frias)} nets com corrente, a que mais aquece é a {f.net.lstrip('/')}: {_n(f.dt_c, 1)} °C com {_i(f.i_a)}.",
                           valor=f.dt_c, limite=AQUECE_AVISO_C, unidade="°C",
                           como=f"IPC-2221 na {'via' if f.troco.tipo == 'via' else 'pista'} mais fina de cada net{f.quando}; os planos não contam.")
            p.pontos = [[round((f.troco.p[0] + f.troco.p[2]) / 2, 3), round((f.troco.p[1] + f.troco.p[3]) / 2, 3)]]

    def tensoes(self) -> None:
        from .eletrico import tensoes_maximas

        campo = {"regulador": "v_max_entrada_v", "rele": "v_max_bobina"}
        for m in tensoes_maximas(self.nl, self.bib, self.amb, self.amb.dc.rails):
            tipo = self.bib.tipo(self.nl.components[m.ref])
            if m.maximo is None:
                chave = "v_max_pino_v" if "GPIO" in m.onde else campo.get(tipo, "v_max_alim_v")
                self.sem_teste("tensao", "Tensão máxima", "A ficha da peça não diz a tensão máxima absoluta.", [m.ref],
                               f"põe {chave} na ficha, com o valor da datasheet.")
                continue
            if m.v <= 0:  # a bobina de um relé que outro contacto alimenta: ainda não se sabe quanto recebe
                self.sem_teste("tensao", "Tensão das bobinas", "Quem lhe dá tensão é um interruptor ou outra peça, e não um rail: não se sabe quanto recebe.", [m.ref],
                               "liga-a na simulação e mede a bobina com o multímetro.")
                continue
            self.junta("tensao", f"{m.ref} {m.onde}", "falhou" if m.passa else "passou",
                       m.mensagem + " Na placa real fica destruído; a simulação continua como se aguentasse." if m.passa else f"{_v(m.v)}, com máximo de {_v(m.maximo)}.",
                       [m.ref], valor=m.v, limite=m.maximo, unidade="V", como="tensão da fonte ou do regulador sem carga contra o máximo absoluto da ficha.")
        self.condensadores()

    def condensadores(self) -> None:
        titulo = "Tensão dos condensadores"
        lista = self.amb.medidas.get("condensadores")
        if lista is None:
            if conds := [c.ref for c, t in self.pecas() if t == "condensador"]:
                self.sem_teste("tensao", titulo, "Sem alimentação no MCU não se calculam as tensões do circuito.", conds, "corrige primeiro a alimentação.")
            return
        for t in lista:
            if t.estado == "erro" and t.v_inversa:
                self.junta("tensao", f"{t.ref} polaridade", "falhou", t.mensagem, [t.ref], como="solução DC, com o pino 1 do símbolo como positivo.")
            elif t.sem_v:
                self.sem_teste("tensao", titulo, f"Não se sabe a tensão: {t.sem_v}.", [t.ref], "mede-a com a simulação a correr, ou confirma-a à mão.")
            elif t.nominal is None:
                self.sem_teste("tensao", titulo, "O esquemático não diz a tensão nominal: não se sabe se aguentam a que levam.", [t.ref],
                               "escreve-a no valor (10uF 25V), num campo Voltage, ou põe o número do fabricante em MPN.")
            else:
                self.junta("tensao", f"{t.ref} entre terminais", {"erro": "falhou", "aviso": "ver"}.get(t.estado, "passou"),
                           t.mensagem if t.estado != "ok" else f"{_v(t.v)}, com nominal de {_v(t.nominal)} ({t.de_onde}).", [t.ref], valor=t.v, limite=t.nominal, unidade="V",
                           como=f"tensão da datasheet do {t.do_ci} (a solução DC não calcula esta net)." if t.do_ci else
                           f"maior tensão da solução DC{t.quando or ' em repouso'}, entre todos os estados das saídas, dos botões e das entradas; os picos ao ligar não contam.")

    def protecoes(self) -> None:
        """Cada TVS contra o máximo das peças da linha dele, e sem conduzir em funcionamento normal (`tvs.py`)."""
        from . import tvs

        limite, normal = "Limite dos TVS", "TVS em funcionamento normal"
        lista = tvs.linhas(self.nl, self.bib, self.amb)
        faltam: dict[str, list] = {}
        for x in lista:
            onde = f"{x.tvs} ({x.net.lstrip('/')})"
            v, como = tvs.trabalho(x, self.amb)
            if x.problema == "sem_massa":
                self.sem_teste("tensao", limite, "Não estão ligados à massa: não se sabe a que tensão deixam a linha.", [x.tvs], "confirma as ligações deles.")
            elif x.problema == "grampo":
                self.sem_teste("tensao", limite, "São díodos às alimentações, e não um TVS: limitam à tensão delas mais a queda, e isso não se compara.", [x.tvs])
            elif x.problema == "sem_ficha":
                self.sem_teste("tensao", limite, "A ficha não diz a tensão de rutura: não se sabe a que tensão limitam.", [x.tvs],
                               "põe vbr_v, vbr_max_v, r_din_ohm e v_rwm_v na ficha, com os valores da datasheet.")
            elif x.problema == "ao_contrario" and v is None:
                self.sem_teste("tensao", normal, "Têm o ânodo na linha e o cátodo à massa: só servem numa linha de tensão negativa, e o NeoSim só simula tensões "
                               "positivas.", [x.tvs], "confirma a polaridade deles.")
            elif x.problema == "ao_contrario":
                self.junta("tensao", f"{x.tvs} em funcionamento normal ({x.net.lstrip('/')})", "falhou", f"está ao contrário: com {_v(v)} na linha conduz sempre, como um díodo.", [x.tvs],
                           como=f"ânodo na linha e cátodo à massa, pelos pinos da ficha; {como}. Se conduz nos dois sentidos, põe bidirecional = true na ficha.")
            if x.problema:
                continue
            if x.protege:
                self._limite_do_tvs(x, limite, onde)
                faltam.setdefault(x.tvs, []).extend(p for p in x.pinos if p.maximo is None)
            if v is None:
                self.sem_teste("tensao", normal, "A solução DC não dá tensão à linha destes TVS: não se sabe se fica abaixo da tensão de trabalho deles.", [x.tvs],
                               "mede a linha com a simulação a correr e compara-a com o VRWM da datasheet.")
            elif x.vrwm is None and v <= x.vbr:
                self.sem_teste("tensao", normal, "A ficha não diz a tensão de trabalho (VRWM).", [x.tvs], "põe v_rwm_v na ficha, com o valor da datasheet.")
            else:
                estado = "falhou" if v > x.vbr else "ver" if v > x.vrwm * (1 + 1e-6) else "passou"
                self.junta("tensao", f"{x.tvs} em funcionamento normal ({x.net.lstrip('/')})", estado, {
                    "falhou": f"a linha chega a {_v(v)}, acima da tensão de rutura dele ({_v(x.vbr)}): conduz sempre e queima-se.",
                    "ver": f"a linha chega a {_v(v)}, acima da tensão de trabalho dele ({_v(x.vrwm or 0)}, VRWM): pode começar a conduzir.",
                    "passou": f"a linha chega a {_v(v)}, e até {_v(x.vrwm or 0)} (VRWM) ele não conduz."}[estado], [x.tvs],
                    valor=v, limite=x.vbr if estado == "falhou" else x.vrwm, unidade="V", como=f"{como}, contra a ficha do TVS.")
        for ref, pinos in faltam.items():
            if not pinos:
                continue
            quais = lambda *campos: [p for p in pinos if p.campo in campos]  # noqa: B023, E731
            refs = lambda ps: list(dict.fromkeys(p.ref for p in ps))  # noqa: E731
            dizer = [p for p in pinos if p.campo not in ("", "ficha")]
            motivo = "Não se sabe se limita a tempo para todas as peças da linha."
            if dizer:
                motivo += f" A ficha não diz o máximo absoluto de: {_lista([f'{p.ref} {p.onde}' for p in dizer])}."
            if ps := quais("ficha"):
                motivo += f" Sem ficha: {_lista(refs(ps))}."
            if ps := quais(""):
                motivo += f" O que aguentam depende da tensão nos outros pinos, e não se compara: {_lista(refs(ps))}."
            falta = [f"{campo} ({_lista(refs(quais(campo)))})" for campo in dict.fromkeys(p.campo for p in dizer)]
            fazer = [f"põe na ficha, com o valor da datasheet: {', '.join(falta)}"] if falta else []
            if ps := quais("ficha"):
                fazer.append(f"guarda uma ficha [[peca]] para: {_lista(refs(ps))}")
            self.sem_teste("tensao", f"Limite do {ref}", motivo, [ref, *refs(pinos)], "; ".join(fazer) + "." if fazer else "")
        i = self.amb.tvs.get("i_pico_a")
        if isinstance(i, dict) and (fora := [ref for ref in i if ref not in {x.tvs for x in lista}]):
            self.junta("tensao", limite, "ver", f"O i_pico_a do [tvs] do .pcb_sim tem referências que não são de TVS montados nesta placa, e não contam: {_lista(fora)}.", fora)

    def _limite_do_tvs(self, x, limite: str, onde: str) -> None:
        p = x.fraco
        if p is None:
            if not x.pinos:
                self.sem_teste("tensao", limite, "Na linha deles não há nenhum CI nem transístor: o que está atrás de uma resistência ou de um díodo recebe outra tensão, "
                               "e não se compara.", [x.tvs])
            return
        amp = f"{x.i_a:g} A".replace(".", ",")
        aguenta = f"o {p.ref} não aguenta mais de {_v(p.maximo)} {p.onde}"
        do_mcu = (" Num pino do MCU isto fica a ver, porque se supõe que os díodos internos dele levam parte da descarga. Confirma a corrente que lá chega "
                  "(está em Interferências, se a linha vem de um conector), ou põe uma resistência em série entre o TVS e o pino.")
        if x.estado == "passou":
            motivo = f"com {amp}{' supostos' if x.i_suposta else ''} limita a {_v(x.v_limite)}; {aguenta}."
        elif x.vbr > p.maximo:
            motivo = f"só começa a conduzir aos {_v(x.vbr)}, e {aguenta}" + (
                f".{do_mcu}" if p.do_mcu else ": estraga-se antes de o TVS o proteger. Usa um TVS que limite mais abaixo, ou uma peça que aguente mais.")
        elif x.estado == "falhou":
            motivo = f"com {amp} deixa a linha chegar a {_v(x.v_tipica)}, e {aguenta}. Usa um TVS que limite mais abaixo, ou uma peça que aguente mais."
        else:
            motivo = f"com {amp} pode deixar a linha chegar a {_v(x.v_limite)}, e {aguenta}." + (
                " A corrente é suposta: escreve a que esperas em i_pico_a, no [tvs] do .pcb_sim." if x.i_suposta else
                " A resistência dinâmica é suposta: põe r_din_ohm na ficha do TVS." if x.rd_suposta else
                do_mcu if x.v_tipica > p.maximo else f" Com a tensão de rutura típica fica em {_v(x.v_tipica)}.")
        if x.vbr_max is None:
            rutura = "Vbr típico: a ficha não dá o máximo"
        else:
            rutura = f"Vbr máximo; com o típico, {_v(x.vbr)}, dá {_v(x.v_tipica)}"
        como = [f"V = Vbr + Rd · I = {_v(x.v_limite - x.rd * x.i_a)} + {_n(x.rd)} Ω · {amp} = {_v(x.v_limite)} ({rutura})",
                f"{amp} supostos, da IEC 61000-4-2 (8 kV por contacto) aos 30 ns" if x.i_suposta else f"{amp} do .pcb_sim"]
        if x.rd_suposta:
            como.append(f"{_n(x.rd)} Ω supostos: a ficha não dá a resistência dinâmica")
        como.append("máximos absolutos das fichas: " + _lista([f"{q.ref} {q.onde} {_v(q.maximo)}" for q in sorted((q for q in x.pinos if q.maximo is not None), key=lambda q: q.maximo)]))
        if len(x.nets) > 1:
            como.append(f"a linha junta {_lista([n.lstrip('/') for n in x.nets])}, sem nada pelo meio que segure uma sobretensão")
        if x.acima:
            como.append(f"na mesma linha há mais TVS, que limitam mais acima e não contam: {_lista(x.acima)}")
        self.junta("tensao", f"Limite do {onde}", x.estado, motivo, [x.tvs, *x.acima, *dict.fromkeys(q.ref for q in x.pinos if q.maximo is not None)],
                   valor=x.vbr if x.vbr > p.maximo else x.v_limite, limite=p.maximo, unidade="V",
                   como="; ".join(como) + ". Não contam a indutância das pistas (soma) nem os condensadores da linha (seguram).")

    def correntes(self) -> None:
        from .energia import pior_caso

        med = self.amb.medidas
        vistas = set()
        for c in med.get("correntes") or []:
            ref = c.nome.split(".")[0]
            vistas.add(ref)
            if c.i_a < I_NADA_A and (con := self._ficha_sem_nada(ref)):
                self.sem_teste("corrente", "Peças sem corrente", *self._o_que_ligar(con, ref))
                continue
            if c.i_a < I_NADA_A:  # um zero não prova nada: a peça não chegou a trabalhar
                self.sem_teste("corrente", "Peças sem corrente", "Em nenhum dos estados experimentados passou corrente nelas: não se viu o que aguentam (um díodo "
                               "de roda livre só conduz quando a bobina se desliga; uma saída de CI que não se simula conta como solta).", [ref],
                               "corre a simulação com o circuito no tempo e mede-as com o osciloscópio.")
                continue
            self.junta("corrente", f"{c.nome}, {c.onde.removeprefix('no ')}", "falhou" if c.passa else "passou",
                       c.mensagem if c.passa else f"{_i(c.i_a)}, com máximo de {_i(c.maximo)}.", [ref], valor=c.i_a, limite=c.maximo, unidade="A",
                       como=f"maior corrente da solução DC{c.quando or ' em repouso'}, entre todos os estados das saídas e dos botões; máximo da ficha.")
        for c, t in self.pecas():
            if t in ("led", "diodo", "npn", "pnp", "nmos", "pmos", "opto") and c.ref not in vistas:
                self.sem_teste("corrente", "Corrente máxima", "A ficha da peça não diz a corrente máxima (é uma ficha genérica, ou falta-lhe o valor).", [c.ref],
                               "põe if_max_a (LED ou díodo), ic_max_a ou id_max_a (transístor) na ficha da peça, com o valor da datasheet.")
        limites, ficha = self.amb.dc.drive, self.bib.identificar(self.nl.components[self.amb.mcu.ref]) if self.amb.mcu else None
        for g, (i, nivel) in sorted((med.get("gpios") or {}).items()):
            if i < I_NADA_A:
                continue  # uma entrada, ou um pino que só vai a um conector
            suposto = "" if ficha is not None and ficha.peca.eletrico.get("i_max_a") else " (suposto: a ficha não o diz)"
            i_max, i_rec = limites["i_max"], limites["i_rec"]
            estado = "falhou" if i > i_max else "ver" if i > i_rec else "passou"
            self.junta("corrente", f"GPIO{g}", estado, f"{_i(i)} com o pino a {nivel}, com máximo de {_i(i_max)}{suposto} e {_i(i_rec)} recomendados.",
                       [self.amb.mcu.ref], valor=i, limite=i_rec if estado != "falhou" else i_max, unidade="A",
                       como=f"circuito do pino resolvido a 0 e a 1, com {_n(limites['r'], 0)} Ω de saída.")
        en = self.amb.energia
        if en is None or not en.fontes:
            return
        quando = "com todas as saídas ligadas"
        if self.amb.mcu is None:
            from .cli import _consumo_do_circuito

            quando = "com os botões e interruptores fechados"
            est = pior_caso(en, _consumo_do_circuito(self.amb)[1])
        else:
            est = pior_caso(en)
        cis = self.cis_sem_consumo()
        fora = f" Falta o consumo de {_lista(cis)}, que o modelo não tem." if cis else ""
        for f in en.fontes:
            i = est.fontes.get(f.ref, {}).get("corrente_ma")
            if i is None:
                continue
            if not f.corrente_max:
                self.sem_teste("corrente", "Corrente das fontes", "O .pcb_sim não diz quanto a fonte aguenta.", [f.ref], "põe corrente_max_a no [[externo]] da fonte.")
                continue
            i /= 1000
            if i < I_NADA_A:
                self.sem_teste("corrente", "Corrente das fontes", "O modelo não dá consumo a nada do que esta fonte alimenta." + fora, [f.ref])
                continue
            self.junta("corrente", f"Fonte {f.ref}", "falhou" if i > f.corrente_max else "passou", f"a placa pede até {_i(i)} e a fonte dá {_i(f.corrente_max)}.{fora}",
                       [f.ref], valor=i, limite=f.corrente_max, unidade="A", como=f"soma dos consumos {quando} (valores típicos das fichas).")
        for lig in en.ligacoes:
            r = est.reguladores.get(lig.ref) if lig.tipo == "regulador" else None
            if r is None:
                continue
            i = r["corrente_ma"] / 1000
            if not lig.i_max:
                self.sem_teste("corrente", "Corrente dos reguladores", "A ficha não diz a corrente máxima do regulador.", [lig.ref], "põe i_max_a na ficha.")
            else:
                self.junta("corrente", f"Saída do {lig.ref}", "falhou" if i > lig.i_max else "passou", f"até {_i(i)}, com máximo de {_i(lig.i_max)}.{fora}", [lig.ref],
                           valor=i, limite=lig.i_max, unidade="A", como=f"soma dos consumos do rail {quando} (valores típicos das fichas).")

    def _ficha_sem_nada(self, ref: str) -> str:
        """O pino de conector ("J1.6") por onde passa toda a corrente desta peça, sem mais nada na net que a dê; "" se não há."""
        for p in self.nl.components[ref].pins.values():
            if not p.net or p.net in self.amb.rails or e_massa(p.net):
                continue
            outros = [(self.bib.tipo(c), f"{c.ref}.{q.number}") for c, q in self.nl.members(p.net) if c.ref != ref and not nao_montado(c)]
            con = [pino for t, pino in outros if t == "conector"]
            if con and all(t in ("conector", "diodo", "protecao", "mecanico") for t, _ in outros):
                return con[0]
        return ""

    def _o_que_ligar(self, con: str, ref: str) -> tuple[str, list[str], str]:
        """(motivo, peça, o que fazer) para uma peça que só trabalha com o que estiver ligado a esse conector."""
        for p in self.amb.perifericos:
            if p.tipo == "pre_carga" and con in [v for k, v in p.detalhes.items() if k.startswith("saida_")]:
                return (f"Comandam bobinas de relés que estão fora da placa, e o .pcb_sim não diz a resistência delas ({p.ref}).", [ref],
                        f"põe r_bobina_ohm nos parâmetros do {p.ref} no .pcb_sim, com o valor da datasheet do relé.")
        return ("A corrente delas só vem de um conector que não tem nada ligado na simulação.", [ref],
                "liga a fonte ou a carga desse conector na janela e testa outra vez.")

    def calor(self) -> None:
        temps = self.amb.medidas.get("temperaturas")
        if temps is None:
            self.sem_teste("calor", "Temperatura das peças", "Não se conseguiram calcular as temperaturas desta placa.")
            return
        ta = self.amb.termica.t_ambiente
        quando = "com todas as saídas ligadas" if self.amb.mcu is not None else "com os botões soltos"
        for ref, d in sorted(temps.items(), key=lambda kv: -(kv[1].get("t_c") or 0)):
            if d["estado"] == "sem_ficha":
                if d["p_w"] >= P_SEM_FICHA_W:
                    self.sem_teste("calor", "Temperatura das peças", "Sem ficha térmica para o encapsulamento, não se sabe a que temperatura chega.", [ref],
                                   "guarda uma ficha [[termico]] com o θJA da datasheet.")
                continue
            if d["p_w"] < 1e-3:
                continue  # não gasta: fica à temperatura da placa
            theta = self.amb.termica.fichas[ref].theta_ja
            viz = f" + {_n(d['vizinhos_c'], 1)} °C das vizinhas" if d.get("vizinhos_c", 0) >= 0.05 else ""
            estado = {"excesso": "falhou", "quente": "ver"}.get(d["estado"], "passou")
            self.junta("calor", ref, estado, f"chega a {_n(d['t_c'], 0)} °C, com máximo de {_n(d['t_max_c'], 0)} °C.", [ref], valor=d["t_c"], limite=d["t_max_c"], unidade="°C",
                       como=f"T = {_n(ta, 0)} °C + {_w(d['p_w'])} × {_n(theta, 0)} °C/W{viz} = {_n(d['t_c'], 1)} °C, {quando} (ficha {d['ficha']}).")
        if cis := self.cis_sem_consumo():
            self.sem_teste("calor", "Calor dos CIs", "O consumo próprio destes CIs não está no modelo: contam como se não aquecessem.", cis)

    def circuito(self) -> None:
        for p in self.amb.perifericos:
            if p.local != "placa" or p.tipo not in ("led", "rele") or p.detalhes.get("avaria"):
                continue
            oque, liga = ("relé", "fecha") if p.tipo == "rele" else ("LED", "acende")
            e = p.detalhes.get("eletrico") or {}
            if p.ativo == "circuito" and p.ref not in self.vistos:
                self.sem_teste("circuito", LEDS_DO_CIRCUITO, "Quem os liga é o circuito, e isso só se vê a simular a placa.", [p.ref],
                               "corre a simulação, ou escreve um cenário com o que se espera deles.")
            elif p.ativo in ("alto", "baixo", "sempre", "nunca"):
                n = {"alto": "1", "baixo": "0"}.get(p.ativo)
                d = e.get(n, {}) if n else e
                medida = f" ({_n(d['v_bobina'])} V na bobina)" if "v_bobina" in d else f" ({_n(d['i_ma'], 1)} mA)" if "i_ma" in d else ""
                texto = {"nunca": f"o {oque} nunca {liga}.", "sempre": f"{liga} sempre que a placa tem energia{medida}." if p.gpio < 0 else f"fica sempre ligado{medida}."}.get(
                    p.ativo, f"{liga} com o GPIO{p.gpio} a {n}{medida}.")
                self.junta("circuito", p.ref, "falhou" if p.ativo == "nunca" else "passou", texto, [p.ref],
                           como="circuito resolvido com o pino a 0 e a 1, com valores típicos e com os do limite da datasheet." if n else "solução DC com os rails da placa.")

    def isolamento(self) -> None:
        """As distâncias entre a alta tensão e a baixa tensão no cobre (`isolamento.py`)."""
        from . import isolamento as iso

        so_estas = "O NeoSim só mede as distâncias entre a alta tensão (TS) e a baixa tensão (LV): as outras, entre pistas (clearance), são do KiCad."
        self.sem_teste("cobre", "Distâncias de isolamento", so_estas, falta="corre o DRC do KiCad. Se a placa tem alta tensão e as nets não o dizem "
                       "(TS_POS, HV-), escreve-as em ts = [...] no [isolamento] do .pcb_sim.")
        c = getattr(self.amb, "isolamento", None) or {}
        titulo = "Distâncias TS/LV"
        if self.amb.pcb is None:
            if "ts" in iso.lados(self.nl, self.bib, self.amb.rails, c)[0].values():
                self.sem_teste("isolamento", titulo, "Sem a PCB não se medem.", falta="indica a .kicad_pcb em [placa].")
            return
        try:
            cb, z = _ler_pcb(str(self.amb.pcb), Path(self.amb.pcb).stat().st_mtime_ns)
            r = iso.da_placa(self.nl, self.bib, cb, z, self.amb.pcb, self.amb.rails, c)
            marcas = iso.marcas(self.amb.pcb) if r is not None else set()
        except Exception as e:  # noqa: BLE001 — diz-se que não se sabe, em vez de calar
            self.sem_teste("isolamento", titulo, f"A conta falhou ({type(e).__name__}: {e}).")
            return
        if r is None:
            if c.get("ts"):
                self.junta("isolamento", titulo, "falhou", f"Nenhuma net da placa é das que o [isolamento] dá como TS ({_lista(c['ts'])}), ou não há nenhuma de baixa tensão.")
            return
        self._distancias(r, marcas)

    def _distancias(self, r, marcas: set[str]) -> None:
        lim = r.limites
        mal = "ver" if lim.suposta else "falhou"  # sem a tensão, o limite é o do pior caso: não se sabe se falha
        base = (f"TS de {_n(lim.tensao_v, 0)} V" + (" (suposto, o máximo das regras: escreve tensao_v no [isolamento] do .pcb_sim)" if lim.suposta else "")
                + f", {'com' if lim.revestida else 'sem'} revestimento; limites: {lim.origem}")
        mm = lambda x: f"{_n(x)} mm"  # noqa: E731
        curto = lambda n: n.lstrip("/")  # noqa: E731
        trocos = lambda xs: [[*x.linha[k:k + 4]] for x in xs for k in range(0, len(x.linha) - 2, 2)]  # noqa: E731

        def distancia(titulo, sitios, limite, estado, onde, como) -> None:
            if not sitios:
                self.junta("isolamento", titulo, "passou", f"nenhum sítio com menos de {mm(limite)} {onde}.", como=f"{como}; {base}.")
                return
            ditos = [f"{curto(x.ts)} a {mm(x.mm)} de {curto(x.lv)} ({x.camada}" + (", por cobre sem net" if x.solto else "") + ")" for x in sitios[:6]]
            mais = f" e mais {len(sitios) - 6} sítios" if len(sitios) > 7 else " e mais 1 sítio" if len(sitios) == 7 else ""
            self.junta("isolamento", titulo, estado, f"{'; '.join(ditos)}{mais}. O mínimo é {mm(limite)}.", valor=sitios[0].mm, limite=limite, unidade="mm",
                       como=f"{como}; {base}.", linhas=trocos(sitios[:12]))

        from .isolamento import RASGO_MM

        distancia("No ar (clearance)", r.ar, lim.ar, mal, "no ar, na mesma face", "a direito entre o cobre de cada face; a máscara de solda não conta")
        distancia("Pela superfície (creepage)", r.superficie, lim.superficie, mal, "pela superfície",
                  f"caminho mais curto pelas faces da placa, à volta dos rasgos e furos com {_n(RASGO_MM, 1)} mm ou mais e pelos bordos"
                  + (f" ({r.estreitos} rasgo{'s' if r.estreitos > 1 else ''} mais estreito{'s' if r.estreitos > 1 else ''} não conta{'m' if r.estreitos > 1 else ''})" if r.estreitos else ""))
        dentro = "o limite dentro do FR4 é o da coluna do revestimento, por suposição" if "interior_mm" not in (self.amb.isolamento or {}) else "limite do .pcb_sim"
        estado = "ver" if "interior_mm" not in (self.amb.isolamento or {}) else mal
        distancia("Dentro da placa", sorted([*r.interior, *r.entre], key=lambda x: x.mm), lim.interior, estado, "nas camadas interiores nem de uma camada para outra",
                  f"a direito na mesma camada interior, e entre camadas com a profundidade do empilhamento; {dentro}")
        for ref, ts, lv in r.ligam:
            self.junta("isolamento", f"{ref} liga os dois lados", "falhou", f"{ref} liga a {curto(ts)} (TS) à {curto(lv)} (LV): os dois lados não estão isolados um do outro.", [ref],
                       como="as peças que não isolam, seguidas a partir de cada lado. Se uma das nets não é de alta tensão, escreve-a em lv = [...] no [isolamento].")
        minimo = lim.superficie
        for p in r.pecas:
            perto = p.mm < minimo
            self.junta("isolamento", f"{p.ref} sobre a barreira", "ver" if perto else "passou",
                       f"os pads {p.pinos[0]} (TS) e {p.pinos[1]} (LV) estão a {mm(p.mm)}, " + (f"menos do que os {mm(minimo)} pela superfície: um rasgo por baixo não alonga o caminho pelo corpo "
                       "da peça. Confirma o creepage do encapsulamento na datasheet, ou reveste esta zona." if perto else f"acima dos {mm(minimo)}."), [p.ref],
                       valor=p.mm, limite=minimo, unidade="mm", como=f"a direito entre os pads dos dois lados; o NeoSim não sabe o creepage do corpo da peça nem o isolamento dentro dela; {base}.", linhas=[p.linha])
        if r.furos:
            fs = sorted(r.furos, key=lambda x: x[1])
            self.junta("isolamento", "Furos de fixação", "ver", "; ".join(f"{ref} a {mm(d)} do cobre TS" for ref, d, _ in fs)
                       + f": um parafuso de metal leva a caixa para dentro dos {mm(minimo)}. Muda o furo de sítio ou usa parafuso e anilhas de nylon.", [f[0] for f in fs],
                       valor=fs[0][1], limite=minimo, unidade="mm", como=f"do bordo do furo ao cobre TS mais perto, a direito; a cabeça do parafuso ainda come mais; {base}.", linhas=[f[2] for f in fs])
        if r.soltos:
            n = len(r.soltos)
            de = {}
            for quem, _, _ in r.soltos:
                de[{"via": "vias", "zona": "zonas", "pista": "pistas", "desenho": "desenhos"}.get(quem, quem)] = de.get({"via": "vias", "zona": "zonas", "pista": "pistas", "desenho": "desenhos"}.get(quem, quem), 0) + 1
            quais = _lista([f"{k} {q}" if q in ("vias", "zonas", "pistas", "desenhos") else q for q, k in de.items()], 12)
            self.junta("isolamento", "Cobre sem net junto ao TS", "ver", f"{quais}: fica a uma tensão que não se sabe e conta como metal no caminho até à LV. Liga-o a uma net do TS ou tira-o.",
                       como=f"cobre sem net (ou de uma net sem lado) a menos de {mm(lim.interior)} do TS; {n} no total.", pontos=[[x, y] for _, x, y in r.soltos[:200]])
        if r.polos:
            self.junta("isolamento", "Entre polos do TS", "ver", "; ".join(f"{curto(x.ts)} a {mm(x.mm)} de {curto(x.lv)} ({x.camada})" for x in r.polos[:6])
                       + f": entre as nets que saem por conectores pode estar a tensão toda do TS. As regras TS/LV não dão um limite para isto; compara-se com os {mm(lim.ar)} do ar.",
                       valor=r.polos[0].mm, limite=lim.ar, unidade="mm", como="a direito, na mesma camada.", linhas=trocos(r.polos[:12]))
        falta = [x for x in ("TS", "LV") if x not in marcas]
        self.junta("isolamento", "Marcação na serigrafia", "ver" if falta else "passou",
                   f"falta escrever {' e '.join(f'«{x}»' for x in falta)} na zona respetiva." if falta else "«TS» e «LV» estão escritos na placa.",
                   como="textos da serigrafia dos dois lados; não se verifica se estão na zona certa nem se ela tem contorno (Formula Student Rules 2027, EV 4.3.6).")

    def interferencias(self) -> None:
        """As descargas eletrostáticas nos conectores (`esd.py`) e o retorno das pistas rápidas (`retorno.py`)."""
        cb = z = None
        if self.amb.pcb is not None:
            try:
                cb, z = _ler_pcb(str(self.amb.pcb), Path(self.amb.pcb).stat().st_mtime_ns)
            except Exception as e:  # noqa: BLE001 — diz-se que não se sabe, em vez de calar
                self.sem_teste("emc", "Descargas e retorno", f"Não se conseguiu ler o cobre da placa ({type(e).__name__}: {e}).")
                return
        for titulo, fazer in (("Descargas eletrostáticas", self._descargas), ("Retorno das pistas rápidas", self._retorno)):
            try:
                fazer(cb, z)
            except Exception as e:  # noqa: BLE001
                self.sem_teste("emc", titulo, f"A conta falhou ({type(e).__name__}: {e}).")
        self.sem_teste("emc", "Emissões", "O NeoSim não calcula o que a placa irradia (CISPR 32).", falta="mede num laboratório, ou com uma sonda de campo próximo.")

    def _descargas(self, cb, z) -> None:
        from . import esd

        titulo = "Descargas eletrostáticas"
        linhas = esd.linhas(self.nl, self.bib, self.amb.rails, cb, z)
        onde = {} if cb is None else {k: [round(sum(b[::2]) / 2, 3), round(sum(b[1::2]) / 2, 3)] for k, v in cb.pads().items() for b in [cb.itens[v[0]].bbox]}
        nome = lambda x: f"{x.pino} ({x.net.lstrip('/')})"  # noqa: E731
        sem: dict[str, list] = {}
        aguentam: dict[str, list] = {}
        for x in linhas:
            ref, num = x.pino.split(".", 1)
            ponto = [onde[ref, num]] if (ref, num) in onde else []
            if x.tipo == "sem":
                sem.setdefault(ref, []).append((x, ponto))
            elif x.tipo == "impulso":
                passa = x.i_a <= esd.I_HBM_A
                self.junta("emc", f"Descarga no {nome(x)}", "passou" if passa else "ver",
                           f"com o {x.tvs}, chegam ao pino do {x.cis[0]} {_i(x.i_a)} e {_v(x.v)} de pico" + (
                               "." if passa else f", acima dos {_i(esd.I_HBM_A)} do ensaio HBM de 2 kV: pode não aguentar. Encurta o ramal até ao {x.tvs} "
                               "e a volta dele à massa, ou põe uma resistência em série entre ele e o CI."),
                           [ref, x.tvs, *x.cis], valor=x.i_a, limite=esd.I_HBM_A, unidade="A", como=x.como, pontos=ponto)
            elif x.tipo == "rail" and x.v is not None:
                passa = x.v <= esd.SOBE_V
                como = f"ΔV = Q / C = {_n(esd.Q_C * 1e6, 1)} µC / {_n(x.c_f * 1e6, 1)} µF" if x.c_f else ""
                if x.tvs:
                    como += ("; " if como else "") + f"o {x.tvs} segura-o a Vbr + Rd · {esd.I_30NS_A:g} A"
                self.junta("emc", f"Descarga no {nome(x)}", "passou" if passa else "ver",
                           f"a alimentação sobe até {_v(x.v)}" + ("." if passa else ": junta capacidade à massa ao pé do conector, ou um TVS."), [ref, *([x.tvs] if x.tvs else [])],
                           valor=x.v, limite=esd.SOBE_V, unidade="V", como=como + " (sem contar a indutância até aos condensadores nem a queda deles com a tensão; limite suposto).",
                           pontos=ponto)
            elif x.tipo == "rail":
                sem.setdefault(ref, []).append((x, ponto))
            elif x.tipo == "aguenta":
                aguentam.setdefault(ref, []).append((x, ponto))
            elif x.tipo == "grampo":
                passa = x.i_a <= x.limite
                self.junta("emc", f"Descarga no {nome(x)}", "passou" if passa else "ver",
                           f"o {x.tvs} são díodos às alimentações e leva {_i(x.i_a)} de pico, com máximo de {_i(x.limite)}" + (
                               "." if passa else f": não é uma proteção contra descargas. Põe um TVS ao pé do {ref}, ou uma resistência entre ele e o {x.tvs}."),
                           [ref, x.tvs, *x.cis], valor=x.i_a, limite=x.limite, unidade="A", como=x.como, pontos=ponto)
            elif x.tipo == "tvs_sem_ficha":
                self.sem_teste("emc", titulo, "A ficha da proteção não diz a tensão de rutura: não se sabe quanto deixa passar.", [x.tvs],
                               "guarda uma ficha com vbr_v e r_din_ohm da datasheet.")
            elif x.tipo == "tvs_sem_massa":
                self.sem_teste("emc", titulo, "A proteção não está ligada à massa: não se sabe para onde leva a descarga.", [x.tvs], "confirma as ligações dela.")
            elif x.tipo == "sem_percurso":
                self.sem_teste("emc", titulo, "Têm proteção, mas sem o cobre não se sabe a que distância ela está: é isso que decide se serve.", [ref, x.tvs],
                               "indica a .kicad_pcb em [placa].")
            else:
                self.sem_teste("emc", titulo, "Os pinos destes conectores vão ter a peças que não são CIs (relés, LEDs, transístores, outros conectores): não se sabe o "
                               "que elas aguentam.", [ref])
        for ref, xs in aguentam.items():
            por: dict[str, list[str]] = {}
            for x, _ in xs:
                por.setdefault(x.motivo, []).append(nome(x))
            self.junta("emc", f"Descargas no {ref} que as peças aguentam", "passou", "; ".join(f"{_lista(ns, 12)}: {m}" for m, ns in por.items()) + ".", [ref],
                       como="; ".join(dict.fromkeys(["IEC 61000-4-2, 8 kV por contacto", *(x.como for x, _ in xs if x.como)])) + ".",
                       pontos=[y for _, p in xs for y in p])
        for ref, xs in sem.items():
            quais = _lista([nome(x) + (f" → {', '.join(x.cis[:2])}" if x.cis and x.tipo == "sem" else "") for x, _ in xs], 12)
            pior = max((x.i_a for x, _ in xs if x.i_a), default=None)
            um = len(xs) == 1
            self.junta("emc", f"Pinos do {ref} sem proteção", "ver",
                       f"{quais}: não {'tem' if um else 'têm'} TVS nem outra proteção contra descargas"
                       + (f", e {'chega' if um else 'chegam'} até {_i(pior)} ao CI (os 2 kV HBM são {_i(esd.I_HBM_A)})." if pior else " (nem condensador à massa)."),
                       [ref], valor=pior, limite=esd.I_HBM_A if pior else None, unidade="A" if pior else "",
                       como="IEC 61000-4-2, 8 kV por contacto: 30 A de pico em 0,8 ns. Se o conector fica dentro da caixa e ninguém lhe toca, não conta.",
                       pontos=[y for _, p in xs for y in p])
        self.sem_teste("emc", "Descargas fora dos conectores", "Só se veem os pinos dos conectores: botões, LEDs, antena e bordos da placa ficam de fora.",
                       falta="ensaia a placa montada na caixa.")

    def _retorno(self, cb, z) -> None:
        from . import retorno

        titulo = "Retorno das pistas rápidas"
        if cb is None:
            self.sem_teste("emc", titulo, "Sem a PCB não se vê o plano por baixo das pistas.", falta="indica a .kicad_pcb em [placa].")
            return
        r = retorno.analisar(self.nl, self.bib, cb, z, self.amb.rails)
        quais = lambda ns: _lista([n.lstrip("/") for n in ns], 8)  # noqa: E731
        if not r.nets:
            self.sem_teste("emc", titulo, "Não se reconheceu nenhuma pista rápida pelo nome (relógio, SPI, USB, CAN, Ethernet, cristal)." if not r.sem_pistas
                           else f"As nets rápidas ({quais(r.sem_pistas)}) não têm pistas na placa.",
                           falta="se a placa as tem, dá nomes às nets (SPI_SCK, USB_DP...).")
            return
        como = ("cada pista rápida seguida de 0,25 em 0,25 mm sobre a camada de cobre ao lado; volta = caminho mais curto pelo plano menos a distância direta. Assinala-se a partir de "
                f"{_n(retorno.VOLTA_MM, 0)} mm de volta ou {_n(retorno.SEM_PLANO_MM, 0)} mm sem plano (supostos).")
        if not r.planos:
            self.junta("emc", titulo, "ver", f"A placa não tem planos de massa nem de alimentação: a corrente de {quais(r.nets)} volta por onde calha, num laço grande.",
                       como=como)
            return
        por_net: dict[str, list] = {}
        for f in r.falhas:
            por_net.setdefault(f.net, []).append(f)
        for net, fs in por_net.items():
            f = max(fs, key=lambda f: (f.volta is None, f.volta or 0.0, f.mm))
            if f.troca:
                o = f"passa do plano {f.plano.lstrip('/')} para o {f.troca.lstrip('/')}: a corrente de retorno tem de saltar de um para o outro por um condensador"
            elif not f.plano:
                o = f"tem {_n(f.mm, 1)} mm de pista sem plano nenhum na camada ao lado"
            elif f.volta is None:
                o = f"sai de cima do plano {f.plano.lstrip('/')} e anda {_n(f.mm, 1)} mm sem nenhum por baixo"
            else:
                o = f"cruza um corte no plano {f.plano.lstrip('/')}: a corrente de retorno anda mais {f'de {_n(retorno.PROCURA_MM, 0)}' if f.volta > retorno.PROCURA_MM else _n(f.volta, 1)} mm para dar a volta"
            self.junta("emc", f"Retorno da {net.lstrip('/')}", "ver", f"{net.lstrip('/')} ({f.camada}) {o}" + (f" (e mais {len(fs) - 1} sítio{'s' if len(fs) > 2 else ''})." if len(fs) > 1 else "."),
                       como=como, linhas=[[round(v, 3) for v in x.linha] for x in fs])
        boas = {n: v for n, v in r.nets.items() if n not in por_net}
        if boas:
            pct = 100 * sum(c for _, c in boas.values()) / max(sum(t for t, _ in boas.values()), 1e-9)
            self.junta("emc", titulo, "passou", f"{quais(boas)}: há plano por baixo em {_n(pct, 0)} % das pistas, e nenhum corte obriga o retorno a dar uma volta grande.",
                       como=como + " As pistas rápidas reconhecem-se pelo nome da net ou do pino do CI.")

    def firmware(self, cenarios: list[str] | None, corridos: list[dict] | None, a_correr: bool = False) -> None:
        mcu = self.amb.mcu
        if mcu is not None:
            from .dc import _STRAPPING

            if mcu.familia not in _STRAPPING:
                self.sem_teste("firmware", "Pinos de arranque", f"O NeoSim não verifica os pinos de arranque do {nome_familia(mcu.familia)}.", [mcu.ref])
            elif not any(a.tipo == "strapping" and a.gravidade != "info" for a in self.amb.avisos):
                self.junta("firmware", "Pinos de arranque", "passou", "O circuito deixa-os no nível de que o chip precisa para arrancar.", [mcu.ref],
                           como="solução DC com o pull interno de cada pino, os botões soltos e as saídas em entrada.")
        feitos = {r["nome"]: r for r in corridos or []}
        for r in feitos.values():
            mal = [*r["falhas"], *(f"{e['texto']}: {e['porque']}" if e["porque"] else e["texto"] for e in r["esperas"] if not e["passou"])]
            self.junta("firmware", f"Cenário «{r['nome']}»", "passou" if r["passou"] else "falhou",
                       " | ".join(mal) if mal else f"as {len(r['esperas'])} esperas deram certo em {_n(r['simulado_s'], 1)} s simulados.",
                       como="simulação com o firmware e as ligações do cobre (pcbsim testar)." if mcu is not None else "simulação do circuito (pcbsim testar).")
        porfazer = [n for n in cenarios or [] if n not in feitos]
        if porfazer and a_correr:
            n = len(porfazer)
            self.sem_teste("firmware", "Cenários", f"Ainda estão a correr: {'falta' if n == 1 else 'faltam'} {n} de {len(cenarios)}.", falta="espera que acabem.")
        elif porfazer:
            self.sem_teste("firmware", "Cenários", f"Há {len(porfazer)} por correr: {_lista([f'«{n}»' for n in porfazer], 5)}.",
                           falta="corre `pcbsim testar-placa --cenarios`.")
        elif not feitos:
            oque = "O firmware não correu neste teste: não se sabe se faz o que devia na placa." if mcu is not None else "O circuito não correu no tempo neste teste."
            self.sem_teste("firmware", "Funcionamento", oque, [mcu.ref] if mcu is not None else [],
                           "escreve um cenarios.toml com o que se espera (docs/cenarios.md) e corre `pcbsim testar-placa --cenarios`.")

    def modelo(self) -> None:
        amb = self.amb
        if amb.nao_reconhecidas:
            self.sem_teste("modelo", "Peças sem ficha", "Não entram na simulação: nada do que fazem, gastam ou aguentam se verificou.", amb.nao_reconhecidas,
                           "guarda uma ficha [[peca]] com os valores da datasheet.")
        so_tempo = [c.ref for c, t in self.pecas() if t in _SO_NO_TEMPO]
        if so_tempo:
            self.sem_teste("modelo", "CIs que só correm no tempo", "As saídas deles contam aqui como soltas: o que comandam só se vê a simular a placa.", so_tempo,
                           "corre a simulação, ou escreve um cenário.")
        try:
            from . import netlist_spice

            omitidos = netlist_spice.gerar(self.nl, self.bib, amb, amb.dc.rails, externo=True, pasta=amb.pasta).omitidos
        except Exception as e:  # noqa: BLE001 — diz-se que não se sabe, em vez de calar
            self.sem_teste("modelo", "Circuito no tempo", f"Não se conseguiu montar o circuito para o ngspice ({type(e).__name__}: {e}).")
            omitidos = {}
        sem_ficha = set(amb.nao_reconhecidas)
        for ref, porque in sorted(omitidos.items(), key=lambda x: _natural(x[0])):
            c = self.nl.components.get(ref)
            if c is None or ref in sem_ficha or nao_montado(c) or self.bib.tipo(c) in _NAO_SAO_CIRCUITO:
                continue
            self.sem_teste("modelo", "Peças fora do circuito", f"O NeoSim não simula o que fazem: {'sem modelo SPICE' if 'sem modelo SPICE' in porque else porque}.", [ref],
                           "dá-lhes um modelo SPICE na ficha ([peca.spice]).")
        if amb.mcu is not None and amb.mcu.familia.startswith("esp32"):
            self.sem_teste("firmware", "Wi-Fi e Bluetooth", "O QEMU não os simula.", [amb.mcu.ref], "experimenta na placa real.")
        self.sem_teste("modelo", "Footprints", "O NeoSim não compara as medidas dos footprints com as das datasheets.", falta="confirma-os no KiCad.")

    # --- os avisos ---------------------------------------------------------------------
    def avisos(self) -> list[str]:
        """Junta às provas o que os avisos dizem. Um erro que já é de uma prova com medidas dá-lhe a mensagem; os
        outros são provas próprias. Devolve as notas (os avisos "info")."""
        notas, usadas = [], set()
        for a in self.amb.avisos:
            if a.gravidade == "info":
                if not a.mensagem.startswith("Peças sem ficha na biblioteca"):
                    notas.append(a.mensagem)
                continue
            estado = "falhou" if a.gravidade == "erro" else "ver"
            area, titulo = _DO_AVISO.get(a.tipo, ("circuito", "Circuito"))
            p = self._prova_de(a, area, estado, usadas)
            if p is None:
                p = self.junta(area, titulo, estado, a.mensagem, a.refs)
            else:
                p.motivo = a.mensagem
                p.estado = min(p.estado, estado, key=ESTADOS.index)
            usadas.add(id(p))
            p.pontos, p.linhas = p.pontos or a.pontos, p.linhas or a.linhas
        return notas

    def _prova_de(self, a, area: str, estado: str, usadas: set[int]) -> Prova | None:
        areas = {area, "corrente"} if a.tipo in ("eletrico", "energia") else {area}
        livres = [p for p in self.out if p.area in areas and id(p) not in usadas and p.estado != "nao_testado"]
        if p := next((p for p in livres if p.motivo == a.mensagem), None):
            return p
        do_maximo = "acima do" in a.mensagem or "só dá" in a.mensagem
        if a.tipo in ("eletrico", "energia") and do_maximo:
            quem = a.mensagem.split(":")[0].split(" a ")[0]  # "GPIO5 a 0: ...", "U1: 1200 mA..."
            return next((p for p in livres if p.area == "corrente" and p.valor is not None and p.estado in ("falhou", "ver")
                         and (p.titulo == quem or quem in p.refs and not p.titulo.startswith(("GPIO", "P")))), None)
        if a.tipo == "termica" and a.refs:
            return next((p for p in livres if p.titulo == a.refs[0] and p.estado == estado), None)
        if a.tipo == "eletrico" and a.refs:
            return next((p for p in livres if p.area == "circuito" and p.titulo == a.refs[0]), None)
        return None


def testar(amb: Ambiente, cenarios: list[str] | None = None, corridos: list[dict] | None = None, a_correr: bool = False) -> Resultado:
    """As provas de uma placa já montada (`cli._build`). `cenarios`: os nomes dos que o projeto tem; `corridos`:
    os resultados do `testar.correr_todos` para os que já se correram; `a_correr`: os outros ainda estão a correr."""
    p = _Provas(amb, corridos)
    if p.nl is None or p.bib is None:
        p.junta("modelo", "Circuito", "falhou", "Não se conseguiu montar o circuito da placa.")
        return Resultado(p.out, p.avisos())
    p.cobre()
    p.tensoes()
    p.protecoes()
    if amb.alimentacao:
        for area, titulo in (("corrente", "Correntes"), ("calor", "Temperaturas"), ("circuito", "LEDs e relés")):
            p.sem_teste(area, titulo, "O MCU não tem alimentação: não faz sentido medi-las antes de isso estar resolvido.", falta="corrige primeiro a alimentação.")
    else:
        p.junta("alimentacao", "Tensão dos rails", "passou", "; ".join(f"{n.lstrip('/')} a {_v(v)}" for n, v in sorted(amb.rails.items()) if v) or "não há rails nesta placa.",
                [amb.mcu.ref] if amb.mcu else [], como="tensão de cada rail sem carga, das fontes do .pcb_sim e dos reguladores.") if amb.rails else None
        p.correntes()
        p.calor()
        p.circuito()
    p.isolamento()
    p.interferencias()
    p.firmware(cenarios, corridos, a_correr)
    p.modelo()
    notas = p.avisos()
    ordem = {a: i for i, a in enumerate(AREAS)}
    provas = sorted(p.out, key=lambda x: (ESTADOS.index(x.estado), ordem[x.area]))
    return Resultado(provas, notas, sorted(p.nl.components, key=_natural), sorted(p.nl.nets))


def cenarios_do_projeto(alvo: Path):
    """(o ficheiro de cenários do projeto ou None, o que está mal nele). Não ter cenários não é um erro."""
    from . import testar as t

    try:
        f = t.ficheiro_do_projeto(alvo)
    except t.ErroCenario:
        return None, ""
    try:
        return t.ler(f), ""
    except t.ErroCenario as e:
        return None, str(e)


def do_projeto(alvo: Path, *, correr: bool = False, sem_cli: bool = False, rapido: bool = False, flash: str | None = None,
               work: Path | None = None, log=print) -> Resultado:
    """Testa um projeto (.pcb_sim ou pasta). Com `correr`, compila o firmware e corre também os cenários dele."""
    from . import cli, comparar_placa
    from . import testar as t

    cfg, sch, pcb, _, usar, nl = t._ler_projeto(alvo, sem_cli)
    amb = cli._build(nl, sch, usar, cfg, pcb)[0]
    f, mal = cenarios_do_projeto(alvo)
    corridos = None
    if correr and f is not None:
        imagem = t.firmware_do_projeto(f.projeto, flash, sem_cli=sem_cli, work=work, log=log) if any(c.simula for c in f.cenarios) else None
        corridos = t.correr_todos(f.projeto, f.cenarios, imagem, work=work, rapido=rapido, sem_cli=sem_cli)
    r = testar(amb, [c.nome for c in f.cenarios] if f is not None else None, corridos)
    r.config = comparar_placa.marca_config(cfg)
    if mal:
        r.provas.insert(0, Prova("firmware", "Ficheiro de cenários", "falhou", mal))
    return r


class NaJanela:
    """O teste da placa aberta na janela (`POST /testar`): as provas na hora e os cenários numa thread, um pedido
    de cada vez. Os cenários leem o projeto do disco: os resultados deitam-se fora quando ele muda."""

    def __init__(self):
        self.lock = threading.Lock()
        self.versoes = None  # as do projeto aberto (`versoes_placa.Versoes`)
        self._limpar()

    def _limpar(self) -> None:
        self.chave: tuple = ()
        self.corridos: list[dict] = []
        self.total, self.a_correr, self.erro, self.quando = 0, False, "", ""

    @staticmethod
    def _chave(cfg, ficheiro) -> tuple:
        from .cli import versao

        return tuple((str(x), versao(x)) for x in (cfg.caminho, cfg.esquematico_path, cfg.pcb_path if cfg.pcb else None, ficheiro) if x)

    def pedido(self, ctx, body: dict) -> dict:
        """`{}`: o estado agora. `{"correr": true}`: começa a correr os cenários do projeto. `comparar`: o id da versão
        da placa com que se compara (`versoes_placa.Versoes.comparar`)."""
        editor, atual = getattr(ctx, "editor", None), ctx.atual()
        amb = editor.amb if editor is not None else getattr(atual, "ambiente", None)
        if amb is None or getattr(amb, "dc", None) is None:
            return {"erro": "sem placa para testar"}
        cfg = getattr(editor, "cfg", None)
        alvo = Path(cfg.caminho) if cfg is not None and cfg.caminho and Path(cfg.caminho).exists() else None
        f, mal = cenarios_do_projeto(alvo) if alvo is not None else (None, "")
        with self.lock:
            chave = self._chave(cfg, f.caminho if f else None) if alvo is not None else ()
            if chave != self.chave and not self.a_correr:
                self._limpar()
                self.chave = chave
            if body.get("correr") and f is not None and not self.a_correr:
                self.a_correr, self.corridos, self.erro, self.total, self.quando = True, [], "", len(f.cenarios), ""
                threading.Thread(target=self._correr, args=(f, getattr(ctx, "_compilar", None) or threading.Lock()), daemon=True, name="pcbsim-cenarios").start()
            corridos = list(self.corridos)
            cenarios = {"ficheiro": str(f.caminho) if f else "", "nomes": [c.nome for c in f.cenarios] if f else [], "erro": mal or self.erro,
                        "a_correr": self.a_correr, "feitos": len(corridos), "total": self.total, "quando": self.quando}
        with ctx.lock if hasattr(ctx, "lock") else threading.Lock():
            copia = copy.deepcopy(amb)  # as contas mexem nos relés da solução DC, e a simulação usa-a ao mesmo tempo
        r = testar(copia, cenarios["nomes"] or None, corridos, cenarios["a_correr"])
        comparacao = self._comparar(editor, r, cenarios, body.get("comparar")) if editor is not None else None
        return {**r.para_dict(), "cenarios": cenarios, "comparacao": comparacao}

    def _comparar(self, editor, r: Resultado, cenarios: dict, com) -> dict | None:
        """Guarda o resultado desta versão da placa e diz o que mudou desde outra."""
        from . import comparar_placa, versoes_placa
        from .cli import versao

        r.config = comparar_placa.marca_config(editor.cfg)
        d = {"projeto": str(editor.cfg.caminho or editor.sch), "cenarios": versao(cenarios["ficheiro"]), **r.para_dict()}
        # Os cenários correm com a placa do disco, que com a simulação ligada já pode ser outra.
        guardar = not cenarios["a_correr"] and (not cenarios["feitos"] or versoes_placa.da_placa(editor.sch, editor.pcb)["id"] == editor.versao_placa["id"])
        onde = versoes_placa.pasta(editor.cfg, editor.sch, editor.pcb)
        with self.lock:
            if self.versoes is None or self.versoes.pasta != onde:
                self.versoes = versoes_placa.Versoes(onde)
            c = self.versoes.comparar(editor.versao_placa, d, com if isinstance(com, str) else "", guardar)
            r.notas += self.versoes.erros
        return c

    def _correr(self, f, compilar) -> None:
        from . import testar as t

        erro = ""
        try:
            with compilar:  # a janela pode estar a compilar o mesmo firmware
                imagem = t.firmware_do_projeto(f.projeto) if any(c.simula for c in f.cenarios) else None
            t.correr_todos(f.projeto, f.cenarios, imagem, ao_acabar=self._feito)
        except (Exception, SystemExit) as e:  # noqa: BLE001 — mostra-se na janela
            erro = str(e) or type(e).__name__
        with self.lock:
            self.a_correr, self.erro, self.quando = False, erro, time.strftime("%H:%M")

    def _feito(self, r: dict) -> None:
        with self.lock:
            self.corridos.append(r)
