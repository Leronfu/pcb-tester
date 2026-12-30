"""O que o MCU está a fazer agora, para a aba Firmware da janela: se corre (e porque é que não), e cada pino
com o que o código faz com ele, o nível, a tensão no cobre e o que lá está ligado na placa.

O que o código faz lê-se com o `pinos_firmware.py` (sem compilar); o resto é o estado da `Simulacao`.
"""

from __future__ import annotations

from pathlib import Path

from . import pinos_firmware
from .board import nome_familia, nome_gpio
from .dc import _STRAPPING, _natural

PAPEIS = {"saida": "saída", "pwm": "PWM", "entrada": "entrada", "interrupcao": "interrupção", "analogico": "analógica",
          "i2c_sda": "SDA", "i2c_scl": "SCL", "uart_tx": "TX", "uart_rx": "RX", "can_tx": "TX do CAN", "can_rx": "RX do CAN",
          "spi_sck": "SCK", "spi_miso": "MISO", "spi_mosi": "MOSI", "spi_cs": "CS", "periferico": "periférico"}
SERIE = {"esp32": {1: "TX da porta série", 3: "RX da porta série"}, "esp32s3": {43: "TX da porta série", 44: "RX da porta série"}}

_lidos: dict[tuple[str, str], tuple[tuple, pinos_firmware.Resultado]] = {}  # (pasta, família) -> (versão dos ficheiros, usos)


def _usos(pasta: Path | None, familia: str) -> pinos_firmware.Resultado | None:
    """Os usos dos GPIOs no código, lidos outra vez só quando um ficheiro muda."""
    if pasta is None or not Path(pasta).is_dir():
        return None
    versao = []
    for f in pinos_firmware._fontes(Path(pasta).resolve()):
        try:
            versao.append((str(f), f.stat().st_mtime_ns))
        except OSError:  # apagado entretanto
            continue
    chave = (str(pasta), familia)
    if chave not in _lidos or _lidos[chave][0] != tuple(versao):
        _lidos[chave] = (tuple(versao), pinos_firmware.analisar(pasta, familia))
    return _lidos[chave][1]


def _v(x: float) -> str:
    return f"{x:.2f} V".replace(".", ",")


def _nivel(sim, g: int, v: float | None, r: float, entrada) -> dict:
    """{"nivel": "0", "1", "pwm" ou None (solto), "saida", "tensao", ...} de um pino com `v` volts na net, vistos por
    `r` ohm. Um pino solto que o circuito não segura fica com o pull do chip ou com o que o painel lhe põe (`entrada`)."""
    from .sim import R_IMPOE_OHM, VIH_FRACAO, VIL_FRACAO

    st = sim.runner.tracker.state
    if not st.solto(g) if hasattr(st, "solto") else st.is_output(g):
        out = {"saida": True, "tensao": v}
        if (o := st.onda(g)) is not None:
            return {**out, "nivel": "pwm", "hz": round(o.hz, 1), "duty": round(o.alto, 4)}
        return {**out, "nivel": str(st.level(g))}
    pull, vdd = getattr(st, "pull", {}).get(g, 0), sim.ambiente.dc.drive.get("v", 3.3)
    if v is None or r > R_IMPOE_OHM:
        nivel = str(entrada.nivel()) if entrada is not None else {1: "1", -1: "0"}.get(pull)
        return {"saida": False, "tensao": None, "nivel": nivel, "pull": pull}
    return {"saida": False, "tensao": v, "nivel": "1" if v >= VIH_FRACAO * vdd else "0" if v <= VIL_FRACAO * vdd else None, "pull": pull}


def _pinos(sim, usos: pinos_firmware.Resultado | None) -> list[dict]:
    from .sim import InputModel

    amb, mcu = sim.ambiente, sim.ambiente.mcu
    dc, st, sol = amb.dc, sim.runner.tracker.state, sim.solucao_dc()
    no_codigo = usos.por_gpio() if usos is not None else {}
    modelos: dict[int, list] = {}
    for m in sim.models:
        if m.p.gpio >= 0 and m.p.tipo != "pino":
            modelos.setdefault(m.p.gpio, []).append(m)
    serie, arranque = SERIE.get(mcu.familia, {}), _STRAPPING.get(mcu.familia, {})
    out = []
    for g in sorted({*mcu.gpio_por_pino.values(), *no_codigo}):
        net = dc.gpio_net.get(g)
        refs = sorted({c.ref for c, _ in dc.nl.members(net)} - {mcu.ref}, key=_natural) if net else []
        if not refs and g not in no_codigo and not st.is_output(g):
            continue
        v = sol.nets.get(net) if sol is not None and net else None
        papeis = list(dict.fromkeys(PAPEIS.get(u.papel, u.papel) for u in no_codigo.get(g, [])))
        na_placa = [{"ref": c["ref"].split(".")[0], "texto": f"{c['ref']} {c['texto']}".strip()} for c in (m.card() for m in modelos.get(g, []))]
        out.append({
            "gpio": g, "nome": nome_gpio(mcu.familia, g), "codigo": papeis or ([serie[g]] if g in serie else []),
            "onde": [f"{u.onde()}: {u.texto}" for u in no_codigo.get(g, [])][:6], "arranque": g in arranque,
            "net": (net or "").lstrip("/"), "na_placa": na_placa[:3],
            "refs": refs[:6], "ligado": bool(net) and bool(refs), "sem_modelo": st.sem_modelo(g),
            **_nivel(sim, g, round(v, 2) + 0.0 if v is not None else None, sol.rth.get(net, float("inf")) if sol is not None else float("inf"),
                     next((m for m in modelos.get(g, []) if isinstance(m, InputModel) and not m.analogico), None)),
        })
    return out


