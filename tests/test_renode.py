"""STM32 no Renode (renode.py): monitor, leitura dos GPIO, entradas e o MCU na placa.

Os testes com o Renode a sério só correm com PCBSIM_RENODE_ELF=<firmware.elf> (o blink do
scripts/teste-renode, PD12 a mudar a cada 250 ms) e o Renode instalado."""

import os
import socket
import threading
import time
from pathlib import Path

import pytest

from pcbsim import board, renode
from pcbsim.netlist import Component, Netlist, Pin
from pcbsim.qemu import QemuError
from placas import J, LED, R, ambiente, mensagens, peca


class _RenodeFalso:
    """Monitor do Renode a fingir: memória dos GPIO, RunFor, OnGPIO e UART."""

    def __init__(self, uarts=("usart2",)):
        self.mem: dict[int, int] = {}
        self.ongpio: list[tuple[str, int, bool]] = []
        self.cmds: list[str] = []
        self.runfor = 0
        self.uarts = uarts
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.porto = self.srv.getsockname()[1]
        threading.Thread(target=self._servir, daemon=True).start()

    def _resp(self, c: str) -> str:
        self.cmds.append(c)
        p = c.split()
        if c.startswith("sysbus ReadDoubleWord"):
            return f"0x{self.mem.get(int(p[2], 16), 0):08X}"
        if c.startswith("emulation RunFor"):
            self.runfor += 1
            return ""
        if "OnGPIO" in c:
            self.ongpio.append((p[0].split(".")[1][-1], int(p[2]), p[3] == "true"))
            return ""
        if "CreateFileBackend" in c:
            nome = p[0].split(".")[1]
            return "" if nome in self.uarts else f"Could not find peripheral sysbus.{nome}"
        return ""

    def _servir(self):
        s, _ = self.srv.accept()
        s.sendall(b"Renode, version 1.17.1\n\x1b[1m(monitor) \x1b[0m")
        buf = b""
        while True:
            d = s.recv(4096)
            if not d:
                return
            buf += d
            while b"\n" in buf:
                linha, buf = buf.split(b"\n", 1)
                c = linha.decode().strip()
                if c == "quit":
                    return
                r = self._resp(c)
                s.sendall(c.encode() + b"\r\n" + (r.encode() + b"\r\n" if r else b"") + b"(machine-0) ")


class _Proc:
    def poll(self):
        return None

    def wait(self, timeout=None):
        return 0


def _runner(falso, gpios, familia="stm32f4", mudancas=None):
    r = renode.RenodeRunner("/x.elf", familia, gpios, renode=["renode"],
                            on_gpio=(lambda st, g, n: mudancas.append((g, n))) if mudancas is not None else None)
    r.proc = _Proc()
    r.mon = renode.Monitor(falso.porto)
    return r


def test_nomes_dos_pinos_e_familias():
    assert board.stm32_gpio("PA0") == 0 and board.stm32_gpio("PC13") == 45 and board.stm32_gpio("PB12/SPI2_NSS") == 28
    assert board.stm32_gpio("VDD") is None and board.stm32_gpio("PA16") is None
    assert board.nome_gpio("stm32f4", 45) == "PC13" and board.nome_gpio("esp32", 2) == "GPIO2"
    assert renode._ns(0.001) == "00:00:00.0010000" and renode._ns(3725.5) == "01:02:05.5000000"
    u = Component("U1", "STM32F407VGTx", "MCU_ST_STM32F4:STM32F407VGTx",
                  pins={"1": Pin("1", "PE2", "/A"), "2": Pin("2", "PC13", "/LED"), "3": Pin("3", "VDD", "+3V3")})
    nl = Netlist({"U1": u})
    mcu = board.find_mcu(nl)
    assert mcu.familia == "stm32f4" and mcu.gpio_por_pino == {"1": 66, "2": 45}
    dois = Netlist({"U1": Component("U1", "STM32WL55JC", "MCU_ST_STM32WL:STM32WL55JCIx")})
    assert board.find_mcu(dois) is None and "dois núcleos" in board._outro_mcu(dois)[1]
    h7 = Netlist({"U1": Component("U1", "STM32H747XIH6", "MCU_ST_STM32H7:STM32H747XIHx", pins={"1": Pin("1", "PB0", "/LD1")})})
    assert board.find_mcu(h7).familia == "stm32h745" and board.nome_familia("stm32h745") == "STM32H745/H747"
    assert board.find_mcu(Netlist({"U1": Component("U1", "STM32L476RGTx", "")})) is None


