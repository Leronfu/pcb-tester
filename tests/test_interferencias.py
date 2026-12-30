"""Descargas eletrostáticas nos conectores (`esd.py`) e retorno das pistas rápidas (`retorno.py`)."""

import math

import pytest
from placas import ESP, LDO, LED, NMOS, J, R, ambiente, com_pcb, peca, pista

from pcbsim import esd, nomes, testar_placa


def plano(*buracos, net="GND", camada="B.Cu", x=(-10, 60), y=(-20, 20)):
    """Um plano com cortes: cada um (x1, y1, x2, y2), aberto até ao bordo de cima (y1 = o topo do plano)."""
    pts = [(x[0], y[1]), (x[0], y[0])]
    for a, _, b, fundo in sorted(buracos):
        pts += [(a, y[0]), (a, fundo), (b, fundo), (b, y[0])]
    pts += [(x[1], y[0]), (x[1], y[1])]
    xy = " ".join(f"(xy {a} {b})" for a, b in pts)
    return f'(zone (net_name "{net}") (net "{net}") (layer "{camada}") (filled_polygon (layer "{camada}") (pts {xy})))'


def via(net, x, y):
    return f'(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net "{net}"))'


def provas(amb, texto=""):
    return [p for p in testar_placa.testar(amb).provas if p.area == "emc" and texto in p.titulo]


# --- a onda e a conta -------------------------------------------------------------------------------------------


def test_a_onda_e_a_da_norma():
    i = [esd.onda(k * 0.01) for k in range(1, 1000)]
    pico = max(i)
    k = i.index(pico)
    a, b = (next(n for n in range(k) if i[n] >= f * pico) for f in (0.1, 0.9))
    assert pico == pytest.approx(30, rel=0.02) and (b - a) * 0.01 == pytest.approx(0.8, abs=0.05)
    t0 = a * 0.01
    assert esd.onda(t0 + 30) == pytest.approx(16, rel=0.05) and esd.onda(t0 + 60) == pytest.approx(8, rel=0.05)


@pytest.mark.parametrize("l1, rs", [(1, 1), (1, 22), (5, 22), (5, 100)])
def test_o_impulso_da_o_mesmo_no_ngspice(l1, rs):
    from pcbsim.spice import ErroSpice, Ngspice

    try:
        ng = Ngspice.carregar()
    except ErroSpice:
        pytest.skip("sem a libngspice")
    pwl = " ".join(f"{k * 0.05:.3f}n {esd.onda(k * 0.05):.5g}" for k in range(2001))
    r = ng.correr(f"""* esd
I1 0 con PWL({pwl})
L1 con k {l1}n
D1 0 k DT
.model DT D(BV=6 IBV=1m RS=0.5 IS=1e-14 NBV=1)
L2 con a 2n
R1 a pino {rs}
D2 pino x DI
R2 x 0 1
.model DI D(IS=1e-14 RS=0.001)
.end""", "tran 0.05n 100n 0 0.05n")
    assert esd.impulso(l1, 2, rs, 6, 0.5)[0] == pytest.approx(max(r["x"]), rel=0.15)


def test_cada_nh_no_ramal_do_tvs_conta():
    perto, longe = (esd.impulso(nh, 3, 22, 6, 0.5)[0] for nh in (0.5, 8))
    assert perto < esd.I_HBM_A < longe


# --- as linhas da placa ------------------------------------------------------------------------------------------


def TVS(ref, net, massa="GND", valor="DF2B36FU"):
    return peca(ref, valor, "Device:D_TVS", {"1": ("A1", net), "2": ("A2", massa)})


def CON(ref, **pinos):
    return peca(ref, "Conn", f"Connector:Conn_01x{len(pinos):02d}", {str(k): ("", n) for k, n in enumerate(pinos.values(), 1)})


def test_pinos_sem_protecao_ditos_um_a_um(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "DADOS", 5: "PERTO"}), CON("J2", a="DADOS", b="GND", c="LONGE"),
                   R("R1", "100", "LONGE", "PERTO"), CON("J3", a="NADA", b="GND"), LED("D9", "NADA", "GND"))
    p = {x.titulo: x for x in provas(amb)}
    j2 = p["Pinos do J2 sem proteção"]
    assert j2.estado == "ver" and "J2.1 (DADOS) → U1" in j2.motivo and "J2.3 (LONGE) → U1" in j2.motivo and "J2.2" not in j2.motivo
    assert j2.valor == pytest.approx(30, rel=0.01)
    assert "J1.1 (+3V3)" in p["Pinos do J1 sem proteção"].motivo
    assert p["Descargas eletrostáticas"].estado == "nao_testado" and p["Descargas eletrostáticas"].refs == ["J3"]