def _provas(sim, corre: bool) -> list[dict]:
    """O que o chip precisa para correr, com o valor de agora."""
    amb, est, out = sim.ambiente, sim.energia, []

    def junta(nome: str, ok: bool, valor: str) -> None:
        out.append({"nome": nome, "ok": ok, "valor": valor})

    if est is not None and est.mcu_v is not None:
        minimo = amb.energia.mcu_v_min
        junta("Alimentação do chip", est.mcu_v >= minimo and not est.brownout and not amb.alimentacao, f"{_v(est.mcu_v)}, mínimo {_v(minimo)}")
    elif amb.alimentacao:
        junta("Alimentação do chip", False, "sem tensão")
    net = sim._net_en()
    if net:
        from .sim import VIH_FRACAO

        cs = sim.cosim
        v = cs.ultimo.get(net) if cs is not None and net in cs.ultimo else None
        if v is None:
            sol = sim.solucao_dc()
            v = sol.nets.get(net) if sol is not None else None
        if v is not None:
            limiar = VIH_FRACAO * amb.dc.drive.get("v", 3.3)
            junta("EN a 1, fora de reset", v >= limiar and not amb.em_reset, f"{_v(v)}, arranca acima de {_v(limiar)}")
    if amb.mcu.familia in _STRAPPING:
        mal = [a for a in amb.avisos if a.tipo == "strapping" and a.gravidade != "info"]
        junta("Pinos de arranque", not mal, "ver os avisos" if mal else "no nível certo")
    junta("Firmware", corre, f"a correr há {sim.tempo():.0f} s" if corre else "não está a correr")
    return out


def calcular(sim, pasta: Path | None = None, imagem: str | Path | None = None) -> dict | None:
    """O estado do MCU da `Simulacao` (ou da `Preparacao`), ou None sem placa. `pasta`: a do código do firmware;
    `imagem`: o firmware já compilado que se usa em vez dela."""
    from .renode import e_stm32
    from .sim import Preparacao

    amb = sim.ambiente
    if getattr(amb, "dc", None) is None:
        return None
    mcu = amb.mcu
    if mcu is None:
        return {"estado": "sem_mcu", "titulo": "Esta placa não tem MCU", "motivo": "Não há firmware: a simulação corre só o circuito.",
                "mcu": None, "pinos": [], "total": 0, "provas": [], "serie": "", "reiniciar": False, "por_resolver": 0}
    chip = nome_familia(mcu.familia)
    parado = sim.mcu_parado()
    corre = sim.runner.running() and not parado and not sim.sem_firmware
    if sim.sem_firmware:
        estado, titulo, motivo = "sem_firmware", f"O {chip} está sem firmware", "Os pinos dele põem-se à mão em Periféricos: 0, 1 ou solto."
        if e_stm32(mcu.familia) and mcu.corre:
            motivo += " Para o correr, escolhe o .hex ou o .elf que compilaste."
    elif isinstance(sim, Preparacao):
        estado, titulo, motivo = "por_arrancar", "O firmware ainda não corre", "Carrega em Simular placa para o arrancar." if imagem else "Carrega em Simular placa para o compilar e arrancar."
    elif parado:
        estado, titulo, motivo = "parado", f"O {chip} está parado", parado
    elif not corre:
        estado, titulo, motivo = "acabou", "A simulação parou", "Carrega em Simular placa para arrancar outra vez."
    else:
        estado, titulo, motivo = "a_correr", f"O {chip} está a correr", ""
    usos = _usos(pasta, mcu.familia)
    return {
        "estado": estado, "titulo": titulo, "motivo": motivo, "mcu": mcu.ref, "chip": chip, "modelo": mcu.modelo,
        "fonte": Path(imagem).name if imagem else f"{Path(pasta).name}/, {usos.ficheiros} ficheiro(s) de código" if usos is not None else "",
        "imagem": Path(imagem).name if imagem else "", "escolher": e_stm32(mcu.familia) and mcu.corre,
        "pinos": _pinos(sim, usos), "total": len(set(mcu.gpio_por_pino.values())), "com_codigo": usos is not None,
        "por_resolver": len(usos.nao_resolvidos) if usos is not None else 0,
        "provas": _provas(sim, corre), "reiniciar": corre,
        "serie": "" if corre and hasattr(sim.runner, "send_serial") else "ainda não se escreve na porta série de um STM32" if corre else "o firmware não está a correr",
    }