def test_saidas_pelos_registos_e_entradas_por_ongpio():
    falso = _RenodeFalso()
    mudancas = []
    r = _runner(falso, [45, 3, 5], mudancas=mudancas)  # PC13, PA3, PA5
    try:
        r.niveis_iniciais = {3: 1}
        r._configurar()
        assert r.uarts == ["usart2"]
        # O F4 leva o ADC: uma .repl gerada por cima do stm32f4.repl do Renode
        assert f"machine LoadPlatformDescription @{r._dir / 'com-adc.repl'}" in falso.cmds
        assert "sysbus.nvic Frequency 168000000" in falso.cmds
        assert ("A", 3, True) in falso.ongpio
        # O firmware põe o PC13 e o PA5 em saída (MODER = 01) e o PC13 a 1.
        falso.mem[0x40020800] = 1 << 26  # GPIOC MODER: pino 13
        falso.mem[0x40020814] = 1 << 13  # GPIOC ODR
        falso.mem[0x40020000] = (1 << 10) | (2 << 4)  # GPIOA: PA5 saída, PA2 alternativa (UART)
        falso.mem[0x4002000C] = 1 << 2  # GPIOA PUPDR: PA1 com pull-up
        assert r.avancar() and falso.runfor == 1 and r.t_virtual == pytest.approx(0.001)
        st = r.tracker.state
        assert st.is_output(45) and st.level(45) == 1 and st.is_output(5) and st.level(5) == 0 and not st.is_output(2)
        assert (45, 1) in mudancas and (5, 0) in mudancas
        assert ("A", 1, True) in falso.ongpio  # a entrada solta segue o pull-up do firmware
        mudancas.clear()
        falso.mem[0x40020814] = 0
        r.avancar()
        assert mudancas == [(45, 0)]
        r.set_inputs({3: 0, 1: 0})  # o circuito impõe-se ao pull-up
        assert ("A", 3, False) in falso.ongpio and ("A", 1, False) in falso.ongpio
        n = len(falso.ongpio)
        r.set_inputs({3: 0, 1: 0})
        assert len(falso.ongpio) == n  # sem mudanças, nada se manda
        r.hold_reset()
        assert r.em_reset and not st.is_output(45)
        r.reset()
        assert not r.em_reset and "machine Reset" in falso.cmds
    finally:
        r.stop()


def test_f1_tem_outros_registos():
    falso = _RenodeFalso(uarts=())
    r = _runner(falso, [13 + 32], familia="stm32f1")  # PC13 (Blue Pill)
    try:
        r._configurar()
        assert any("stm32f103.repl" in c for c in falso.cmds) and r.uarts == []
        base = 0x40010800 + 2 * 0x400
        falso.mem[base + 4] = 0b0010 << ((13 - 8) * 4)  # CRH: MODE = 10 (2 MHz), CNF = 00 (saída)
        falso.mem[base + 0xC] = 1 << 13
        r.avancar()
        assert r.tracker.state.is_output(45) and r.tracker.state.level(45) == 1
        falso.mem[base + 4] = 0b1010 << ((13 - 8) * 4)  # CNF1 = 1: função alternativa, não é GPIO
        r.avancar()
        assert not r.tracker.state.is_output(45)
    finally:
        r.stop()


def test_adc_do_f4(tmp_path):
    """F4: o STM32_ADC entra na plataforma e as tensões chegam aos canais do ADC1."""
    from pcbsim import qemu
    from pcbsim.sim import Simulacao

    assert renode.adc_gpio("stm32f4")[:3] == (0, 1, 2) and 17 in renode.adc_gpio("stm32f4") and 37 in renode.adc_gpio("stm32f4")
    assert qemu.adc_gpio("stm32f4") == (renode.adc_gpio("stm32f4"), ()) and qemu.adc_gpio("stm32f1") == ((), ())
    falso = _RenodeFalso()
    r = _runner(falso, [3, 33])  # PA3 (IN3) e PC1 (IN11)
    try:
        assert r.adc
        r.adc_inicial = {3: 1.65}
        r._configurar()
        repl = r._dir / "com-adc.repl"
        assert 'using "platforms/cpus/stm32f4.repl"' in repl.read_text() and "Analog.STM32_ADC @ sysbus 0x40012000" in repl.read_text()
        assert f"machine LoadPlatformDescription @{repl}" in falso.cmds
        assert "sysbus.adc1 FeedSample 2048 3 -1" in falso.cmds  # 1,65 V / 3,3 V · 4095
        n = len(falso.cmds)
        assert r.set_adc({3: 1.65, 33: 5.0, 20: 1.0})  # PB4 não tem ADC; 5 V satura em 4095
        assert falso.cmds[n:] == ["sysbus.adc1 FeedSample 4095 11 -1"]
    finally:
        r.stop()
    assert not _runner(_RenodeFalso(uarts=()), [45], familia="stm32f1").adc
    # Nomes dos pinos para a janela
    sim = type("S", (), {"ambiente": type("A", (), {"mcu": board.Mcu("U1", "stm32f4", "STM32F407", {"1": 45, "2": 3})})()})()
    assert Simulacao._nomes_gpio(sim) == {"3": "PA3", "45": "PC13"}


