"""A corrente em cada pista (corrente_cobre.py), para a aba Cobre."""

import json
import urllib.error
import urllib.request

import pytest
from placas import CU_MM, ESP, LDO, LED, J, R, ambiente, com_pcb, pista, r_pista, simulacao

np = pytest.importorskip("numpy")

from pcbsim import quedas, server  # noqa: E402


def _duas(tmp_path):
    """J1 (5 V) → R1 (10 Ω) e R2 (100 Ω) em pistas separadas, com a volta pela mesma pista de massa."""
    return com_pcb(tmp_path, [J("J1", "+5V"), R("R1", "10", "+5V", "GND"), R("R2", "100", "+5V", "GND")],
                   {"J1": {"1": (0, 0), "2": (0, 10)}, "R1": {"1": (51, 0), "2": (51, 10)}, "R2": {"1": (0, 51), "2": (20, 10)}},
                   pista("+5V", 0.5, (0, 0), (51, 0)), pista("+5V", 0.2, (0, 0), (-5, 0), (-5, 51), (0, 51)),
                   pista("GND", 0.5, (0, 10), (20, 10), (51, 10)))


def _corrente(d, net, x, y):
    """A (A) do pedaço de pista desta net que passa mais perto de (x, y)."""
    k = next(i for i, n in enumerate(d["nets"]) if n["net"] == net)
    dist = lambda p: abs((p[0] + p[2]) / 2 - x) + abs((p[1] + p[3]) / 2 - y)  # noqa: E731
    return min((t for t in d["trocos"] if t[0] == k), key=lambda t: dist(t[4]))


def test_corrente_densidade_e_queda(tmp_path):
    d = simulacao(_duas(tmp_path)).cobre()
    assert d["convergiu"] and [n["net"] for n in d["nets"]] == ["+5V", "GND"]
    r1, r2 = _corrente(d, "+5V", 25, 0), _corrente(d, "+5V", -5, 25)
    assert r1[5] == pytest.approx(0.5, rel=0.01) and r2[5] == pytest.approx(0.05, rel=0.01)
    assert r1[1:4] == ["pista", "F.Cu", 0.5] and r1[6] == pytest.approx(0.5 / (0.5 * CU_MM), rel=0.01)
    assert r1[8] == pytest.approx(quedas.aquecimento(0.5, 0.5 * CU_MM, True), rel=0.02)
    assert _corrente(d, "GND", 10, 10)[5] == pytest.approx(0.55, rel=0.01) and _corrente(d, "GND", 35, 10)[5] == pytest.approx(0.5, rel=0.01)
    v5 = d["nets"][0]
    assert v5["i_a"] == pytest.approx(0.55, rel=0.01)
    assert v5["queda_v"] == pytest.approx(0.5 * r_pista(50, 0.5), rel=0.03)  # da ficha ao pino mais longe em tensão


def test_o_que_esta_num_conector_conta(tmp_path):
    """Um interruptor externo a fechar para a massa: a corrente do pull-up passa na pista até ao conector."""
    from pcbsim import projeto_sim

    cfg = projeto_sim.ConfigSim(tmp_path, 
                                externos=[{"id": "F", "tipo": "fonte", "conector": "J1.1", "parametros": {"tensao_v": 3.3}},
                                          {"id": "S", "tipo": "interruptor", "conector": "J2.1", "parametros": {"ativo": "baixo"}}])
    amb = com_pcb(tmp_path, [J("J1", "+3V3"), ESP({4: "SINAL"}, en="+3V3"), R("R1", "1k", "+3V3", "SINAL"), J("J2", "SINAL")],
                  {"J1": {"1": (0, 0), "2": (0, 40)}, "U1": {"1": (30, 40), "2": (30, 0), "3": (32, 0), "10": (50, 20)},
                   "R1": {"1": (40, 0), "2": (40, 20)}, "J2": {"1": (70, 20), "2": (70, 40)}},
                  pista("+3V3", 0.5, (0, 0), (30, 0), (32, 0), (40, 0)), pista("GND", 0.5, (0, 40), (30, 40), (70, 40)),
                  pista("SINAL", 0.2, (40, 20), (50, 20), (70, 20)), cfg=cfg)
    sim = simulacao(amb)
    ref = next(m.p.ref for m in sim.models if m.p.conector == "J2.1")
    assert all(n["net"] != "SINAL" for n in sim.cobre()["nets"])  # aberto: não passa nada
    assert sim._entrada(ref, True)
    d = sim.cobre()
    assert _corrente(d, "SINAL", 60, 20)[5] == pytest.approx(3.3 / 1000, rel=0.05)


def test_sem_pcb_nao_ha_cobre(tmp_path):
    sim = simulacao(ambiente(tmp_path, J("J1", "+5V"), LDO(), ESP({2: "A"}), R("R1", "330", "A", "B"), LED("D1", "B", "GND")))
    assert sim.cobre() is None and sim.cobre(tudo=True) is None


def _pedir(url, corpo):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, json.dumps(corpo).encode(), {"Content-Type": "application/json"})) as r:
            return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, json.load(e)


def test_servidor(tmp_path):
    httpd = server.serve(simulacao(_duas(tmp_path)))
    url = f"http://127.0.0.1:{httpd.server_address[1]}/cobre"
    try:
        codigo, d = _pedir(url, {})
        assert codigo == 200 and d["nets"][0]["net"] == "+5V" and d["trocos"]
        assert _pedir(url, {"tudo": True})[0] == 200
    finally:
        httpd.shutdown()