def test_a_resistencia_em_serie_limita_a_descarga(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({5: "PERTO"}), CON("J2", a="LONGE", b="GND"), R("R1", "330", "LONGE", "PERTO"))
    assert provas(amb, "J2")[0].valor == pytest.approx(15, rel=0.01)


def test_com_tvs_e_sem_cobre_nao_se_sabe(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "DADOS"}), CON("J2", a="DADOS", b="GND"), TVS("D1", "DADOS"))
    p = [x for x in provas(amb, "Descargas eletrostáticas") if "D1" in x.refs]
    assert [x.estado for x in p] == ["nao_testado"] and "distância" in p[0].motivo


def test_tvs_sem_ficha_e_sem_massa(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "X", 5: "Y"}), CON("J2", a="X", b="Y", c="GND"), TVS("D1", "X", valor="PESD5V"), TVS("D2", "Y", "Z"))
    m = {x.refs[0]: x.motivo for x in provas(amb, "Descargas eletrostáticas")}
    assert "tensão de rutura" in m["D1"] and "não está ligada à massa" in m["D2"]


def _com_tvs(tmp_path, ramal, valor_r=None):
    """J2 (0, 0) -> U1 (40, 0), com o TVS num ramal de `ramal` mm ao meio (e uma resistência antes do U1)."""
    u1 = ESP({4: "CI" if valor_r else "DADOS"})
    pecas = [J("J1", "+3V3"), u1, CON("J2", a="DADOS", b="GND"), TVS("D1", "DADOS")]
    onde = {"J1": {"1": (40, 10), "2": (50, 10)}, "U1": {"1": (50, 5), "2": (40, 5), "10": (40, 0)}, "J2": {"1": (0, 0), "2": (0, 10)},
            "D1": {"1": (10, -ramal), "2": (10, -ramal - 3)}}
    corpo = [pista("+3V3", 0.5, (40, 10), (40, 5)), plano(), *(via("GND", *p) for p in ((50, 10), (50, 5), (0, 10), (10, -ramal - 3)))]
    if ramal:
        corpo.append(pista("DADOS", 0.25, (10, 0), (10, -ramal)))
    if valor_r:
        pecas.append(R("R1", valor_r, "DADOS", "CI"))
        onde["R1"] = {"1": (20, 0), "2": (22, 0)}
        corpo += [pista("DADOS", 0.25, (0, 0), (10, 0), (20, 0)), pista("CI", 0.25, (22, 0), (40, 0))]
    else:
        corpo.append(pista("DADOS", 0.25, (0, 0), (10, 0), (40, 0)))
    return provas(com_pcb(tmp_path, pecas, onde, *corpo), "Descarga no J2.1")[0]


def test_o_ramal_do_tvs_mede_se_no_cobre(tmp_path):
    l_mm = esd.nh_por_mm(0.25, 1.53 + 0.035)
    curto, longo = _com_tvs(tmp_path, 0), _com_tvs(tmp_path, 10)
    assert longo.estado == "ver" and "Encurta o ramal" in longo.motivo
    nh = lambda p: [float(x.split()[-1].replace(",", ".")) for x in p.como.split(" nH")[:2]]  # noqa: E731
    (a1, a2), (b1, b2) = nh(curto), nh(longo)
    assert b1 - a1 == pytest.approx(10 * l_mm, rel=0.1)  # os 10 mm do ramal
    assert a2 == pytest.approx(30 * l_mm, rel=0.1) and b2 == pytest.approx(30 * l_mm, rel=0.1)
    assert _com_tvs(tmp_path, 0, "1k").estado == "passou"
    # Com 22 Ω antes do CI manda o primeiro pico, e esse cresce com o ramal.
    assert _com_tvs(tmp_path, 10, "22").valor > 1.5 * _com_tvs(tmp_path, 0, "22").valor


def test_linha_que_atravessa_o_tvs_nao_tem_ramal(tmp_path):
    """USBLC6: a linha entra no pino 1 e sai no 6, noutra net."""
    d1 = peca("D1", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", {
        "1": ("I/O1", "FORA"), "2": ("GND", "GND"), "3": ("I/O2", ""), "4": ("I/O2", ""), "5": ("VBUS", ""), "6": ("I/O1", "DENTRO")})
    amb = com_pcb(tmp_path, [J("J1", "+3V3"), ESP({4: "DENTRO"}), CON("J2", a="FORA", b="GND"), d1],
                  {"J1": {"1": (40, 10), "2": (50, 10)}, "U1": {"1": (50, 5), "2": (40, 5), "10": (40, 0)}, "J2": {"1": (0, 0), "2": (0, 10)},
                   "D1": {"1": (10, 0), "6": (13, 0), "2": (10, 3)}},
                  pista("+3V3", 0.5, (40, 10), (40, 5)), plano(), pista("FORA", 0.25, (0, 0), (10, 0)), pista("DENTRO", 0.25, (13, 0), (40, 0)),
                  *(via("GND", *p) for p in ((50, 10), (50, 5), (0, 10), (10, 3))))
    (p,) = provas(amb, "Descarga no J2.1")
    assert p.refs == ["J2", "D1", "U1"] and "D1: 7,2 V" in p.como  # o transil (6,1 V) e o díodo da linha (1,1 V), em série
    assert float(p.como.split("com ")[1].split()[0].replace(",", ".")) < 2  # só o TVS e a via