def test_dois_nucleos_carrega_o_m4(tmp_path):
    """H745/H747: com um cm4.elf ao lado do ELF do M7, a plataforma ganha o Cortex-M4."""
    m7, m4 = tmp_path / "cm7.elf", tmp_path / renode.ELF_M4
    m7.write_bytes(b"x")
    m4.write_bytes(b"y")
    falso = _RenodeFalso(uarts=("usart1",))
    r = renode.RenodeRunner(m7, "stm32h745", [16], renode=["renode"])  # PB0
    r.proc, r.mon = _Proc(), renode.Monitor(falso.porto)
    try:
        assert r.elf_m4 == m4
        r._configurar()
        repl = r._dir / "dois-nucleos.repl"
        texto = repl.read_text()
        assert 'using "platforms/cpus/stm32h747.repl"' in texto and 'cpuType: "cortex-m4"' in texto and "cpu: cpu2" in texto
        assert f"machine LoadPlatformDescription @{repl}" in falso.cmds
        i = falso.cmds.index(f"sysbus LoadELF @{m4} false cpu2")
        assert falso.cmds.index(f"sysbus LoadELF @{m7}") < i
        assert "cpu2 VectorTableOffset 0x8100000" in falso.cmds and "sysbus.nvic2 Frequency 240000000" in falso.cmds
        falso.mem[0x58020400] = 1  # GPIOB MODER: PB0 saída
        falso.mem[0x58020414] = 1
        r.avancar()
        assert r.tracker.state.level(16) == 1
    finally:
        r.stop()
    m4.unlink()
    so_m7 = renode.RenodeRunner(m7, "stm32h745", [16], renode=["renode"])
    assert so_m7.elf_m4 is None and so_m7.plataforma.endswith("stm32h747.repl")


def test_envs_por_nucleo(tmp_path):
    from pcbsim import firmware

    (tmp_path / "platformio.ini").write_text("[env:h745_CM7]\n[env:h745_CM4]\n")
    assert firmware.envs_por_nucleo(tmp_path) == ("h745_CM7", "h745_CM4")
    (tmp_path / "platformio.ini").write_text("[env:cm4]\n[env:principal]\n")
    assert firmware.envs_por_nucleo(tmp_path) == ("principal", "cm4")
    assert firmware.envs_por_nucleo(tmp_path, "outro") == ("outro", "cm4")
    (tmp_path / "platformio.ini").write_text("[env:nucleo_h745zi_q]\n")
    assert firmware.envs_por_nucleo(tmp_path) == ("nucleo_h745zi_q", None)


_ELF = os.environ.get("PCBSIM_RENODE_ELF")


@pytest.mark.skipif(not _ELF or renode.encontrar() is None, reason="sem PCBSIM_RENODE_ELF ou sem o Renode")
def test_blink_no_renode_a_serio():
    mud = []
    r = renode.RenodeRunner(_ELF, "stm32f4", [3 * 16 + 12], on_gpio=lambda st, g, n: mud.append((r.t_virtual, g, n)))
    r.start()
    try:
        for _ in range(1100):
            assert r.avancar()
        subidas = [t for t, g, n in mud if g == 60 and n == 1]
        assert len(subidas) >= 2 and subidas[1] - subidas[0] == pytest.approx(0.5, abs=0.01)
    finally:
        r.stop()


