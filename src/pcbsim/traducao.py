"""Tradução opcional (PT -> EN) das mensagens dinâmicas enviadas para a janela.

Os módulos da simulação (`cobre.py`, `board.py`, `sim.py`, `testar_placa.py`...) mantêm
o texto original em português de Portugal (ver CONTRIBUTING.md). Este módulo só atua
na fronteira com a interface (`server.py`, `inicio.py`, `janela.py`) quando o idioma
escolhido nas preferências é `"en"`.
"""

from __future__ import annotations

import re

from . import estaticos

_VIRGULA_NUM = re.compile(r"(?<=\d),(?=\d)")

_TEXTOS_PERIF = {
    "aceso": "on",
    "apagado": "off",
    "ligado": "on",
    "desligado": "off",
    "COM–NO fechado": "COM–NO closed",
    "COM–NC fechado": "COM–NC closed",
    "nível alto": "high",
    "nível baixo": "low",
    "conduz (carga à massa)": "conducting (load to ground)",
    "aberta": "open",
    "dá tensão à carga": "supplying load",
    "premido": "pressed",
    "solto": "released",
}

_AREAS = {
    "cobre": "Copper",
    "alimentacao": "Power",
    "tensao": "Voltages",
    "corrente": "Currents",
    "calor": "Heat",
    "circuito": "Circuit",
    "isolamento": "TS/LV Isolation",
    "emc": "Interference",
    "firmware": "Firmware",
    "modelo": "Parts and files",
}

_ESTADOS = {
    "falhou": "Failed",
    "ver": "Needs review",
    "nao_testado": "Not tested",
    "passou": "Passed",
}

_TITULOS_EXATOS = {
    "Ligação em falta": "Missing connection",
    "Curto-circuito": "Short circuit",
    "Pinos sem ligação": "Unconnected pins",
    "Peça ou pino em falta": "Missing part or pin",
    "Ponte de cobre": "Copper bridge",
    "Zonas de cobre": "Copper zones",
    "Não vai funcionar": "Will not work",
    "PCB diferente do esquemático": "PCB differs from schematic",
    "Pistas": "Traces",
    "Alimentação": "Power",
    "Consumo": "Power draw",
    "Sobretensão": "Overvoltage",
    "Tensão dos condensadores": "Capacitor voltage",
    "Tolerâncias": "Tolerances",
    "Temperatura": "Temperature",
    "Circuito": "Circuit",
    "Pino de arranque": "Strapping pin",
    "Firmware": "Firmware",
    "QEMU": "QEMU",
    "Ficha da peça": "Part entry",
    "Ficheiro do projeto": "Project file",
    "Descargas eletrostáticas": "Electrostatic discharge",
    "Retorno das pistas rápidas": "High-speed trace return",
    "LEDs e relés do circuito": "Circuit LEDs and relays",
    "Cenários": "Scenarios",
    "Isolamento TS/LV": "TS/LV isolation",
    "Distâncias de isolamento": "Isolation distances",
    "Tensão máxima": "Maximum voltage",
    "Peças sem corrente": "Parts with no current",
    "Calor dos CIs": "IC heat",
}

_DIALOGOS = {
    "Projeto KiCad (*.kicad_pro;*.kicad_sch)": "KiCad project (*.kicad_pro;*.kicad_sch)",
    "Todos os ficheiros (*.*)": "All files (*.*)",
    "Projeto NeoSim (*.pcb_sim)": "NeoSim project (*.pcb_sim)",
    "Firmware (*.hex;*.elf;*.bin)": "Firmware (*.hex;*.elf;*.bin)",
    "Modelos 3D (*.step;*.stp;*.wrl)": "3D models (*.step;*.stp;*.wrl)",
}

_PADROES_TITULO = (
    (re.compile(r"^Pinos do (.+) sem proteção$"), r"Unprotected pins on \1"),
    (re.compile(r"^Retorno da (.+)$"), r"Return path for \1"),
    (re.compile(r"^Cenário «(.+)»$"), r"Scenario “\1”"),
)


def _num_en(texto: str) -> str:
    return _VIRGULA_NUM.sub(".", texto)


def _en() -> bool:
    return estaticos.idioma() == "en"


def filtros_dialogo(tipos: tuple[str, ...]) -> tuple[str, ...]:
    """Traduz os rótulos de filtro de ficheiros dos diálogos nativos."""
    if not _en():
        return tipos
    return tuple(_DIALOGOS.get(x, x) for x in tipos)


def _mais_sitios(s: str | None) -> str:
    if not s:
        return ""
    m = re.match(r" \(e mais (\d+) sítios?\)$", s)
    if not m:
        return s
    n = int(m.group(1))
    return f" (and {n} more {'location' if n == 1 else 'locations'})"