def test_tvs_depois_da_resistencia(tmp_path):
    onde = {"J1": {"1": (40, 10), "2": (50, 10)}, "U1": {"1": (50, 5), "2": (40, 5), "10": (40, 0)}, "J2": {"1": (0, 0), "2": (0, 10)},
            "R1": {"1": (5, 0), "2": (7, 0)}, "D1": {"1": (10, 0), "2": (10, 3)}}
    amb = com_pcb(tmp_path, [J("J1", "+3V3"), ESP({4: "CI"}), CON("J2", a="FORA", b="GND"), R("R1", "330", "FORA", "CI"), TVS("D1", "CI")], onde,
                  pista("+3V3", 0.5, (40, 10), (40, 5)), plano(), pista("FORA", 0.25, (0, 0), (5, 0)), pista("CI", 0.25, (7, 0), (10, 0), (40, 0)),
                  *(via("GND", *p) for p in ((50, 10), (50, 5), (0, 10), (10, 3))))
    (p,) = provas(amb, "Descarga no J2.1")
    assert "antes do TVS" in p.como and p.valor <= 15.1


@pytest.mark.parametrize("valor, estado", [("100n", "ver"), ("10u", "passou")])
def test_a_capacidade_do_rail_segura_a_descarga(tmp_path, valor, estado):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({}), peca("C1", valor, "Device:C", {"1": ("", "+3V3"), "2": ("", "GND")}))
    p = provas(amb, "Descarga no J1.1")[0]
    assert p.estado == estado and p.valor == pytest.approx(1.2e-6 / {"100n": 100e-9, "10u": 10e-6}[valor])


def test_o_usblc6_no_vbus_so_tem_o_transil(tmp_path):
    """6,1 V + 0,5 Ω · 16 A, sem o díodo que há em série nas linhas de dados: 14,1 V, mais 9,1 V do que os 5 V."""
    d1 = peca("D1", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", {"1": ("I/O1", ""), "2": ("GND", "GND"), "5": ("VBUS", "+5V")})
    p = provas(ambiente(tmp_path, J("J1", "+5V"), LDO(), ESP({}), d1), "Descarga no J1.1")[0]
    assert p.valor == pytest.approx(9.1) and "D1" in p.refs


def test_so_resistencias_nao_ha_nada_que_se_estrague(tmp_path):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({}), CON("J3", a="NADA", b="GND"), R("R2", "1k", "NADA", "GND"))
    (p,) = provas(amb, "J3")
    assert p.estado == "passou" and "não chega a nenhum semicondutor" in p.motivo


@pytest.mark.parametrize("valor, estado", [("22k", "passou"), ("4k7", "nao_testado")])
def test_ci_atras_de_uma_resistencia_grande(tmp_path, valor, estado):
    """8 kV / (330 Ω + R) contra 1,33 A: passa com 22 kΩ e não com 4,7 kΩ."""
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "PERTO"}), CON("J3", a="LONGE", b="GND"), R("R2", valor, "LONGE", "PERTO"))
    p = next(x for x in provas(amb) if "J3" in x.refs)
    assert p.estado == estado
    if estado == "passou":
        assert "U1 há 22 kΩ em série" in p.motivo and "358,3 mA" in p.como


@pytest.mark.parametrize("valor, estado", [("BUK9M15-60EX", "passou"), ("2N7002", "nao_testado")])
def test_dreno_de_mosfet_precisa_da_avalanche_na_ficha(tmp_path, valor, estado):
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "PORTA"}), CON("J3", a="CARGA", b="GND"), NMOS("Q1", valor, "CARGA", "PORTA", "GND"))
    p = next(x for x in provas(amb) if "J3" in x.refs)
    assert p.estado == estado and ("avalanche" in p.motivo) == (estado == "passou")


