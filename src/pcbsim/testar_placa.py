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
from pathlib import Path

from .biblioteca import _natural, nao_montado
from .board import Ambiente, nome_familia, nome_gpio

ESTADOS = ("falhou", "ver", "nao_testado", "passou")  # do que interessa mais para o que interessa menos
NOMES = {"falhou": "Falhou", "ver": "A ver", "nao_testado": "Não testado", "passou": "Passou"}
AREAS = {
    "cobre": "Cobre", "alimentacao": "Alimentação", "tensao": "Tensões", "corrente": "Correntes", "calor": "Calor",
    "circuito": "Circuito", "firmware": "Firmware", "modelo": "Peças e ficheiros",
}
# Tipo do aviso -> (área, título da prova quando não é de nenhuma medida)
_DO_AVISO = {
    "aberto": ("cobre", "Ligação em falta"), "curto": ("cobre", "Curto-circuito"), "solto": ("cobre", "Pinos sem ligação"),
    "falta": ("cobre", "Peça ou pino em falta"), "ponte": ("cobre", "Ponte de cobre"), "zona": ("cobre", "Zonas de cobre"),
    "avaria": ("cobre", "Não vai funcionar"), "diferente": ("cobre", "PCB diferente do esquemático"), "cobre": ("cobre", "Pistas"),
    "alimentacao": ("alimentacao", "Alimentação"), "energia": ("corrente", "Consumo"), "sobretensao": ("tensao", "Sobretensão"),
    "tolerancias": ("tensao", "Tolerâncias"), "termica": ("calor", "Temperatura"), "eletrico": ("circuito", "Circuito"),
    "strapping": ("firmware", "Pino de arranque"), "firmware": ("firmware", "Firmware"), "qemu": ("firmware", "QEMU"),
    "biblioteca": ("modelo", "Ficha da peça"), "config": ("modelo", "Ficheiro do projeto"),
}
_LIGACOES = ("aberto", "curto", "solto", "falta", "diferente", "avaria")
_NAO_SAO_CIRCUITO = {"conector", "mecanico", "jumper", "botao", "interruptor", "mcu"}
_SO_NO_TEMPO = {"temporizador", "ampop", "comparador", "logica", "flipflop"}  # na solução DC as saídas ficam soltas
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
        return 100 * (self.limite - self.valor) / self.limite

    def para_dict(self) -> dict:
        r = lambda x: None if x is None else round(x, 4)  # noqa: E731
        return {**asdict(self), "valor": r(self.valor), "limite": r(self.limite),
                "margem_pct": None if self.margem_pct is None else round(self.margem_pct, 1)}


@dataclass
class Resultado:
    provas: list[Prova]
    notas: list[str] = field(default_factory=list)  # os avisos "info": o que a simulação supôs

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
        return {"veredicto": self.veredicto(), "falhou": self.falhou, "contagem": self.contar(), "estados": NOMES, "areas": AREAS,
                "provas": [p.para_dict() for p in self.provas], "notas": self.notas}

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
        conds = [c.ref for c, t in self.pecas() if t == "condensador"]
        if conds:
            self.sem_teste("tensao", "Tensão dos condensadores", "A NeoSim não compara a tensão de cada condensador com a tensão nominal dele.", conds,
                           "confirma-as à mão: a nominal fica acima da tensão da net, com folga.")

    def correntes(self) -> None:
        from .energia import pior_caso

        med = self.amb.medidas
        vistas = set()
        for c in med.get("correntes") or []:
            ref = c.nome.split(".")[0]
            vistas.add(ref)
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
                self.sem_teste("circuito", "LEDs e relés do circuito", "Quem os liga é o circuito, e isso só se vê a simular a placa.", [p.ref],
                               "corre a simulação, ou escreve um cenário com o que se espera deles.")
            elif p.ativo in ("alto", "baixo", "sempre", "nunca"):
                n = {"alto": "1", "baixo": "0"}.get(p.ativo)
                d = e.get(n, {}) if n else e
                medida = f" ({_n(d['v_bobina'])} V na bobina)" if "v_bobina" in d else f" ({_n(d['i_ma'], 1)} mA)" if "i_ma" in d else ""
                texto = {"nunca": f"o {oque} nunca {liga}.", "sempre": f"{liga} sempre que a placa tem energia{medida}." if p.gpio < 0 else f"fica sempre ligado{medida}."}.get(
                    p.ativo, f"{liga} com o GPIO{p.gpio} a {n}{medida}.")
                self.junta("circuito", p.ref, "falhou" if p.ativo == "nunca" else "passou", texto, [p.ref],
                           como="circuito resolvido com o pino a 0 e a 1, com valores típicos e com os do limite da datasheet." if n else "solução DC com os rails da placa.")

    def firmware(self, cenarios: list[str] | None, corridos: list[dict] | None) -> None:
        mcu = self.amb.mcu
        if mcu is not None:
            from .dc import _STRAPPING

            if mcu.familia not in _STRAPPING:
                self.sem_teste("firmware", "Pinos de arranque", f"A NeoSim não verifica os pinos de arranque do {nome_familia(mcu.familia)}.", [mcu.ref])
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
        if porfazer:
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
            self.sem_teste("modelo", "Peças fora do circuito", f"A NeoSim não simula o que fazem: {'sem modelo SPICE' if 'sem modelo SPICE' in porque else porque}.", [ref],
                           "dá-lhes um modelo SPICE na ficha ([peca.spice]).")
        if amb.mcu is not None and amb.mcu.familia.startswith("esp32"):
            self.sem_teste("firmware", "Wi-Fi e Bluetooth", "O QEMU não os simula.", [amb.mcu.ref], "experimenta na placa real.")
        self.sem_teste("cobre", "Distâncias de isolamento", "A NeoSim não verifica distâncias entre pistas (clearance e creepage).", falta="corre o DRC do KiCad.")
        self.sem_teste("modelo", "Footprints", "A NeoSim não compara as medidas dos footprints com as das datasheets.", falta="confirma-os no KiCad.")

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