def texto_mensagem(msg: str) -> str:
    """Traduz avisos e motivos de provas quando o idioma ativo é inglês."""
    if not msg:
        return msg
    s = msg.strip()

    # Falta cobre na net GND: C5.2, C6.2 não chegam ao resto da net.
    if m := re.match(r"^Falta cobre na net ([^:]+): (.+) não cheg(?:a|am) ao resto da net\.$", s):
        return f"Missing copper on net {m.group(1)}: {m.group(2)} not connected to the rest of the net."

    # L1: ponte de cobre no próprio componente (jumper fechado) liga COIL_1 e TANK_NODE.
    if m := re.match(r"^([^:]+): ponte de cobre no próprio componente \(jumper fechado\) liga (.+)\.$", s):
        ligas = re.sub(r" e ([^,]+)$", r" and \1", m.group(2))
        return f"{m.group(1)}: copper bridge inside the component (closed jumper) connects {ligas}."

    # O pcbsim não corre o firmware do U2 (ESP32-C3_SuperMini): ...
    if m := re.match(
        r"^O pcbsim não corre o firmware do ([^(]+) \(([^)]+)\): os pinos dele põem-se à mão no painel "
        r"\(0, 1 ou solto\) e o resto da placa simula-se\. Corre o do (.+)\.$",
        s,
    ):
        sup = m.group(3).replace("ESP32 clássico", "classic ESP32").replace(" e dos STM32 ", ", and STM32 ").replace(" e ", " and ")
        return (
            f"pcbsim does not run firmware for {m.group(1).strip()} ({m.group(2)}): its pins can be set "
            f"manually in the panel (0, 1, or floating) while the rest of the board is simulated. "
            f"Supported: {sup}."
        )

    # Peças sem ficha na biblioteca (não entram na simulação elétrica): ...
    if m := re.match(r"^Peças sem ficha na biblioteca \(não entram na simulação elétrica\): (.+)\.$", s):
        return f"Parts without a library entry (excluded from electrical simulation): {m.group(1)}."

    # U4 (LMV358): não há ficha desta peça na biblioteca. Pelo símbolo do KiCad é ...
    if m := re.match(
        r"^([^:]+): não há ficha desta peça na biblioteca\. Pelo símbolo do KiCad é ([^;]+); suponho (.+)\. Uma ficha com os valores da datasheet tira a dúvida\.$",
        s,
    ):
        papel = m.group(2).replace("amplificador operacional duplo", "dual op-amp").replace("amplificador operacional", "op-amp")
        sup = _num_en(m.group(3)).replace("ganho × largura de banda de", "gain-bandwidth of").replace(" e saída de ", " and output impedance ")
        return f"{m.group(1)}: no library entry for this part. From the KiCad symbol it looks like a {papel}; assuming {sup}. Add a datasheet entry to remove this assumption."

    # J1.2 (GROVE_5V): não tem TVS nem outra proteção contra descargas (nem condensador à massa).
    if m := re.match(r"^(.+): não tem TVS nem outra proteção contra descargas \(nem condensador à massa\)\.$", s):
        return f"{m.group(1)}: no TVS or other ESD protection (no capacitor to ground)."

    # NRF_MISO (F.Cu) cruza um corte no plano GND: a corrente de retorno anda mais [de ]15,0 mm para dar a volta( (e mais N sítio(s)))?.
    if m := re.match(
        r"^(\S+) \(([^)]+)\) cruza um corte no plano ([^:]+): a corrente de retorno anda mais (de )?([0-9,]+) mm para dar a volta( \(e mais \d+ sítios?\))?\.$",
        s,
    ):
        mais = "more than " if m.group(4) else ""
        return f"{m.group(1)} ({m.group(2)}) crosses a split in the {m.group(3)} plane: return current detours by {mais}{_num_en(m.group(5))} mm{_mais_sitios(m.group(6))}."

    # NRF_SCK (F.Cu) tem 12,3 mm de pista sem plano nenhum na camada ao lado( (e mais N sítio(s)))?.
    if m := re.match(
        r"^(\S+) \(([^)]+)\) tem ([0-9,]+) mm de pista sem plano nenhum na camada ao lado( \(e mais \d+ sítios?\))?\.$",
        s,
    ):
        return f"{m.group(1)} ({m.group(2)}) has {_num_en(m.group(3))} mm of trace with no reference plane on the adjacent layer{_mais_sitios(m.group(4))}."

    # Não se conseguiu montar o circuito da placa.
    if s == "Não se conseguiu montar o circuito da placa.":
        return "Could not build the board circuit."

    if s == "O NeoSim só mede as distâncias entre a alta tensão (TS) e a baixa tensão (LV): as outras, entre pistas (clearance), são do KiCad.":
        return "NeoSim only measures distances between high voltage (TS) and low voltage (LV): other trace-to-trace clearances are checked in KiCad."
    if s == "A ficha da peça não diz a tensão máxima absoluta.":
        return "The part entry does not specify the absolute maximum voltage."
    if s == "O esquemático não diz a tensão nominal: não se sabe se aguentam a que levam.":
        return "The schematic does not specify the voltage rating: it is unknown whether they can handle the applied voltage."
    if s == "Em nenhum dos estados experimentados passou corrente nelas: não se viu o que aguentam (um díodo de roda livre só conduz quando a bobina se desliga; uma saída de CI que não se simula conta como solta).":
        return "No current flowed through them in any tested state: their limits were not checked (a flyback diode only conducts when the coil turns off; an unsimulated IC output is treated as floating)."
    if s == "O consumo próprio destes CIs não está no modelo: contam como se não aquecessem.":
        return "The quiescent power dissipation of these ICs is not modeled: they are treated as generating no heat."

    return msg