def test_bat54s_nao_e_protecao_contra_descargas(tmp_path):
    """A ficha do projeto só dá o tipo; o pico vem da do pcbsim."""
    (tmp_path / "pcbsim-biblioteca").mkdir()
    (tmp_path / "pcbsim-biblioteca" / "x.toml").write_text(
        '[[peca]]\nid = "x"\ntipo = "protecao"\nprioridade = 110\nreconhecer.valor = ["^BAT54S"]\npinos = { a = ["1"], k = ["2"], com = ["3"] }\n')
    d = peca("D1", "BAT54S", "Diode:BAT54S", {"1": ("A", "GND"), "2": ("K", "+3V3"), "3": ("COM", "SINAL")})
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "SINAL"}), CON("J3", a="SINAL", b="GND"), d)
    (p,) = provas(amb, "Descarga no J3.1")
    assert p.estado == "ver" and p.limite == 0.6 and p.valor == pytest.approx(30, rel=0.01) and "TVS" in p.motivo


def test_transceiver_com_a_descarga_garantida(tmp_path):
    u4 = peca("U4", "TCAN334DR", "Interface_CAN_LIN:TCAN334", {"1": ("TXD", "TX"), "2": ("GND", "GND"), "3": ("VCC", "+3V3"), "4": ("RXD", "RX"),
                                                               "5": ("SHDN", "GND"), "6": ("CANL", "L"), "7": ("CANH", "H"), "8": ("STB", "GND")})
    amb = ambiente(tmp_path, J("J1", "+3V3"), ESP({4: "TX", 5: "RX"}), CON("J3", a="H", b="L", c="RX"), u4)
    m = {p.estado: p.motivo for p in provas(amb) if "J3" in p.refs}
    assert "J3.1 (H), J3.2 (L)" in m["passou"] and "12 kV" in m["passou"]
    assert "J3.3 (RX)" in m["ver"]  # do lado da lógica não há garantia


# --- o retorno ----------------------------------------------------------------------------------------------------


def _spi(tmp_path, *planos_, net="SPI_SCK"):
    amb = com_pcb(tmp_path, [J("J1", "+3V3"), ESP({4: net}), CON("J2", a=net, b="GND")],
                  {"J1": {"1": (40, 10), "2": (50, 10)}, "U1": {"1": (50, 5), "2": (40, 5), "10": (40, 0)}, "J2": {"1": (0, 0), "2": (0, 10)}},
                  pista("+3V3", 0.5, (40, 10), (40, 5)), pista(net, 0.25, (0, 0), (40, 0)), *planos_, *(via("GND", *p) for p in ((50, 10), (50, 5), (0, 10))))
    return provas(amb, "Retorno")


def test_plano_inteiro_passa(tmp_path):
    p = _spi(tmp_path, plano())
    assert [x.estado for x in p] == ["passou"] and "100 %" in p[0].motivo


def test_corte_comprido_obriga_a_dar_a_volta(tmp_path):
    p = _spi(tmp_path, plano((20, 0, 20.6, 5)))  # 0,6 mm de largura, até 5 mm abaixo da pista
    assert [x.estado for x in p] == ["ver"] and "cruza um corte no plano GND" in p[0].motivo
    assert p[0].linhas and 19 < p[0].linhas[0][0] < 21.5
    volta = float(p[0].motivo.split("anda mais ")[1].split()[0].replace(",", "."))
    assert volta == pytest.approx(2 * math.hypot(5, 0.3), abs=1.6)  # a grelha anda a 0, 45 e 90 graus


def test_corte_curto_nao_se_assinala(tmp_path):
    assert [x.estado for x in _spi(tmp_path, plano((20, 0, 20.6, 1)))] == ["passou"]


def test_corte_enorme_e_plano_que_acaba(tmp_path):
    assert "mais de 15 mm" in _spi(tmp_path, plano((20, 0, 20.6, 19)))[0].motivo
    assert "20,1 mm sem nenhum" in _spi(tmp_path, plano(x=(-10, 20)))[0].motivo


def test_mudar_de_plano(tmp_path):
    p = _spi(tmp_path, plano(x=(-10, 19.8)), plano(net="+3V3", x=(20.2, 60)))
    assert "passa do plano" in p[0].motivo


def test_sem_planos_e_sem_nome_rapido(tmp_path):
    assert "não tem planos" in _spi(tmp_path)[0].motivo
    assert [x.estado for x in _spi(tmp_path, plano(), net="LED")] == ["nao_testado"]


@pytest.mark.parametrize("net, sim", [
    ("USB_D+", True), ("/usb/USB_DP", True), ("D-", True), ("SPI_SCK", True), ("CAN_H", True), ("CANL", True), ("SDCLK", True), ("ADC_CLK", True),
    ("XTAL_P", True), ("I2C_SDA", False), ("SCL", False), ("PWM1", False), ("UART_TX", False), ("D1", False), ("DATA", False), ("+5V", False),
    ("Net-(U1-IO5)", False), ("GND", False), ("USB_5V", False), ("CAN_EN", False)])
def test_nomes_rapidos(net, sim):
    assert nomes.e_rapida(net) is sim
