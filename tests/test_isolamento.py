"""`isolamento.py`: distâncias entre a alta tensão (TS) e a baixa tensão (LV) no cobre, com contas feitas à mão."""

import math

import pytest

from placas import D, J, R, ambiente, com_pcb, peca, pista
from pcbsim import isolamento, projeto_sim, testar_placa

BORDO = '(gr_rect (start 0 0) (end 40 40) (stroke (width 0.1)) (fill no) (layer "Edge.Cuts"))'


def corte(x1, y1, x2, y2):
    return f'(gr_rect (start {x1} {y1}) (end {x2} {y2}) (stroke (width 0.1)) (fill no) (layer "Edge.Cuts"))'


def zona(net, x1, y1, x2, y2, camada="F.Cu"):
    pts = f"(xy {x1} {y1}) (xy {x2} {y1}) (xy {x2} {y2}) (xy {x1} {y2})"
    return (f'(zone (net "{net}") (net_name "{net}") (layer "{camada}") (fill yes) (polygon (pts {pts})) '
            f'(filled_polygon (layer "{camada}") (pts {pts})))')


def cfg(**k):
    return projeto_sim.ConfigSim(isolamento=k)


def placa(tmp_path, *corpo, x_lv=30, mais=(), onde=None, **k):
    """O TS entra pelo J1 à esquerda e o LV pelo J2; os pads (1 x 1 mm) estão longe um do outro."""
    return com_pcb(tmp_path, [J("J1", "TS_POS", "TS_NEG"), J("J2", "+5V"), *mais],
                   {"J1": {"1": (5, 5), "2": (5, 35)}, "J2": {"1": (x_lv, 5), "2": (x_lv, 35)}, **(onde or {})}, BORDO, *corpo, cfg=cfg(**k))


def provas(amb):
    return {p.titulo: p for p in testar_placa.testar(amb).provas if p.area == "isolamento"}


AR, SUP, DENTRO = "No ar (clearance)", "Pela superfície (creepage)", "Dentro da placa"


def test_limites_por_tensao():
    dados = {50: (1, 4), 51: (1, 5), 150: (1, 5), 300: (1.5, 10), 301: (3, 20), 600: (3, 20)}
    for v, (ar, sup) in dados.items():
        lim = isolamento.limites({"tensao_v": v})
        assert (lim.ar, lim.superficie, lim.suposta) == (ar, sup, False)
    lim = isolamento.limites({"tensao_v": 400, "revestida": True, "ar_mm": 5})
    assert (lim.ar, lim.superficie, lim.interior) == (5, 4, 4) and "ar_mm" in lim.origem
    assert isolamento.limites({}).suposta and isolamento.limites({}).superficie == 20


@pytest.mark.parametrize("c, diz", [
    ({"tensao_v": "600"}, "tensao_v"), ({"tensao_v": 0}, "tensao_v"), ({"revestida": 1}, "revestida"), ({"ts": "TS_POS"}, "lista"),
    ({"tensao": 600}, "não tem o campo"), ({"tensao_v": 800}, "acima de 600"), ({"ar_mm": True}, "ar_mm")])
def test_config_errada(c, diz):
    with pytest.raises(projeto_sim.ErroPcbSim, match=diz):
        projeto_sim.de_dict({"isolamento": c})


def test_config_vai_e_volta_no_ficheiro(tmp_path):
    f = tmp_path / "p.pcb_sim"
    f.write_text('formato = "pcb_sim"\nversao = 1\n[isolamento]\ntensao_v = 400\nrevestida = true\nts = ["HV_X"]\n', encoding="utf-8")
    c = projeto_sim.carregar(f)
    projeto_sim.guardar(c)
    assert projeto_sim.carregar(f).isolamento == {"tensao_v": 400, "revestida": True, "ts": ["HV_X"]}


@pytest.mark.parametrize("net, ts", [
    ("/TS_POS", True), ("TS+", True), ("TS-", True), ("HV_NEG", True), ("HV+", True), ("HV_OUT", True), ("DC_LINK+", True), ("GND_TS", True), ("TSP", True), ("+400V", True),
    ("HV", False), ("TS_INT", False), ("GND", False), ("+24V", False), ("TSAL_EN", False), ("HVAC_ON", False), ("DC_IN", False), ("Net-(D1-A)", False)])
def test_nomes_de_alta_tensao(net, ts):
    assert isolamento.nome_ts(net) == ts