def _titulo(titulo: str) -> str:
    if titulo in _TITULOS_EXATOS:
        return _TITULOS_EXATOS[titulo]
    for padrao, sub in _PADROES_TITULO:
        if padrao.match(titulo):
            return padrao.sub(sub, titulo)
    return titulo


def _veredicto(texto: str) -> str:
    s = texto.rstrip(".")
    partes = []
    for p in s.split(", "):
        if p == "Sem falhas no que se testou":
            partes.append("No failures in what was tested")
        elif m := re.match(r"^(\d+) falhas?$", p):
            n = int(m.group(1))
            partes.append(f"{n} {'failure' if n == 1 else 'failures'}")
        elif m := re.match(r"^(\d+) pontos? a ver$", p):
            partes.append(f"{m.group(1)} to review")
        elif m := re.match(r"^(\d+) provas? (?:passou|passaram)$", p):
            partes.append(f"{m.group(1)} passed")
        elif m := re.match(r"^(\d+) (?:ficou|ficaram) por testar$", p):
            partes.append(f"{m.group(1)} not tested")
        else:
            partes.append(p)
    return ", ".join(partes) + "."


def texto_periferico(texto: str) -> str:
    """Traduz o texto curto do cartão de um periférico (ex.: 'aceso', 'nível baixo')."""
    if not texto:
        return texto
    partes = []
    for p in str(texto).split(" · "):
        p = _TEXTOS_PERIF.get(p, p)
        partes.append(_num_en(p))
    return " · ".join(partes)


def periferico(card: dict) -> dict:
    """Devolve uma cópia do cartão do periférico traduzida se o idioma for inglês."""
    if not _en() or not isinstance(card, dict):
        return card
    novo = {**card}
    if "texto" in novo and novo["texto"]:
        novo["texto"] = texto_periferico(novo["texto"])
    if "avaria" in novo and novo["avaria"]:
        novo["avaria"] = texto_mensagem(novo["avaria"])
    return novo


def estado_app(estado: dict) -> dict:
    """Traduz avisos e cartões de periféricos no payload de `/estado`."""
    if not _en() or not isinstance(estado, dict):
        return estado
    novo = {**estado}
    if "avisos" in novo and isinstance(novo["avisos"], list):
        novo["avisos"] = [{**a, "mensagem": texto_mensagem(a.get("mensagem", ""))} for a in novo["avisos"]]
    if "perifericos" in novo and isinstance(novo["perifericos"], list):
        novo["perifericos"] = [periferico(p) for p in novo["perifericos"]]
    return novo


def resultado_testes(res: dict) -> dict:
    """Traduz a resposta de `POST /testar` quando o idioma é inglês."""
    if not _en() or not isinstance(res, dict) or "provas" not in res:
        return res
    novo = {**res}
    if "veredicto" in novo and novo["veredicto"]:
        novo["veredicto"] = _veredicto(novo["veredicto"])
    if "areas" in novo and isinstance(novo["areas"], dict):
        novo["areas"] = {k: _AREAS.get(k, v) for k, v in novo["areas"].items()}
    if "estados" in novo and isinstance(novo["estados"], dict):
        novo["estados"] = {k: _ESTADOS.get(k, v) for k, v in novo["estados"].items()}
    if "provas" in novo and isinstance(novo["provas"], list):
        novo["provas"] = [
            {
                **p,
                "titulo": _titulo(p.get("titulo", "")),
                "motivo": texto_mensagem(p.get("motivo", "")),
                "como": texto_mensagem(p.get("como", "")),
                "falta": texto_mensagem(p.get("falta", "")),
            }
            for p in novo["provas"]
        ]
    if "notas" in novo and isinstance(novo["notas"], list):
        novo["notas"] = [texto_mensagem(n) for n in novo["notas"]]
    return novo