@pytest.mark.skipif(not _ELF or renode.encontrar() is None, reason="sem PCBSIM_RENODE_ELF ou sem o Renode")
def test_adc_do_stm32f4_no_renode_a_serio():
    """A tensão posta no PA3 sai no registo DR do ADC1, numa conversão feita pelos registos."""
    r = renode.RenodeRunner(_ELF, "stm32f4", [3])
    r.adc_inicial = {3: 1.65}
    r.start()
    try:
        def converter():
            for reg, valor in ((0x34, 3), (0x2C, 0), (0x08, 1), (0x08, 1 | 1 << 30)):  # SQR3, SQR1, ADON, SWSTART
                r.mon.cmd(f"sysbus WriteDoubleWord {0x40012000 + reg:#x} {valor:#x}")
            r.mon.cmd('emulation RunFor "0.001"')
            return renode._hex(r.mon.cmd("sysbus ReadDoubleWord 0x4001204C"))
        assert converter() == pytest.approx(2048, abs=1)
        r.set_adc({3: 3.3})
        converter()  # a amostra que já estava na fila
        assert converter() == 4095
    finally:
        r.stop()


_H745 = os.environ.get("PCBSIM_RENODE_H745")  # pasta com cm7/firmware.elf e cm4/firmware.elf (scripts/teste-renode-h745)


@pytest.mark.skipif(not _H745 or renode.encontrar() is None, reason="sem PCBSIM_RENODE_H745 ou sem o Renode")
def test_dois_nucleos_no_renode_a_serio():
    """Cada núcleo do H745 corre o seu firmware e pisca o seu LED (PB0 no M7, PE1 no M4)."""
    mud = []
    r = renode.RenodeRunner(f"{_H745}/cm7/firmware.elf", "stm32h745", [16, 4 * 16 + 1], elf_m4=f"{_H745}/cm4/firmware.elf",
                            on_gpio=lambda st, g, n: mud.append((r.t_virtual, g)))
    r.start()
    try:
        for _ in range(1100):
            assert r.avancar()
        for g in (16, 65):
            t = [x for x, gpio in mud if gpio == g and x > 0.1]
            assert len(t) >= 3 and t[1] - t[0] == pytest.approx(0.25, abs=0.01)
    finally:
        r.stop()


# --- STM32G4 e firmware já compilado --------------------------------------------------------------

# scripts/teste-renode-g4/blink.s: HSE de 8 MHz, PLL a 170 MHz, SysTick de 1 ms, o PB5 muda a cada 100 ms.
BLINK_G4 = bytes.fromhex(
    "005000200900000811481249016002689203fcd5104ac2601049016002689201fcd5032282600e4b0e495960052119600d4c4ff48061216064251a68"
    "d203fcd5013dfad1626920214a406261f4e700000010024000010100135500010001010110e000e00f98020000040048"
)


def _hex_intel(dados: bytes, base: int = 0x08000000) -> str:
    linha = lambda b: ":" + (b + bytes([-sum(b) & 0xFF])).hex().upper()  # noqa: E731
    out = [linha(bytes([2, 0, 0, 4]) + (base >> 16).to_bytes(2, "big"))]
    out += [linha(bytes([len(dados[i:i + 16])]) + i.to_bytes(2, "big") + b"\0" + dados[i:i + 16]) for i in range(0, len(dados), 16)]
    return "\n".join([*out, ":00000001FF"]) + "\n"


def test_firmware_ja_compilado(tmp_path):
    f = tmp_path / "placa.hex"
    bom = _hex_intel(BLINK_G4)
    f.write_text(bom)
    assert renode.ver_firmware(f) == "hex"
    (tmp_path / "placa.bin").write_bytes(BLINK_G4)
    assert renode.ver_firmware(tmp_path / "placa.bin") == "bin"
    (tmp_path / "placa.elf").write_bytes(b"\x7fELF....")
    assert renode.ver_firmware(tmp_path / "placa.elf") == "elf"
    linhas = bom.splitlines()
    for texto, porque in (("\n".join(linhas[:-1]), "cortado"), (bom.replace(linhas[2], linhas[2][:-1] + ("0" if linhas[2][-1] != "0" else "1")), "linha 3"),
                          (_hex_intel(BLINK_G4, 0x20000000), "tabela de vetores"), (_hex_intel(b"\xff" * 64), "tabela de vetores")):
        f.write_text(texto)
        with pytest.raises(QemuError, match=porque):
            renode.ver_firmware(f)
    # Um caminho com espaços vai por uma cópia: o monitor do Renode parte-o neles.
    com_espaco = tmp_path / "a minha placa.hex"
    com_espaco.write_text(bom)
    r = renode.RenodeRunner(com_espaco, "stm32g4", [21], renode=["renode"])
    cmd = r._cmd_firmware()
    assert cmd.startswith("sysbus LoadHEX @") and cmd.count(" ") == 2 and Path(cmd.split("@")[1]).read_text() == bom and r._vetores == 0x08000000