def test_o_lado_espalha_se_pelas_pecas_que_nao_isolam(tmp_path):
    amb = ambiente(tmp_path, J("J1", "TS_POS", "TS_NEG"), J("J2", "+5V"), R("R1", "330k", "TS_POS", "A"), R("R2", "1k", "A", "TS_NEG"),
                   D("D1", "A", "B"), R("R3", "1k", "+5V", "X"), peca("U1", "PC817", "Isolator:PC817", {"1": ("", "B"), "2": ("", "TS_NEG"), "3": ("", "GND"), "4": ("", "X")}),
                   peca("C1", "1n", "Device:C", {"1": ("", "TS_NEG"), "2": ("", "GND")}))
    lado, ligam = isolamento.lados(amb.dc.nl, amb.bib, amb.rails)
    assert {n for n, x in lado.items() if x == "ts"} == {"TS_POS", "TS_NEG", "A", "B"}
    assert lado["X"] == lado["GND"] == "lv" and not ligam  # o condensador Y atravessa a barreira sem a estragar


def test_uma_resistencia_entre_os_dois_lados_e_uma_falha(tmp_path):
    amb = placa(tmp_path, pista("TS_NEG", 0.4, (5, 35), (15, 35)), pista("GND", 0.4, (20, 35), (30, 35)), mais=[R("R1", "1M", "TS_NEG", "GND")], onde={"R1": {"1": (15, 35), "2": (20, 35)}},
                tensao_v=600)
    p = provas(amb)["R1 liga os dois lados"]
    assert p.estado == "falhou" and p.refs == ["R1"]


def test_sem_alta_tensao_nao_ha_provas_de_isolamento(tmp_path):
    amb = com_pcb(tmp_path, [J("J1", "+5V"), R("R1", "1k", "+5V", "GND")], {"J1": {"1": (5, 5), "2": (5, 9)}, "R1": {"1": (9, 5), "2": (9, 9)}}, BORDO)
    r = testar_placa.testar(amb)
    assert not [p for p in r.provas if p.area == "isolamento"]
    assert any(p.titulo == "Distâncias de isolamento" and p.estado == "nao_testado" for p in r.provas)


def test_net_do_isolamento_que_nao_existe(tmp_path):
    p = provas(com_pcb(tmp_path, [J("J1", "+5V")], {"J1": {"1": (5, 5), "2": (5, 9)}}, BORDO, cfg=cfg(ts=["ALTA"])))
    assert p["Distâncias TS/LV"].estado == "falhou"


def test_distancia_a_direito(tmp_path):
    # Duas pistas de 0,4 mm com os eixos a 2,4 mm: 2,0 mm de bordo a bordo
    amb = placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (15, 5), (15, 20)), pista("+5V", 0.4, (30, 5), (17.4, 5), (17.4, 20)), tensao_v=600)
    p = provas(amb)
    assert p[AR].estado == p[SUP].estado == "falhou"
    assert p[AR].valor == pytest.approx(2.0, abs=1e-6) and p[SUP].valor == pytest.approx(2.0, abs=1e-6)
    assert p[AR].margem_pct == pytest.approx(-100 / 3)
    # Com 150 V bastam 1 mm no ar; pela superfície são 5
    p = provas(placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (15, 5), (15, 20)), pista("+5V", 0.4, (30, 5), (17.4, 5), (17.4, 20)), tensao_v=150))
    assert p[AR].estado == "passou" and p[SUP].estado == "falhou"


def test_sem_a_tensao_nao_se_diz_que_falhou(tmp_path):
    p = provas(placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (15, 5)), pista("+5V", 0.4, (30, 5), (17, 5))))
    assert p[AR].estado == p[SUP].estado == "ver" and "suposto" in p[AR].como


@pytest.mark.parametrize("largura, conta", [(1.5, True), (1.0, False)])
def test_rasgo(tmp_path, largura, conta):
    """O caminho pela superfície dá a volta à ponta do rasgo; um rasgo estreito não conta. No ar vai a direito."""
    a, b = 20 - largura / 2, 20 + largura / 2
    amb = placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (17, 5)), pista("+5V", 0.4, (30, 5), (23, 5)), corte(a, 1.0, b, 12), tensao_v=600)
    p = provas(amb)
    direito = 23 - 17 - 0.4
    # Por cima do rasgo: da ponta redonda das pistas (17, 5) e (23, 5) aos cantos do rasgo em y = 1
    volta = 2 * (math.hypot(a - 17, 4) - 0.2) + largura
    assert p[SUP].valor == pytest.approx(volta if conta else direito, abs=0.002)
    assert p[AR].estado == "passou"  # 5,6 mm no ar
    assert ("não conta" in p[SUP].como) != conta