def testar(amb: Ambiente, cenarios: list[str] | None = None, corridos: list[dict] | None = None) -> Resultado:
    """As provas de uma placa já montada (`cli._build`). `cenarios`: os nomes dos que o projeto tem; `corridos`:
    os resultados do `testar.correr_todos` para os que já se correram."""
    p = _Provas(amb, corridos)
    if p.nl is None or p.bib is None:
        p.junta("modelo", "Circuito", "falhou", "Não se conseguiu montar o circuito da placa.")
        return Resultado(p.out, p.avisos())
    p.cobre()
    p.tensoes()
    if amb.alimentacao:
        for area, titulo in (("corrente", "Correntes"), ("calor", "Temperaturas"), ("circuito", "LEDs e relés")):
            p.sem_teste(area, titulo, "O MCU não tem alimentação: não faz sentido medi-las antes de isso estar resolvido.", falta="corrige primeiro a alimentação.")
    else:
        p.junta("alimentacao", "Tensão dos rails", "passou", "; ".join(f"{n.lstrip('/')} a {_v(v)}" for n, v in sorted(amb.rails.items()) if v) or "não há rails nesta placa.",
                [amb.mcu.ref] if amb.mcu else [], como="tensão de cada rail sem carga, das fontes do .pcb_sim e dos reguladores.") if amb.rails else None
        p.correntes()
        p.calor()
        p.circuito()
    p.firmware(cenarios, corridos)
    p.modelo()
    notas = p.avisos()
    ordem = {a: i for i, a in enumerate(AREAS)}
    provas = sorted(p.out, key=lambda x: (ESTADOS.index(x.estado), ordem[x.area]))
    return Resultado(provas, notas)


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
    from . import cli
    from . import testar as t

    cfg, sch, pcb, _, usar, nl = t._ler_projeto(alvo, sem_cli)
    amb = cli._build(nl, sch, usar, cfg, pcb)[0]
    f, mal = cenarios_do_projeto(alvo)
    corridos = None
    if correr and f is not None:
        imagem = t.firmware_do_projeto(f.projeto, flash, sem_cli=sem_cli, work=work, log=log) if any(c.simula for c in f.cenarios) else None
        corridos = t.correr_todos(f.projeto, f.cenarios, imagem, work=work, rapido=rapido, sem_cli=sem_cli)
    r = testar(amb, [c.nome for c in f.cenarios] if f is not None else None, corridos)
    if mal:
        r.provas.insert(0, Prova("firmware", "Ficheiro de cenários", "falhou", mal))
    return r


class NaJanela:
    """O teste da placa aberta na janela (`POST /testar`): as provas na hora e os cenários numa thread, um pedido
    de cada vez. Os cenários leem o projeto do disco: os resultados deitam-se fora quando ele muda."""

    def __init__(self):
        self.lock = threading.Lock()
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
        """`{}`: o estado agora. `{"correr": true}`: começa a correr os cenários do projeto."""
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
        r = testar(copia, cenarios["nomes"] or None, corridos)
        return {**r.para_dict(), "cenarios": cenarios}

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
