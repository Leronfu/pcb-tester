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
    "Ligações da PCB": "PCB connections",
    "Quedas nas pistas": "Trace voltage drops",
    "Tensão das bobinas": "Coil voltage",
    "Corrente máxima": "Maximum current",
    "Corrente das fontes": "Power supply current",
    "Corrente dos reguladores": "Regulator current",
    "Temperatura das peças": "Part temperature",
    "Descargas e retorno": "ESD and return path",
    "Emissões": "Emissions",
    "Descargas fora dos conectores": "ESD outside connectors",
    "Pinos de arranque": "Strapping pins",
    "Funcionamento": "Operation",
    "Peças sem ficha": "Parts without a library entry",
    "CIs que só correm no tempo": "ICs simulated only in time domain",
    "Circuito no tempo": "Time-domain circuit",
    "Peças fora do circuito": "Parts outside the circuit",
    "Wi-Fi e Bluetooth": "Wi-Fi and Bluetooth",
    "Footprints": "Footprints",
    "Furos de fixação": "Mounting holes",
    "Cobre sem net junto ao TS": "Unassigned copper near TS",
    "Entre polos do TS": "Between TS poles",
    "Marcação na serigrafia": "Silkscreen markings",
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
    (re.compile(r"^Limite do (.+)$"), r"Limit for \1"),
    (re.compile(r"^Descarga no (.+)$"), r"ESD on \1"),
    (re.compile(r"^(.+) sobre a barreira$"), r"\1 across the barrier"),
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

    # Not tested — cobre / tensao / corrente / calor / circuito / isolamento / emc / firmware / modelo
    _exatas = {
        "A simulação usa as ligações do esquemático: uma pista em falta ou um curto passavam sem se ver.": "The simulation uses the schematic connections: a missing trace or short circuit would go unnoticed.",
        "Não se calculou a resistência das pistas desta placa.": "Trace resistance was not calculated for this board.",
        "Quem lhe dá tensão é um interruptor ou outra peça, e não um rail: não se sabe quanto recebe.": "Supplied by a switch or another part rather than a rail: the received voltage is unknown.",
        "Sem alimentação no MCU não se calculam as tensões do circuito.": "Without power to the MCU, circuit voltages cannot be calculated.",
        "Não estão ligados à massa: não se sabe a que tensão deixam a linha.": "Not connected to ground: the clamping voltage on the line is unknown.",
        "São díodos às alimentações, e não um TVS: limitam à tensão delas mais a queda, e isso não se compara.": "These are clamping diodes to the supply rails, not a TVS: they clamp to the rail plus forward drop, which is not compared.",
        "A ficha não diz a tensão de rutura: não se sabe a que tensão limitam.": "The part entry does not specify the breakdown voltage: the clamping level is unknown.",
        "A solução DC não dá tensão à linha destes TVS: não se sabe se fica abaixo da tensão de trabalho deles.": "The DC solution does not assign a voltage to this TVS line: it is unknown whether it stays below the working voltage.",
        "A ficha não diz a tensão de trabalho (VRWM).": "The part entry does not specify the working voltage (VRWM).",
        "Na linha deles não há nenhum CI nem transístor: o que está atrás de uma resistência ou de um díodo recebe outra tensão,": "There is no IC or transistor on their line: parts behind a resistor or diode see a different voltage.",
        "A ficha da peça não diz a corrente máxima (é uma ficha genérica, ou falta-lhe o valor).": "The part entry does not specify the maximum current (generic entry or missing value).",
        "O .pcb_sim não diz quanto a fonte aguenta.": "The .pcb_sim file does not specify the supply current rating.",
        "A ficha não diz a corrente máxima do regulador.": "The part entry does not specify the regulator maximum current.",
        "Não se conseguiram calcular as temperaturas desta placa.": "Temperatures could not be calculated for this board.",
        "Sem ficha térmica para o encapsulamento, não se sabe a que temperatura chega.": "Without thermal data for the package, the operating temperature is unknown.",
        "Quem os liga é o circuito, e isso só se vê a simular a placa.": "They are driven by the circuit, which can only be seen while simulating the board.",
        "Sem a PCB não se medem.": "Cannot be measured without the PCB.",
        "O NeoSim não calcula o que a placa irradia (CISPR 32).": "NeoSim does not calculate radiated emissions (CISPR 32).",
        "A ficha da proteção não diz a tensão de rutura: não se sabe quanto deixa passar.": "The protection entry does not specify the breakdown voltage: pass-through voltage is unknown.",
        "A proteção não está ligada à massa: não se sabe para onde leva a descarga.": "The protection device is not connected to ground: the discharge path is unknown.",
        "Têm proteção, mas sem o cobre não se sabe a que distância ela está: é isso que decide se serve.": "Protected, but without the PCB copper layout the distance to the protection device is unknown.",
        "Só se veem os pinos dos conectores: botões, LEDs, antena e bordos da placa ficam de fora.": "Only connector pins are checked: buttons, LEDs, antennas, and board edges are excluded.",
        "Sem a PCB não se vê o plano por baixo das pistas.": "Without the PCB, the reference plane under the traces cannot be checked.",
        "Não se reconheceu nenhuma pista rápida pelo nome (relógio, SPI, USB, CAN, Ethernet, cristal).": "No high-speed trace was recognized by name (clock, SPI, USB, CAN, Ethernet, crystal).",
        "Não entram na simulação: nada do que fazem, gastam ou aguentam se verificou.": "Excluded from simulation: their function, power draw, and limits were not checked.",
        "As saídas deles contam aqui como soltas: o que comandam só se vê a simular a placa.": "Their outputs are treated as floating here: what they drive can only be seen while simulating the board.",
        "O QEMU não os simula.": "Not simulated by QEMU.",
        "O NeoSim não compara as medidas dos footprints com as das datasheets.": "NeoSim does not compare footprint dimensions against datasheets.",
        "O MCU não tem alimentação: não faz sentido medi-las antes de isso estar resolvido.": "The MCU has no power: measuring these does not make sense until power is fixed.",
        # Falta / dicas comuns
        "corrige primeiro a alimentação.": "fix the power supply first.",
        "mede-a com a simulação a correr, ou confirma-a à mão.": "measure it during simulation, or verify manually.",
        "confirma as ligações deles.": "check their connections.",
        "confirma as ligações dela.": "check its connections.",
        "põe v_rwm_v na ficha, com o valor da datasheet.": "add v_rwm_v to the part entry using the datasheet value.",
        "põe corrente_max_a no [[externo]] da fonte.": "add corrente_max_a to the supply [[externo]] entry.",
        "põe i_max_a na ficha.": "add i_max_a to the part entry.",
        "indica a .kicad_pcb em [placa].": "specify the .kicad_pcb file in [placa].",
        "mede num laboratório, ou com uma sonda de campo próximo.": "measure in a lab or with a near-field probe.",
        "espera que acabem.": "wait for them to finish.",
        "experimenta na placa real.": "test on the physical board.",
        "confirma-os no KiCad.": "verify them in KiCad.",
    }
    if s in _exatas:
        return _exatas[s]

    if m := re.match(r"^Não se sabe a tensão: (.+)\.$", s):
        return f"Voltage unknown: {m.group(1)}."
    if m := re.match(r"^A conta falhou \((.+)\)\.$", s):
        return f"Calculation failed ({m.group(1)})."
    if m := re.match(r"^Não se conseguiu ler o cobre da placa \((.+)\)\.$", s):
        return f"Could not read the board copper ({m.group(1)})."
    if m := re.match(r"^O NeoSim não verifica os pinos de arranque do (.+)\.$", s):
        return f"NeoSim does not check strapping pins for {m.group(1)}."
    if m := re.match(r"^Ainda estão a correr: faltam? (\d+) de (\d+)\.$", s):
        return f"Still running: {m.group(1)} of {m.group(2)} remaining."
    if m := re.match(r"^Há (\d+) por correr: (.+)\.$", s):
        return f"{m.group(1)} left to run: {m.group(2)}."
    if m := re.match(r"^Não se conseguiu montar o circuito para o ngspice \((.+)\)\.$", s):
        return f"Could not build the circuit for ngspice ({m.group(1)})."
    if m := re.match(r"^O NeoSim não simula o que fazem: (.+)\.$", s):
        mot = m.group(1).replace("sem modelo SPICE", "no SPICE model")
        return f"NeoSim does not simulate their behavior: {mot}."

    # --- Avisos da verificação da placa (board.py, cobre.py, cli.py, dc.py, eletrico.py, alimentacao.py, quedas.py, termica.py, monitores.py, projeto_sim.py) ---
    # Curto-circuito / zonas / diferenças entre esquemático e PCB
    if m := re.match(r"^Curto entre as nets (.+) e (.+): (.+)\.$", s):
        return f"Short circuit between nets {m.group(1)} and {m.group(2)}: {m.group(3)}."
    if m := re.match(r"^Não (?:vão|vai) funcionar na placa: (.+)\. Causa: (.+)$", s):
        return f"Will not work on the board: {m.group(1)}. Cause: {texto_mensagem(m.group(2))}"
    if m := re.match(r"^(.+): no esquemático é o ([^ ]+) \(nível ([^)]+)\), mas na PCB ficou ([^ ]+) \(nível ([^)]+)\)\.$", s):
        return f"{m.group(1)}: in the schematic it is {m.group(2)} (active {m.group(3)}), but on the PCB it is {m.group(4)} (active {m.group(5)})."
    if m := re.match(r"^(.+): na PCB aparece como (\S+) no (\S+), o que não acontece no esquemático\.$", s):
        return f"{m.group(1)}: appears on the PCB as {m.group(2)} on {m.group(3)}, which is not in the schematic."
    if m := re.match(r"^(.+): o (\S+) está em curto com o (\S+)\. Os dois pinos ficam sempre ao mesmo nível e podem estragar-se se o firmware os puser em níveis diferentes\. A simulação segue o (\S+)\.$", s):
        return f"{m.group(1)}: {m.group(2)} is shorted to {m.group(3)}. Both pins stay at the same level and may be damaged if firmware drives them differently. Simulation follows {m.group(4)}."

    # MCU / múltiplos MCUs / pinos de strapping
    if m := re.match(r"^(.+) \(([^)]+)\): não reconheço nenhum pino como GPIO, e nada na placa fica ligado ao firmware\. Os pinos do símbolo chamam-se (.+); os GPIO têm de ter nomes como (.+)\.$", s):
        return f"{m.group(1)} ({m.group(2)}): no pin was recognized as a GPIO, so nothing on the board connects to the firmware. Symbol pins are named {m.group(3)}; GPIOs must be named like {m.group(4)}."
    if m := re.match(r"^A placa tem mais do que um microcontrolador: só (.+)\. Os pinos do (.+) ficam soltos\.$", s):
        quem = m.group(1).replace("o firmware do ", "firmware for ").replace(" corre", " runs").replace("os pinos do ", "pins of ").replace(" se põem à mão", " are set manually")
        return f"The board has more than one microcontroller: only {quem}. Pins of {m.group(2)} are left floating."
    if m := re.match(r"^Pino de strapping: (.+), entre o 0 e o 1: o modo de arranque fica ao acaso\.$", s):
        return f"Strapping pin: {m.group(1)}, between 0 and 1: boot mode is indeterminate."
    if m := re.match(r"^Pino de strapping: (.+): (.+)\.$", s):
        return f"Strapping pin: {m.group(1)}: {m.group(2)}."

    # Biblioteca / valores ilegíveis / resistências variáveis / .pcb_sim
    if m := re.match(r"^Fichas de peças ignoradas: (.+)$", s):
        return f"Ignored part entries: {m.group(1)}"
    if m := re.match(r"^(.+): não consigo ler o valor (.+) como resistência \(ex\.: 330, 4k7, 10k\); na simulação fica como circuito aberto\.$", s):
        return f"{m.group(1)}: cannot parse value {m.group(2)} as a resistance (e.g. 330, 4k7, 10k); treated as an open circuit."
    if m := re.match(r"^(.+) \(([^)]*)\): não sei a tensão deste zener e na simulação ele não segura nada; escreve-a no valor \(ex\.: 3V3\)\.$", s):
        return f"{m.group(1)} ({m.group(2)}): unknown zener voltage, so it does not clamp in simulation; write it in the value (e.g. 3V3)."
    if m := re.match(r"^(.+) \(([^)]*)\) é uma resistência variável: simula-se com o valor escrito, o máximo dela\.$", s):
        return f"{m.group(1)} ({m.group(2)}) is a variable resistor: simulated at its written maximum value."
    if m := re.match(r"^Retirados da simulação no \.pcb_sim: (.+)\.$", s):
        return f"Excluded from simulation in .pcb_sim: {m.group(1)}."

    # Simulação DC / térmica / pistas / PCB em falta
    if s == "A solução DC da placa não convergiu: as tensões e as correntes do circuito podem estar erradas.":
        return "The board DC solution did not converge: circuit voltages and currents may be inaccurate."
    if m := re.match(r"^Ficha térmica ignorada: (.+)$", s):
        return f"Ignored thermal entry: {m.group(1)}"
    if m := re.match(r"^Não consegui calcular as temperaturas \((.+)\)\.$", s):
        return f"Could not calculate temperatures ({m.group(1)})."
    if m := re.match(r"^Não consegui calcular a resistência das pistas \((.+)\): a simulação usa cobre sem resistência\.$", s):
        return f"Could not calculate trace resistance ({m.group(1)}): simulation uses zero-resistance copper."
    if m := re.match(r"^Peças que dissipam mais de 50 mW sem ficha térmica: (.+)\.$", s):
        return f"Parts dissipating more than 50 mW without thermal data: {m.group(1)}."
    if m := re.match(r"^Não encontrei a PCB \(\.kicad_pcb\) (.+): a simulação usa as ligações do esquemático e não verifica o cobre \(uma pista em falta passa sem erro\)\.(.*)$", s):
        return f"Could not find the PCB (.kicad_pcb) {m.group(1)}: simulation uses schematic connections and does not verify copper (missing traces go undetected).{m.group(2)}"

    # Queda nas pistas / cobre fino
    if m := re.match(r"^Queda nas pistas: o (\S+) recebe menos ([0-9,]+ (?:mV|V)) do que o (\S+) dá na ([^ ]+)(.*)$", s):
        return f"Trace drop: {m.group(1)} receives {_num_en(m.group(2))} less than {m.group(3)} supplies on {m.group(4)}{_num_en(m.group(5))}"
    if m := re.match(r"^Cobre fino: a net (\S+) leva ([0-9,]+ (?:mA|A)) por (.+)$", s):
        return f"Thin copper: net {m.group(1)} carries {_num_en(m.group(2))} through {_num_en(m.group(3))}"

    # LEDs, botões, relés, alimentações
    if m := re.match(r"^(.+): (botão|botao|rele|relé|led) sem duas ligações; não entra na simulação\.$", s, re.I):
        return f"{m.group(1)}: {m.group(2)} lacks two connections; excluded from simulation."
    if m := re.match(r"^(.+): (botão|botao|rele|relé|led) sem duas ligações; não entra no circuito\.$", s, re.I):
        return f"{m.group(1)}: {m.group(2)} lacks two connections; excluded from the circuit."
    if m := re.match(r"^(.+): LED com pinos por ligar\.$", s):
        return f"{m.group(1)}: LED has unconnected pins."
    if m := re.match(r"^(.+) está ligado ao (\S+) sem resistência em série\.$", s):
        return f"{m.group(1)} is connected to {m.group(2)} without a series resistor."
    if m := re.match(r"^(.+) \(LED de alimentação\) não acende: passam só (.+)\.$", s):
        return f"{m.group(1)} (power LED) does not light up: only {_num_en(m.group(2))} flows."
    if m := re.match(r"^(.+) fica sempre ligado, qualquer que seja o nível do (\S+)\.$", s):
        return f"{m.group(1)} stays always on regardless of {m.group(2)}."
    if m := re.match(r"^(.+) nunca acende: nada na placa lhe dá corrente \(passam no máximo (.+)\)\.$", s):
        return f"{m.group(1)} never lights up: nothing on the board supplies current (max {_num_en(m.group(2))})."
    if m := re.match(r"^(.+) nunca fecha: a bobina chega no máximo a (.+)\.$", s):
        return f"{m.group(1)} never closes: coil voltage reaches at most {_num_en(m.group(2))}."
    if m := re.match(r"^(.+) está ao contrário: o cátodo fica do lado da alimentação e o ânodo do lado da massa; nunca acende\.$", s):
        return f"{m.group(1)} is reversed: cathode faces the supply and anode faces ground; it never lights up."

    # Temperatura / monitores / alimentação / tolerâncias
    if m := re.match(r"^(.+): chega a ([0-9,]+) °C, perto do máximo \(([0-9,]+) °C\)(.*)\.$", s):
        ctx = m.group(4).replace(" (com todas as saídas ligadas)", " (with all outputs on)")
        return f"{m.group(1)}: reaches {_num_en(m.group(2))} °C, close to max ({_num_en(m.group(3))} °C){ctx}."
    if m := re.match(r"^Sobretensão: (.+) tem ([0-9,]+) V no (.+), com máximo absoluto de ([0-9,]+) V; na placa real fica destruído\.$", s):
        return f"Overvoltage: {m.group(1)} has {_num_en(m.group(2))} V on {m.group(3)}, absolute max {_num_en(m.group(4))} V; it will be damaged on the real board."
    if m := re.match(r"^Não encontrei a fonte da placa: suponho ([0-9,]+ V) em ([^ ]+) \(pelo nome da net\),(.*)$", s):
        return f"Board power supply not found: assuming {_num_en(m.group(1))} on {m.group(2)} (from net name),{_num_en(m.group(3))}"
    if m := re.match(r"^O (\S+) dá ([0-9,]+ V) em (\S+), e o nome da net diz ([0-9,]+ V): confirma (.+)\.$", s):
        return f"{m.group(1)} outputs {_num_en(m.group(2))} on {m.group(3)}, but the net name says {_num_en(m.group(4))}: check {m.group(5)}."
    if m := re.match(r"^O EN do (\S+) não tem pull-up: a datasheet manda não o deixar solto, e o chip pode não arrancar(.*)$", s):
        return f"EN on {m.group(1)} has no pull-up: the datasheet advises against leaving it floating, and the chip may fail to boot{m.group(2)}"
    if m := re.match(r"^O EN do (\S+) está solto e a ficha dele não diz o que isso faz: suponho-o ligado\.$", s):
        return f"EN on {m.group(1)} is floating and its entry does not specify behavior: assuming enabled."
    if m := re.match(r"^Tolerâncias: o (.+)$", s):
        return f"Tolerances: {_num_en(m.group(1))}"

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
        if p == "flutuante":
            continue
        p = _TEXTOS_PERIF.get(p, p)
        if m := re.match(r"^lê (.+)$", p):
            p = f"reads {m.group(1)}"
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
    if "serie" in novo and isinstance(novo["serie"], list):
        novo["serie"] = [texto_mensagem(l) for l in novo["serie"]]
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