def test_de_uma_face_para_a_outra_pelo_bordo(tmp_path):
    """TS em cima e LV em baixo, a 1 mm do mesmo bordo: 1 + espessura + 1 mm."""
    amb = placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (15, 1.2)), "(via (at 30 5) (size 0.8) (drill 0.4) (layers \"F.Cu\" \"B.Cu\") (net \"+5V\"))",
                pista("+5V", 0.4, (30, 5), (22, 1.2), (15, 1.2), camada="B.Cu"), tensao_v=600)
    p = provas(amb)
    assert p[SUP].valor == pytest.approx(1 + 1.565 + 1, abs=0.05)
    assert p[DENTRO].valor == pytest.approx(1.565, abs=0.01)  # e através do FR4
    assert p[DENTRO].estado == "ver"


def test_plano_por_baixo_de_uma_pista(tmp_path):
    """Os contornos estão longe: conta a espessura, porque a pista está por cima do plano."""
    amb = placa(tmp_path, "(via (at 30 35) (size 0.8) (drill 0.4) (layers \"F.Cu\" \"B.Cu\") (net \"GND\"))", zona("GND", 10, 10, 39, 39, "B.Cu"),
                pista("TS_NEG", 0.4, (5, 35), (20, 25)), tensao_v=600)
    assert provas(amb)[DENTRO].valor == pytest.approx(1.565, abs=0.01)


def test_cobre_sem_net_e_metal_no_caminho(tmp_path):
    corpo = [pista("TS_POS", 0.4, (5, 5), (10, 5)), pista("+5V", 0.4, (30, 5), (22, 5))]
    assert provas(placa(tmp_path, *corpo, tensao_v=600))[AR].estado == "passou"
    p = provas(placa(tmp_path, *corpo, zona("", 11, 3, 21, 7), tensao_v=600))
    assert p[AR].valor == pytest.approx(0.8 + 0.8, abs=1e-6) and "por cobre sem net" in p[AR].motivo
    assert p["Cobre sem net junto ao TS"].estado == "ver" and p["Cobre sem net junto ao TS"].pontos


def test_peca_sobre_a_barreira_e_furo_de_fixacao(tmp_path):
    u = peca("U1", "PC817", "Isolator:PC817", {"1": ("", "TS_POS"), "2": ("", "TS_NEG"), "3": ("", "GND"), "4": ("", "+5V")})
    furo = ('(footprint "MountingHole" (layer "F.Cu") (at 5 28) (property "Reference" "H1") '
            '(pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask")))')
    amb = placa(tmp_path, furo, '(gr_text "TS" (at 5 20) (layer "F.SilkS"))', mais=[u],
                onde={"U1": {"1": (15, 5), "2": (15, 8), "3": (23, 8), "4": (23, 5)}}, tensao_v=600)
    p = provas(amb)
    assert p["U1 sobre a barreira"].valor == pytest.approx(7.0) and p["U1 sobre a barreira"].estado == "ver"
    assert p["Furos de fixação"].valor == pytest.approx(35 - 0.5 - 28 - 1.6) and p["Furos de fixação"].refs == ["H1"]
    assert "«LV»" in p["Marcação na serigrafia"].motivo and "«TS»" not in p["Marcação na serigrafia"].motivo


def test_polos_do_ts_perto_um_do_outro(tmp_path):
    amb = placa(tmp_path, pista("TS_POS", 0.4, (5, 5), (5, 20)), pista("TS_NEG", 0.4, (5, 35), (5, 20.9)), tensao_v=600)
    p = provas(amb)["Entre polos do TS"]
    assert p.estado == "ver" and p.valor == pytest.approx(0.5, abs=1e-6)


def test_guarda_a_conta_ate_a_placa_mudar(tmp_path, monkeypatch):
    vezes = []
    certo = isolamento.analisar
    monkeypatch.setattr(isolamento, "analisar", lambda *a: vezes.append(1) or certo(*a))
    amb = placa(tmp_path, tensao_v=600)
    provas(amb), provas(amb)
    assert len(vezes) == 1
    amb.isolamento = {"tensao_v": 100}
    provas(amb)
    assert len(vezes) == 2
