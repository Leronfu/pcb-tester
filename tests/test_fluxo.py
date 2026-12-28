"""Fluxo de potência (fluxo.py): o que entra na placa e por onde sai, para a aba Energia."""

from __future__ import annotations

import json
import urllib.request

import pytest
from placas import ESP, LDO, LED, NPN, RELE, J, R, ambiente, simulacao

from pcbsim import fluxo, server


def _placa(tmp_path):
    """5 V num conector, LDO para o ESP32, um LED num pino e um relé com transístor noutro."""
    return ambiente(tmp_path, J("J1", "+5V"), LDO("U2"), ESP({2: "LED_N", 4: "BASE_N"}), R("R9", "10k", "+3V3", "EN"),
                    R("R1", "330", "LED_N", "LED_A"), LED("D1", "LED_A", "GND"),
                    R("R2", "1k", "BASE_N", "B"), NPN("Q1", "BC817", "COL", "B", "GND"),
                    RELE("K1", "+5V", "COL", "COM", "NO"))


def _agora(amb, niveis):
    est = amb.energia.passo(niveis)
    sol = amb.dc.resolver(niveis, est.tensoes, est)
    est = amb.energia.passo(niveis, circuito=amb.dc.consumo(sol))
    return est, amb.dc.resolver(niveis, est.tensoes, est)


def _por_nome(f):
    return {n["nome"]: n for n in f["nos"]}


def _fecha(f):
    """Em cada rail, o que entra é o que sai (a menos do que o modelo arredonda)."""
    for rail in f["rails"]:
        entra = sum(n["p_w"] - n.get("perda_w", 0.0) for n in f["nos"] if n["para"] == rail)
        sai = sum(n["p_w"] for n in f["nos"] if n["de"] == rail)
        assert sai == pytest.approx(entra, abs=max(0.03 * f["entra_w"], 0.002)), rail


def test_cada_peca_no_seu_rail(tmp_path):
    amb = _placa(tmp_path)
    f = fluxo.calcular(amb, *_agora(amb, {2: "1", 4: "1"}))
    nos = _por_nome(f)
    assert nos["J1"]["de"] is None and nos["J1"]["para"] == "+5V" and nos["J1"]["p_w"] == pytest.approx(f["entra_w"])
    assert nos["U2"]["tipo"] == "regulador" and (nos["U2"]["de"], nos["U2"]["para"]) == ("+5V", "+3V3")
    assert nos["U1"]["tipo"] == "mcu" and nos["U1"]["de"] == "+3V3"
    rele = next(n for n in f["nos"] if "K1" in n["refs"])
    assert rele["de"] == "+5V" and "Q1" in rele["refs"]  # o transístor da bobina é do grupo do relé
    led = next(n for n in f["nos"] if "D1" in n["refs"])
    assert led["de"] == "+3V3" and "U1" not in led["refs"]  # vem do pino do MCU, mas não é o MCU
    _fecha(f)


def test_pecas_desligadas_dizem_o_que_gastariam(tmp_path):
    amb = _placa(tmp_path)
    maximo = fluxo.tudo_ligado(amb)
    f = fluxo.calcular(amb, *_agora(amb, {2: "0", 4: "0"}), maximo)
    k1 = next(n for n in f["nos"] if "K1" in n["refs"])
    assert k1["tipo"] == "desligada" and k1["p_w"] < 0.001 and k1["p_max_w"] > 0.3
    _fecha(f)
    tudo = fluxo.calcular(amb, *maximo)
    assert tudo["entra_w"] > f["entra_w"] + 0.3
    assert not [n for n in tudo["nos"] if n["tipo"] == "desligada"]
    _fecha(tudo)


def test_tudo_ligado_nao_mexe_na_placa(tmp_path):
    amb = _placa(tmp_path)
    abertas, reles = set(amb.energia.abertas), dict(amb.dc.reles)
    _, sol = fluxo.tudo_ligado(amb)
    assert sol.reles["K1"] and amb.dc.reles == reles and amb.energia.abertas == abertas


def test_placa_sem_mcu(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+5V"), R("R1", "1k", "+5V", "A"), LED("D1", "A", "GND"))
    f = fluxo.calcular(amb, *_agora(amb, {}))
    assert f["mcu"] is None and {r for n in f["nos"] for r in n["refs"]} == {"J1", "R1", "D1"}
    _fecha(f)


def test_pedido_da_janela(tmp_path):
    sim = simulacao(_placa(tmp_path))
    sim.passo_energia(0)
    httpd = server.serve(sim, port=0)

    def pedir(corpo):
        req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_address[1]}/energia", json.dumps(corpo).encode(),
                                     {"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.load(r)

    try:
        agora, tudo = pedir({}), pedir({"tudo": True})
    finally:
        httpd.shutdown()
    assert agora["mcu"] == "U1" and tudo["entra_w"] > agora["entra_w"] > 0


def test_temperaturas_com_tudo_ligado(tmp_path):
    sim = simulacao(_placa(tmp_path))
    sim.passo_energia(0)
    agora, tudo = sim.temperaturas(25.0), sim.temperaturas(25.0, tudo=True)
    assert tudo["K1"]["p_w"] > 0.3 and "K1" not in agora  # com o pino solto, a bobina não gasta