_PAPEIS_FW = {
    "saída": "output",
    "entrada": "input",
    "interrupção": "interrupt",
    "analógica": "analog",
    "TX do CAN": "CAN TX",
    "RX do CAN": "CAN RX",
    "periférico": "peripheral",
    "TX da porta série": "Serial TX",
    "RX da porta série": "Serial RX",
}

_PROVA_FW = {
    "Alimentação do chip": "Chip power",
    "EN a 1, fora de reset": "EN high, out of reset",
    "Pinos de arranque": "Strapping pins",
    "Firmware": "Firmware",
}

_PROVA_VAL_FW = {
    "sem tensão": "no voltage",
    "ver os avisos": "see warnings",
    "no nível certo": "at the right level",
    "não está a correr": "not running",
}


def _fw_texto(s: str) -> str:
    if not s:
        return s
    if s in _PROVA_VAL_FW:
        return _PROVA_VAL_FW[s]
    exatas = {
        "Esta placa não tem MCU": "This board has no MCU",
        "Não há firmware: a simulação corre só o circuito.": "No firmware: simulation runs the circuit only.",
        "O firmware ainda não corre": "Firmware is not running yet",
        "Carrega em Simular placa para o arrancar.": "Click Simulate board to start it.",
        "Carrega em Simular placa para o compilar e arrancar.": "Click Simulate board to build and start it.",
        "A simulação parou": "Simulation stopped",
        "Carrega em Simular placa para arrancar outra vez.": "Click Simulate board to start it again.",
        "Os pinos dele põem-se à mão em Periféricos: 0, 1 ou solto.": "Its pins can be set manually in Peripherals: 0, 1, or floating.",
        "ainda não se escreve na porta série de um STM32": "writing to an STM32 serial port is not supported yet",
        "o firmware não está a correr": "firmware is not running",
    }
    if s in exatas:
        return exatas[s]
    if m := re.match(r"^O (.+) está sem firmware$", s):
        return f"{m.group(1)} has no firmware"
    if m := re.match(r"^O (.+) está parado$", s):
        return f"{m.group(1)} is stopped"
    if m := re.match(r"^O (.+) está a correr$", s):
        return f"{m.group(1)} is running"
    if m := re.match(r"^a correr há (\d+) s$", s):
        return f"running for {m.group(1)} s"
    if m := re.match(r"^([0-9,]+ V), mínimo ([0-9,]+ V)$", s):
        return f"{_num_en(m.group(1))}, min {_num_en(m.group(2))}"
    if m := re.match(r"^([0-9,]+ V), arranca acima de ([0-9,]+ V)$", s):
        return f"{_num_en(m.group(1))}, boots above {_num_en(m.group(2))}"
    if m := re.match(r"^(.+), (\d+) ficheiro\(s\) de código$", s):
        return f"{m.group(1)}, {m.group(2)} source file(s)"
    return s.replace("Para o correr, escolhe o .hex ou o .elf que compilaste.", "To run it, select the compiled .hex or .elf file.")


