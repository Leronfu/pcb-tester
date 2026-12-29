"""A tensão de cada condensador contra a nominal, e a polaridade."""

import pytest
from placas import J, LDO, R, ambiente, mensagens, peca

from pcbsim import condensadores, testar_placa


def C(ref, valor, a, b="GND", lib="Device:C", **campos):
    return peca(ref, valor, lib, {"1": ("", a), "2": ("", b)}, **campos)


@pytest.mark.parametrize("valor, campos, v", [
    ("10uF 25V", {}, 25), ("100nF/6.3V/X5R", {}, 6.3), ("10u", {"Voltage": "16"}, 16), ("10u", {"Tensão": "35 V"}, 35), ("1n 2kV", {}, 2000),
    ("CL10B104KB8NNNC", {}, 50), ("100n", {"MPN": "CL21A106KAYNNNE"}, 25), ("100n", {"MPN": "CC0603KRX7R9BB104"}, 50),
    ("100n", {"MPN": "GRM188R71H104KA93D"}, 50), ("10u", {"MPN": "GRM21BR61E106KA73L"}, 25), ("100n", {"Description": "Capacitor 100nF 50V X7R"}, 50),
    ("100n", {"MPN": "C1608X7R1H104K080AA"}, 50), ("1u", {"MPN": "C2012X7R1E105K125AB"}, 25), ("10u", {"MPN": "C1608X5R0J106M080AB"}, 6.3),
    ("1n", {"MPN": "C3216X7R2J102K115AA"}, 630), ("C1608X7R1H104K080AA", {}, 50),
    ("100n", {"MPN": "C0603C104K5RACTU"}, None), ("100n", {"MPN": "CGA3E2X7R1H104K080AA"}, None), ("100n", {"MPN": "C1608X7R9Z104K080AA"}, None),
    ("10u", {}, None), ("100n", {"Datasheet": "https://x/50V.pdf"}, None), ("4n7", {"MPN": "XPTO50V9"}, None),
])
def test_nominal(valor, campos, v):
    assert condensadores.nominal(C("C1", valor, "+5V", **campos))[0] == v


def _placa(tmp_path, *conds):
    amb = ambiente(tmp_path, J("J1", "+5V"), LDO(), R("R1", "1k", "+5V", "MEIO"), R("R2", "1k", "MEIO", "GND"), *conds)
    return amb, {p.refs[0]: p for p in testar_placa.testar(amb).provas if p.refs and p.refs[0].startswith("C") and p.area == "tensao"}


def test_compara_com_a_tensao_da_net(tmp_path):
    amb, p = _placa(tmp_path, C("C1", "10u 4V", "+5V"), C("C2", "10u 6V", "+5V"), C("C3", "10u 25V", "+5V"), C("C4", "10u 4V", "MEIO"),
                    C("C5", "10u 2V", "+5V", "+3V3"), C("C6", "10u", "+5V"))
    assert [p[f"C{k}"].estado for k in (1, 2, 3, 4, 5, 6)] == ["falhou", "ver", "passou", "passou", "ver", "nao_testado"]
    assert p["C4"].valor == pytest.approx(2.5, abs=0.01) and p["C4"].limite == 4
    assert len(mensagens(amb, "erro", "C1: fica com 5 V")) == 1 and "acima da tensão nominal" in p["C1"].motivo


def test_polarizado_ao_contrario_e_erro(tmp_path):
    polar = "Device:C_Polarized"
    _, p = _placa(tmp_path, C("C1", "10u 25V", "GND", "+5V", polar), C("C2", "10u 25V", "+5V", "GND", polar), C("C3", "10u 25V", "GND", "+5V"),
                  C("C4", "10u 25V", "GND", "+5V", "Device:C", Description="Unpolarized capacitor"))
    assert [p[f"C{k}"].estado for k in (1, 2, 3, 4)] == ["falhou", "passou", "passou", "passou"]
    assert "ao contrário" in p["C1"].motivo


def test_sem_tensao_fica_por_testar(tmp_path):
    _, p = _placa(tmp_path, C("C1", "1n 2kV", "GND", "GND_ISO"), C("C2", "10u 25V", "+5V", "SOLTA"))
    assert "duas massas" in p["C1"].motivo and "solta" in p["C2"].motivo
    assert {x.estado for x in p.values()} == {"nao_testado"}


def test_a_tensao_entre_dois_pinos_de_um_ci(tmp_path):
    """O BST e o SS de um conversor: a solução DC não os vê, a datasheet dá o máximo (6 V)."""
    u3 = peca("U3", "TPS62933DRLR", "Regulator_Switching:TPS62933", {
        "1": ("RT", ""), "2": ("EN", "+5V"), "3": ("VIN", "+5V"), "4": ("GND", "GND"), "5": ("SW", "SW"), "6": ("BST", "BST"), "7": ("SS", "SS"), "8": ("FB", "FB")})
    _, p = _placa(tmp_path, u3, C("C1", "100n 50V", "BST", "SW"), C("C2", "10n 5V", "SS"), C("C3", "10n 50V", "NADA"))
    assert (p["C1"].estado, p["C1"].valor) == ("passou", 6.0) and "datasheet do U3, entre o BST e o SW" in p["C1"].como
    assert p["C2"].estado == "falhou" and p["C3"].estado == "nao_testado"
