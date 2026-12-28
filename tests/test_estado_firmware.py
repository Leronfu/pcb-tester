"""O estado do MCU para a aba Firmware (estado_firmware.py), o reiniciar e a escrita na porta série."""

import json
import urllib.error
import urllib.request

import pytest
from placas import BOTAO, ESP, LDO, LED, J, R, ambiente, simulacao

from pcbsim import estado_firmware, qemu, server

CODIGO = """
#define LED 2
void setup() { pinMode(LED, OUTPUT); pinMode(27, OUTPUT); pinMode(4, INPUT); }
void loop() { digitalWrite(LED, digitalRead(4)); digitalWrite(27, HIGH); }
"""


def _placa(tmp_path):
    return ambiente(tmp_path, J("J1", "+5V"), LDO("U2"), ESP({2: "A", 4: "BT", 16: "LIVRE"}), R("R9", "10k", "+3V3", "EN"),
                    R("R1", "330", "A", "B"), LED("D1", "B", "GND"), R("R2", "10k", "+3V3", "BT"), BOTAO("SW1", "BT", "GND"),
                    R("R3", "10k", "LIVRE", "GND"))


@pytest.fixture
def sim(tmp_path):
    s = simulacao(_placa(tmp_path))
    s.passo_energia(0)
    return s


@pytest.fixture
def pasta(tmp_path):
    (tmp_path / "fw").mkdir()
    (tmp_path / "fw" / "main.ino").write_text(CODIGO, encoding="utf-8")
    return tmp_path / "fw"


def _a_correr(sim):
    """Faz de conta que há firmware: o que se manda ao chip fica em `mandado`."""
    mandado = []
    sim.sem_firmware = False
    sim.runner.start()
    sim.runner.send_serial = mandado.append
    sim.runner.reset = lambda: mandado.append("reset")
    return mandado


def _pinos(d):
    return {p["gpio"]: p for p in d["pinos"]}


def test_pinos_com_o_codigo_e_a_placa(sim, pasta):
    sim._entrada("U1.GPIO2", "1")
    d = estado_firmware.calcular(sim, pasta)
    p = _pinos(d)
    assert set(p) == {2, 4, 16, 27}
    assert p[2]["codigo"] == ["saída"] and p[2]["nivel"] == "1" and p[2]["tensao"] == pytest.approx(3.2, abs=0.15)
    assert p[2]["na_placa"][0] == {"ref": "D1", "texto": "D1 aceso"} and p[2]["arranque"] is False
    assert p[4]["codigo"] == ["entrada"] and p[4]["nivel"] == "1" and not p[4]["saida"]  # o pull-up da placa
    assert p[16]["codigo"] == [] and p[16]["ligado"]  # está na placa, o código não o usa
    assert not p[27]["ligado"]  # o código usa-o, na placa não liga a nada
    assert d["estado"] == "sem_firmware" and d["com_codigo"] and "main.ino:" in p[2]["onde"][0]
    assert _pinos(estado_firmware.calcular(sim))[2]["codigo"] == []  # sem a pasta do código


def test_o_botao_da_placa_muda_o_nivel(sim, pasta):
    sim._entrada("SW1", True)
    assert _pinos(estado_firmware.calcular(sim, pasta))[4]["nivel"] == "0"


def test_porque_corre_e_porque_para(sim):
    _a_correr(sim)
    d = estado_firmware.calcular(sim)
    assert d["estado"] == "a_correr" and d["reiniciar"] and d["serie"] == "" and all(p["ok"] for p in d["provas"])
    assert [p["nome"] for p in d["provas"]] == ["Alimentação do chip", "EN a 1, fora de reset", "Pinos de arranque", "Firmware"]
    sim._brownout, sim._motivo_reset = True, "sem tensão na alimentação."
    d = estado_firmware.calcular(sim)
    assert d["estado"] == "parado" and "sem tensão" in d["motivo"] and not d["provas"][-1]["ok"] and not d["reiniciar"]


def test_sem_mcu(tmp_path):
    d = estado_firmware.calcular(simulacao(ambiente(tmp_path, J("J1", "+5V"), R("R1", "1k", "+5V", "A"), LED("D1", "A", "GND"))))
    assert d["estado"] == "sem_mcu" and d["pinos"] == []


def test_reiniciar_e_escrever(sim):
    assert sim.reiniciar() and sim.escrever_serie("ola")  # sem firmware: diz porque não
    mandado = _a_correr(sim)
    sim._ciclo_thread = __import__("threading").current_thread()
    assert sim.escrever_serie("olá") == "" and sim.reiniciar() == ""
    assert mandado == ["olá\n".encode(), "reset"]
    sim._brownout = True
    assert "parado" in sim.reiniciar()


def test_escreve_na_porta_por_onde_o_firmware_falou():
    class Porta(list):
        sendall = list.append

    r = qemu.QemuRunner("x.bin", familia="esp32s3", qemu="/bin/true")
    r.usb, r._sock, r._usb_sock = True, Porta(), Porta()
    r.send_serial(b"a")
    r._linha(True, b"menu USB")
    r.send_serial(b"b")
    r._linha(False, b"menu UART0")
    r.send_serial(b"c")
    assert (r._sock, r._usb_sock) == ([b"a", b"c"], [b"b"])
    r._sock = r._usb_sock = None


def test_servidor(sim):
    httpd = server.serve(sim)

    def pedir(corpo):
        pedido = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/firmware", json.dumps(corpo).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(pedido) as r:
                return r.status, json.load(r)
        except urllib.error.HTTPError as e:
            return e.code, json.load(e)
    try:
        assert pedir({})[1]["mcu"] == "U1"
        assert pedir({"linha": "ola"}) == (409, {"erro": "não há firmware a correr"})
        assert pedir({"reiniciar": True})[0] == 409
    finally:
        httpd.shutdown()