def test_g4_relogio_do_rcc_e_adc():
    falso = _RenodeFalso(uarts=("usart1",))
    r = _runner(falso, [21, 0, 4], familia="stm32g4")  # PB5, PA0, PA4
    r.hse_hz = 16_000_000
    try:
        r.adc_inicial = {0: 1.65}
        r._configurar()
        repl = r._dir / "stm32g4.repl"
        assert "HSE = 16000000" in repl.read_text() and f"machine LoadPlatformDescription @{repl}" in falso.cmds
        assert "sysbus.adc1 SetVoltage 1650000 1" in falso.cmds and "sysbus.adc2 SetVoltage 1650000 1" in falso.cmds  # o PA0 vai aos dois
        for o, hz in ((0x3E4, 170_000_000), (0x3E8, 85_000_000), (0x3EC, 170_000_000)):
            falso.mem[renode.RCC_NOSSO + o] = hz
        r.avancar()
        assert r.relogio_hz == 170_000_000 and "sysbus.nvic Frequency 170000000" in falso.cmds
        assert "sysbus.timer2 Frequency 85000000" in falso.cmds and "sysbus.timer16 Frequency 170000000" in falso.cmds
        n = len(falso.cmds)
        r.set_adc({0: 1.65, 4: 1.1})  # o PA4 só existe no ADC2
        assert falso.cmds[n:] == ["sysbus.adc2 SetVoltage 1100000 17"]
        falso.mem[0x48000400], falso.mem[0x48000414] = 1 << 10, 1 << 5
        r.avancar()
        assert r.tracker.state.is_output(21) and r.tracker.state.level(21) == 1
    finally:
        r.stop()


def _placa_g4(tmp_path, valor):
    """STM32G431 com um LED no PB5, um divisor no PA0 e (com `valor`) um cristal no PF0."""
    u = peca("U1", "STM32G431RBT6", "x:STM32G431RBT6", {"1": ("VDD", "+3V3"), "2": ("VSS", "GND"), "3": ("PB5", "LED"), "4": ("PA0", "NTC"), "5": ("PF0", "OSC")})
    y = [peca("Y1", valor, "Device:Crystal", {"1": ("1", "OSC"), "2": ("2", "OSC2")})] if valor else []
    return ambiente(tmp_path, J("J1", "+3V3"), u, *y, R("R1", "330", "LED", "N1"), LED("D1", "N1", "GND"), R("R2", "10k", "+3V3", "NTC"), R("R3", "10k", "NTC", "GND"))


@pytest.mark.parametrize("valor, hz, avisa", [("8MHz", 8_000_000, False), ("16 MHz", 16_000_000, False), ("ABM8", None, True), ("", 0, False)])
def test_cristal_do_g4(tmp_path, valor, hz, avisa):
    amb = _placa_g4(tmp_path, valor)
    assert amb.mcu.familia == "stm32g4" and amb.mcu.corre and renode.hse_da_placa(amb) == hz
    assert any("não diz a frequência" in m for m in mensagens(amb, "aviso")) == avisa


@pytest.mark.skipif(renode.encontrar() is None, reason="sem o Renode")
def test_g4_no_renode_a_serio(tmp_path):
    """Um .hex a correr na placa: o PLL a 170 MHz dá o SysTick certo, o LED pisca e o divisor chega ao ADC."""
    from pcbsim.sim import Simulacao

    f = tmp_path / "blink.hex"
    f.write_text(_hex_intel(BLINK_G4))
    mud = []
    sim = Simulacao(_placa_g4(tmp_path, "8MHz"), f, passo_s=0.001, circuito_spice=False)
    sim.limitar(0.65)
    sim.start()
    ao_mudar = sim.runner.tracker.on_change
    sim.runner.tracker.on_change = lambda st, g, n: (mud.append((sim.runner.t_virtual, g, n)), ao_mudar(st, g, n))
    try:
        fim = time.monotonic() + 60
        while sim.tempo() < 0.649 and time.monotonic() < fim:
            time.sleep(0.05)
        r = sim.runner
        assert r.relogio_hz == 170_000_000 and r._passo_junto and r._adc_enviado[("adc1", 1)] == "sysbus.adc1 SetVoltage 1650000 1"
        t = [x for x, g, _ in mud if g == 21][-5:]
        assert len(t) == 5 and [b - a for a, b in zip(t, t[1:])] == pytest.approx([0.1] * 4, abs=0.0015)
        led = next(c for c in sim.snapshot()["perifericos"] if c["ref"] == "D1")
        assert led["transicoes"] >= 5
    finally:
        sim.stop()