def estado_firmware(res: dict | None) -> dict | None:
    """Traduz o payload de `POST /firmware` quando o idioma é inglês."""
    if not _en() or not isinstance(res, dict):
        return res
    novo = {**res}
    for k in ("titulo", "motivo", "fonte", "serie"):
        if novo.get(k):
            novo[k] = _fw_texto(novo[k])
    if isinstance(novo.get("provas"), list):
        novo["provas"] = [
            {**p, "nome": _PROVA_FW.get(p.get("nome", ""), p.get("nome", "")), "valor": _fw_texto(p.get("valor", ""))}
            for p in novo["provas"]
        ]
    if isinstance(novo.get("pinos"), list):
        novo["pinos"] = [
            {
                **p,
                "codigo": [_PAPEIS_FW.get(c, c) for c in p.get("codigo", [])],
                "na_placa": [
                    {**x, "texto": texto_periferico(x.get("texto", ""))}
                    for x in p.get("na_placa", [])
                ],
            }
            for p in novo["pinos"]
        ]
    return novo


def texto_erro(msg: str) -> str:
    """Traduz mensagens de erro e notas curtas do servidor/instrumentos quando o idioma é inglês."""
    if not msg or not _en():
        return msg
    s = str(msg).strip()
    exatas = {
        "sem placa": "no board",
        "sem placa para medir": "no board to measure",
        "sem simulação": "no simulation",
        "sem o cobre da placa": "no PCB copper data",
        "nao encontrado": "not found",
        "externos tem de ser uma lista de periféricos": "externos must be a list of peripherals",
        "Falta dizer onde está a ponta.": "Specify where the probe is placed.",
        "A placa não tem massa (GND) para a ponta preta.": "The board has no ground (GND) for the black probe.",
        "Não conduz no sentido da ponta vermelha para a preta.": "Does not conduct from the red probe to the black probe.",
        "Queda de tensão com 1 mA, placa sem energia.": "Voltage drop at 1 mA, board unpowered.",
        "Sem solução DC da placa.": "No DC solution for the board.",
        "Sem placa para pôr a ponta.": "No board to probe.",
    }
    if s in exatas:
        return exatas[s]
    if m := re.match(r"^O (.+) não tem o pino (.+) no esquemático \(um pad só de fixação não se mede\)\.$", s):
        return f"{m.group(1)} has no pin {m.group(2)} in the schematic (mounting pads cannot be measured)."
    if m := re.match(r"^O pino (.+) não está ligado a nada no cobre\.$", s):
        return f"Pin {m.group(1)} is not connected to any copper."
    if m := re.match(r"^Não encontro «(.+)» na placa \(usa REF\.pino, ex\.: R1\.1, ou o nome de uma net\)\.$", s):
        return f"Cannot find “{m.group(1)}” on the board (use REF.pin, e.g. R1.1, or a net name)."
    if m := re.match(r"^A net (.+) está flutuante \(não liga a nenhuma alimentação nem a um pino com nível\)\.$", s):
        return f"Net {m.group(1)} is floating (not connected to any supply or driven pin)."
    if m := re.match(r"^Não há nenhuma peça (.+) na placa\.$", s):
        return f"There is no part {m.group(1)} on the board."
    if m := re.match(r"^O (.+) não entra na simulação elétrica \(sem ficha ou sem modelo de corrente\)\.$", s):
        return f"{m.group(1)} is excluded from electrical simulation (no entry or current model)."
    if m := re.match(r"^Modo desconhecido: (.+) \(usa (.+)\)\.$", s):
        return f"Unknown mode: {m.group(1)} (use {m.group(2)})."
    if m := re.match(r"^(.+) é a massa \(a referência do osciloscópio\)\.$", s):
        return f"{m.group(1)} is ground (oscilloscope reference)."
    if m := re.match(r"^Na net (.+) não há nenhum GPIO e o osciloscópio analógico não está disponível(.*)$", s):
        return f"Net {m.group(1)} has no GPIO and the analog oscilloscope is not available{m.group(2)}"
    return texto_mensagem(s)


def medida(m: dict) -> dict:
    """Traduz a nota devolvida por `/medir` quando o idioma é inglês."""
    if not _en() or not isinstance(m, dict):
        return m
    if m.get("nota"):
        return {**m, "nota": texto_erro(m["nota"])}
    return m


def energia(res: dict | None) -> dict | None:
    """Traduz os avisos devolvidos por `/energia` quando o idioma é inglês."""
    if not _en() or not isinstance(res, dict):
        return res
    if isinstance(res.get("avisos"), list):
        return {**res, "avisos": [texto_mensagem(a) for a in res["avisos"]]}
    return res
