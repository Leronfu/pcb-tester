"""`tvs.py`: a tensão a que cada TVS limita contra o máximo das peças da linha, com contas feitas à mão."""

import pytest
from placas import BOTAO, ESP, LDO, LDO_EN, NMOS, J, R, ambiente, peca

from pcbsim import comparar_placa, esd, projeto_sim, testar_placa, tvs
from pcbsim.biblioteca import Biblioteca


def TVS(ref, net, valor, massa="GND"):
    """Pelos pads do KiCad: o 1 é o cátodo (a risca)."""
    return peca(ref, valor, "Device:D_TVS", {"1": ("A1", net), "2": ("A2", massa)})


def CON(ref, *nets):
    return peca(ref, "Conn", f"Connector:Conn_01x{len(nets):02d}", {str(k): ("", n) for k, n in enumerate(nets, 1)})


def base(vin="+12V", io=None):
    """Um conector e um AMS1117 (15 V no máximo na entrada) a alimentar um ESP32 (3,6 V no máximo)."""
    return [J("J1", vin), LDO(entrada=vin), ESP(io or {}), R("R9", "10k", "+3V3", "EN")]


def provas(tmp_path, *pecas, **cfg):
    """As provas dos TVS, pelo título."""
    amb = ambiente(tmp_path, *pecas, cfg=projeto_sim.ConfigSim(tvs=cfg) if cfg else None)
    return {p.titulo: p for p in testar_placa.testar(amb).provas if p.area == "tensao" and ("Limite" in p.titulo or "funcionamento normal" in p.titulo)}


# --- a tensão a que limita ----------------------------------------------------------------------------------------


@pytest.mark.parametrize("vin, valor, cfg, estado, v", [
    ("+5V", "SMAJ7.5A", {}, "passou", 9.21 + 0.13 * 16),  # 11,3 V
    ("+12V", "SMAJ12A", {}, "ver", 14.7 + 0.29 * 16),  # 19,3 V, mas só com a corrente suposta
    ("+12V", "SMAJ24A", {}, "falhou", 28.1),  # nem começa a conduzir antes dos 15 V
    ("+5V", "SMAJ10A", {"i_pico_a": 5}, "passou", 12.3 + 0.23 * 5),
    ("+12V", "SMAJ12A", {"i_pico_a": 2}, "ver", 14.7 + 0.29 * 2),  # 15,3 V com a rutura máxima e 14,6 V com a típica
    ("+12V", "SMAJ12A", {"i_pico_a": 4}, "falhou", 14.7 + 0.29 * 4),  # 15,2 V já com a típica
    ("+12V", "SMAJ12A", {"i_pico_a": {"D1": 4}}, "falhou", 14.7 + 0.29 * 4),
    ("+12V", "SMAJ24A", {"i_pico_a": 0.001}, "falhou", 28.1)])
def test_a_conta_contra_o_maximo_do_regulador(tmp_path, vin, valor, cfg, estado, v):
    p = provas(tmp_path, *base(vin), TVS("D1", vin, valor), **cfg)[f"Limite do D1 ({vin})"]
    assert (p.estado, p.limite, p.refs) == (estado, 15.0, ["D1", "U2"]) and p.valor == pytest.approx(v)
    assert "V = Vbr + Rd · I" in p.como and "U2 na entrada 15 V" in p.como
    assert ("16 A supostos, da IEC 61000-4-2" in p.como) == (not cfg)
    assert ("i_pico_a" in p.motivo) == (estado == "ver" and not cfg)


def test_compara_com_o_pino_que_aguenta_menos(tmp_path):
    """O TLC555 aguenta 18 V e o AMS1117 15 V."""
    u3 = peca("U3", "TLC555", "Timer:TLC555", {"1": ("GND", "GND"), "8": ("VCC", "+5V")})
    p = provas(tmp_path, *base("+5V"), u3, TVS("D1", "+5V", "SMAJ7.5A"))["Limite do D1 (+5V)"]
    assert p.limite == 15.0 and p.refs == ["D1", "U2", "U3"] and "U3 na alimentação 18 V" in p.como


def test_tvs_sem_ficha(tmp_path):
    (p,) = provas(tmp_path, *base(), TVS("D1", "+12V", "PESD12"), TVS("D2", "+12V", "SMAJ5.0A")).values()
    assert p.estado == "nao_testado" and p.refs == ["D1", "D2"] and "tensão de rutura" in p.motivo and "vbr_v" in p.falta


def test_peca_sem_o_maximo_na_ficha(tmp_path):
    """O máximo da entrada não serve ao EN que está ligado a ela, e um CI sem máximo não passa por bom."""
    u3 = peca("U3", "74LVC1G34", "74xGxx:74LVC1G34", {"2": ("A", "X"), "3": ("GND", "GND"), "4": ("Y", "Y"), "5": ("VCC", "+5V")})
    ps = provas(tmp_path, J("J1", "+5V"), LDO_EN(), ESP({}), u3, peca("U9", "XPTO1", "Coisas:XPTO", {"1": ("A", "+5V"), "2": ("B", "GND")}),
                NMOS("Q1", "2N7002", "+5V", "X", "GND"), TVS("D1", "+5V", "SMAJ7.5A"))
    p = ps["Limite do D1"]
    assert p.estado == "nao_testado" and p.refs[0] == "D1" and {"U2", "U3", "U9", "Q1"} <= set(p.refs)
    assert "U2 no EN" in p.motivo and "U3 na alimentação" in p.motivo and "Q1 no dreno" in p.motivo and "Sem ficha: U9" in p.motivo
    assert "v_max_pinos_v (U2)" in p.falta and "v_max_alim_v (U3)" in p.falta and "v_ds_max_v (Q1)" in p.falta
    assert all(ref not in x.refs for x in ps.values() if x.estado != "nao_testado" for ref in ("U3", "U9", "Q1"))


def test_dreno_com_o_maximo_na_ficha(tmp_path):
    ps = provas(tmp_path, *base(io={4: "PORTA"}), NMOS("Q1", "BUK9M15-60EX", "CARGA", "PORTA", "GND"), CON("J3", "CARGA", "GND"), TVS("D1", "CARGA", "SMAJ33A"))
    p = ps["Limite do D1 (CARGA)"]
    assert p.estado == "ver" and p.limite == 60 and p.valor == pytest.approx(40.6 + 1.95 * 16) and "Q1 no dreno" in p.como


def test_comparador_entre_duas_tensoes(tmp_path):
    """Com o VEE a -12 V, os 36 V do LM393 são entre as duas alimentações: à massa só ficam 24 V."""
    def lm(vee):
        return peca("U3", "LM393", "Comparator:LM393", {"1": ("", "S"), "2": ("-", "A"), "3": ("+", "B"), "4": ("V-", vee), "8": ("V+", "+12V")})

    assert provas(tmp_path, *base(), lm("GND"), TVS("D1", "+12V", "SMAJ12A"))["Limite do D1 (+12V)"].refs == ["D1", "U2", "U3"]
    ps = provas(tmp_path, *base(), lm("-12V"), TVS("D1", "+12V", "SMAJ12A"))
    assert ps["Limite do D1 (+12V)"].refs == ["D1", "U2"] and "não se compara: U3" in ps["Limite do D1"].motivo


# --- a linha -----------------------------------------------------------------------------------------------------


def test_o_fusivel_e_o_shunt_nao_seguram_a_sobretensao(tmp_path):
    f1 = peca("F1", "2A", "Device:Fuse", {"1": ("", "VIN"), "2": ("", "A")})
    pecas = [J("J1", "VIN"), f1, R("R1", "10m", "A", "+12V"), LDO(entrada="+12V"), ESP({}), R("R9", "10k", "+3V3", "EN")]
    p = provas(tmp_path, *pecas, TVS("D1", "VIN", "SMAJ24A"))["Limite do D1 (VIN)"]
    assert p.estado == "falhou" and p.refs == ["D1", "U2"] and "VIN, A, +12V" in p.como


def test_com_dois_na_linha_conta_o_que_limita_mais_abaixo(tmp_path):
    ps = provas(tmp_path, *base("+5V"), TVS("D1", "+5V", "SMAJ24A"), TVS("D2", "+5V", "SMAJ7.5A"))
    assert "Limite do D1 (+5V)" not in ps
    p = ps["Limite do D2 (+5V)"]
    assert p.estado == "passou" and p.refs == ["D2", "D1", "U2"] and "mais acima e não contam: D1" in p.como


def test_atras_de_uma_resistencia_nao_se_compara(tmp_path):
    ps = provas(tmp_path, *base(io={4: "PERTO"}), CON("J3", "LONGE", "GND"), R("R1", "1k", "LONGE", "PERTO"), TVS("D1", "LONGE", "SMAJ7.5A"))
    assert ps["Limite dos TVS"].estado == "nao_testado" and "atrás de uma resistência" in ps["Limite dos TVS"].motivo


def test_tvs_sem_massa_e_por_montar(tmp_path):
    d2 = TVS("D2", "+12V", "SMAJ24A")
    d2.fields["dnp"] = "yes"
    (p,) = provas(tmp_path, *base(), TVS("D1", "+12V", "SMAJ12A", massa="X"), d2).values()
    assert p.estado == "nao_testado" and p.refs == ["D1"] and "massa" in p.motivo


def test_can_com_um_tvs_de_24_v(tmp_path):
    """NUP2105L: os dois pinos chamam-se «K» e são duas linhas. O TCAN334 aguenta 14 V no CANH e no CANL."""
    u4 = peca("U4", "TCAN334DR", "Interface_CAN_LIN:TCAN334", {"1": ("TXD", "TX"), "2": ("GND", "GND"), "3": ("VCC", "+3V3"), "4": ("RXD", "RX"),
                                                               "5": ("SHDN", "GND"), "6": ("CANL", "L"), "7": ("CANH", "H"), "8": ("STB", "GND")})
    d3 = peca("D3", "NUP2105L", "Power_Protection:NUP2105L", {"1": ("K", "L"), "2": ("K", "H"), "3": ("A", "GND")})
    ps = provas(tmp_path, *base(io={4: "TX", 5: "RX"}), u4, d3, CON("J3", "H", "L", "GND"))
    for net, pino in (("L", "CANL"), ("H", "CANH")):
        p = ps[f"Limite do D3 ({net})"]
        assert (p.estado, p.valor, p.limite) == ("falhou", 29.1, 14.0) and f"U4 {pino}" not in p.motivo and f"no {pino}" in p.motivo
    assert ps["TVS em funcionamento normal"].estado == "nao_testado"  # ninguém dá tensão ao barramento na solução DC


def test_usb_atravessa_o_tvs_e_o_vbus_tem_numeros_proprios(tmp_path):
    """USBLC6-2: a linha entra no pino 1 e sai no 6. No VBUS só há o transil (6,1 V e 0,5 Ω)."""
    d2 = peca("D2", "USBLC6-2SC6", "Power_Protection:USBLC6-2SC6", {
        "1": ("I/O1", "FORA"), "2": ("GND", "GND"), "3": ("I/O2", ""), "4": ("I/O2", ""), "5": ("VBUS", "+5V"), "6": ("I/O1", "DENTRO")})
    ps = provas(tmp_path, *base("+5V", io={4: "DENTRO"}), CON("J2", "FORA", "GND"), d2)
    vbus, dados = ps["Limite do D2 (+5V)"], ps["Limite do D2 (FORA)"]
    assert vbus.estado == "passou" and vbus.valor == pytest.approx(6.1 + 0.5 * 16) and vbus.limite == 15
    assert dados.estado == "ver" and (dados.valor, dados.limite) == (7.2, 3.6)
    assert "só começa a conduzir aos 7,2 V, e o U1 não aguenta mais de 3,6 V no GPIO4. Num pino do MCU" in dados.motivo
    assert ps["D2 em funcionamento normal (+5V)"].limite == 5.25


@pytest.mark.parametrize("cfg", [{}, {"i_pico_a": 5}])
def test_um_pino_do_mcu_fica_a_ver_e_nao_esconde_os_outros(tmp_path, cfg):
    """Os díodos internos do GPIO levam parte da descarga. A alimentação do MCU e os pinos dos outros CIs continuam a falhar."""
    def limite(titulo, *pecas):
        p = provas(tmp_path, *base(io={4: "TX", 5: "RX"}), *pecas, **cfg)[titulo]
        return p.estado, p.valor, p.limite, "Num pino do MCU" in p.motivo

    tvs1 = TVS("D1", "TX", "SMAJ7.5A")
    can = peca("U4", "TCAN334DR", "Interface_CAN_LIN:TCAN334", {"1": ("TXD", "TX"), "2": ("GND", "GND"), "3": ("VCC", "+3V3"), "4": ("RXD", "RX")})
    assert limite("Limite do D1 (TX)", tvs1) == ("ver", 8.77, 3.6, True)
    assert limite("Limite do D1 (TX)", tvs1, can) == ("falhou", 8.77, 5.0, False)  # o TXD do TCAN334 aguenta 5 V
    assert limite("Limite do D1 (+3V3)", TVS("D1", "+3V3", "SMAJ7.5A")) == ("falhou", 8.77, 3.6, False)


def test_um_pino_do_mcu_com_a_corrente_do_pcb_sim(tmp_path):
    """Uma rutura de 3,5 V só passa dos 3,6 V com a corrente: 3,5 V + 0,5 Ω · 2 A = 4,5 V."""
    (tmp_path / "pcbsim-biblioteca").mkdir()
    (tmp_path / "pcbsim-biblioteca" / "x.toml").write_text(
        '[[peca]]\nid = "x"\ntipo = "protecao"\nprioridade = 110\nreconhecer.valor = ["^MEUTVS"]\npinos = { catodo = ["1"], anodo = ["2"] }\n'
        'eletrico = { vbr_v = 3.5, v_rwm_v = 3.3, r_din_ohm = 0.5 }\n')
    pecas = *base(io={4: "TX"}), CON("J3", "TX", "GND"), TVS("D1", "TX", "MEUTVS")
    p = provas(tmp_path, *pecas, i_pico_a=2)["Limite do D1 (TX)"]
    assert p.estado == "ver" and p.valor == pytest.approx(4.5) and "4,5 V" in p.motivo and "3,6 V no GPIO4" in p.motivo and "Num pino do MCU" in p.motivo
    assert provas(tmp_path, *pecas, i_pico_a=0.1)["Limite do D1 (TX)"].estado == "passou"


# --- em funcionamento normal ---------------------------------------------------------------------------------------


@pytest.mark.parametrize("valor, estado, limite", [("SMAJ12A", "passou", 12.0), ("SMAJ11A", "ver", 11.0), ("SMAJ9.0A", "falhou", 10.55)])
def test_nao_pode_conduzir_com_a_tensao_da_linha(tmp_path, valor, estado, limite):
    p = provas(tmp_path, *base(), TVS("D1", "+12V", valor))["D1 em funcionamento normal (+12V)"]
    assert (p.estado, p.valor, p.limite) == (estado, 12.0, limite)


def test_num_sinal_conta_a_maior_tensao_da_solucao_dc(tmp_path):
    """Um divisor de 12 V com um botão: 6 V em repouso e 12 V com ele fechado."""
    ps = provas(tmp_path, *base(), R("R1", "10k", "+12V", "SINAL"), R("R2", "10k", "SINAL", "GND"), BOTAO("SW1", "+12V", "SINAL"), TVS("D1", "SINAL", "SMAJ7.5A"))
    p = ps["D1 em funcionamento normal (SINAL)"]
    assert p.estado == "falhou" and p.valor == pytest.approx(12, abs=0.01) and "SW1 fechado" in p.como


def test_uma_linha_a_zero_nao_prova_nada(tmp_path):
    ps = provas(tmp_path, *base(), R("R2", "10k", "SINAL", "GND"), CON("J3", "SINAL", "GND"), TVS("D1", "SINAL", "SMAJ7.5A"))
    assert ps["TVS em funcionamento normal"].estado == "nao_testado" and not any(t.startswith("D1 em") for t in ps)


def test_tvs_ao_contrario(tmp_path):
    (p,) = provas(tmp_path, *base(), TVS("D1", "GND", "SMAJ12A", massa="+12V")).values()
    assert p.estado == "falhou" and "ao contrário" in p.motivo
    ps = provas(tmp_path, *base(), TVS("D1", "GND", "SMAJ12CA", massa="+12V"))  # um CA conduz igual nos dois sentidos
    assert ps["D1 em funcionamento normal (+12V)"].estado == "passou" and "Limite do D1 (+12V)" in ps
    (p,) = provas(tmp_path, *base(), TVS("D1", "GND", "SMAJ12A", massa="-12V")).values()  # numa linha negativa está certo
    assert p.estado == "nao_testado" and "negativa" in p.motivo


def test_sem_vrwm_na_ficha(tmp_path):
    (tmp_path / "pcbsim-biblioteca").mkdir()
    (tmp_path / "pcbsim-biblioteca" / "x.toml").write_text(
        '[[peca]]\nid = "x"\ntipo = "protecao"\nprioridade = 110\nreconhecer.valor = ["^MEUTVS"]\npinos = { catodo = ["1"], anodo = ["2"] }\neletrico = { vbr_v = 14.5 }\n')
    ps = provas(tmp_path, *base(), TVS("D1", "+12V", "MEUTVS"))
    assert ps["TVS em funcionamento normal"].estado == "nao_testado" and "v_rwm_v" in ps["TVS em funcionamento normal"].falta
    p = ps["Limite do D1 (+12V)"]  # sem r_din_ohm supõe-se 1 Ω, e diz-se
    assert p.estado == "ver" and p.valor == pytest.approx(14.5 + 16) and "1,00 Ω supostos" in p.como and "a ficha não dá o máximo" in p.como
    p = provas(tmp_path, *base(), TVS("D1", "+12V", "MEUTVS"), i_pico_a=2)["Limite do D1 (+12V)"]
    assert p.estado == "ver" and "r_din_ohm" in p.motivo  # com a resistência suposta não se dá por falhado


def test_ficha_do_projeto_so_com_o_modelo_spice(tmp_path):
    """Os números do TVS e se é bidirecional vêm da ficha do pcbsim da mesma peça."""
    (tmp_path / "pcbsim-biblioteca").mkdir()
    (tmp_path / "pcbsim-biblioteca" / "x.toml").write_text(
        '[[peca]]\nid = "x"\ntipo = "protecao"\nprioridade = 110\nreconhecer.valor = ["^SMAJ12CA"]\npinos = { catodo = ["1"], anodo = ["2"] }\n')
    ps = provas(tmp_path, *base(), TVS("D1", "GND", "SMAJ12CA", massa="+12V"))
    assert ps["Limite do D1 (+12V)"].valor == pytest.approx(14.7 + 0.29 * 16) and ps["D1 em funcionamento normal (+12V)"].limite == 12.0


def test_sem_tvs_nao_ha_provas(tmp_path):
    assert not provas(tmp_path, *base())


def test_comparar_reconhece_as_provas_dos_tvs(tmp_path):
    """Com outro TVS e a net com outro nome continuam a ser as mesmas provas; com um TVS sem ficha deixam de se testar."""
    def resultado(vin, valor):
        return testar_placa.testar(ambiente(tmp_path, *base(vin), TVS("D1", vin, valor))).para_dict()

    def do_d1(a, b):
        ds = [d for d in comparar_placa.comparar(a, b).diferencas if d.prova["area"] == "tensao" and d.prova["refs"][:1] == ["D1"]]
        return {(d.tipo, *(x and x["titulo"] for x in (d.antes, d.agora))) for d in ds}

    mau, bom, sem_ficha = resultado("+12V", "SMAJ24A"), resultado("+5V", "SMAJ7.5A"), resultado("+12V", "PESD12")
    limite, normal = "Limite do D1 (+12V)", "D1 em funcionamento normal (+12V)"
    assert do_d1(mau, bom) == {("resolvido", limite, "Limite do D1 (+5V)"), ("valor", normal, "D1 em funcionamento normal (+5V)")}
    assert do_d1(mau, sem_ficha) == {("pior", limite, "Limite dos TVS"), ("pior", normal, "Limite dos TVS")}
    assert do_d1(sem_ficha, mau) == {("pior", "Limite dos TVS", limite), ("novo", None, normal)}


# --- o [tvs] do .pcb_sim e as fichas ---------------------------------------------------------------------------------


@pytest.mark.parametrize("c, texto", [(3, "tabela"), ({"i_pico": 3}, "i_pico"), ({"i_pico_a": 0}, "maior do que 0"), ({"i_pico_a": True}, "maior do que 0"),
                                      ({"i_pico_a": "3"}, "maior do que 0"), ({"i_pico_a": {"D1": -1}}, "maior do que 0")])
def test_tvs_mal_escrito(c, texto):
    with pytest.raises(projeto_sim.ErroPcbSim, match=texto):
        projeto_sim.de_dict({"tvs": c})


@pytest.mark.parametrize("linha, lido", [("i_pico_a = 20", {"i_pico_a": 20}), ("i_pico_a = { D1 = 20, D3 = 5.5 }", {"i_pico_a": {"D1": 20, "D3": 5.5}})])
def test_guardar_nao_perde_o_tvs(tmp_path, linha, lido):
    f = tmp_path / "p.pcb_sim"
    f.write_text(f'formato = "pcb_sim"\nversao = 1\n[tvs]\n{linha}\n', encoding="utf-8")
    cfg = projeto_sim.carregar(f)
    projeto_sim.guardar(cfg)
    assert cfg.tvs == lido == projeto_sim.carregar(f).tvs


def test_corrente_de_uma_referencia_que_nao_existe(tmp_path):
    ps = provas(tmp_path, *base(), TVS("D1", "+12V", "SMAJ12A"), i_pico_a={"D7": 2})
    assert ps["Limite dos TVS"].estado == "ver" and ps["Limite dos TVS"].refs == ["D7"]
    assert "16 A supostos" in ps["Limite do D1 (+12V)"].como
    assert tvs.corrente({"i_pico_a": {"D7": 2}}, "D1") == (esd.I_30NS_A, True)


def test_as_fichas_dos_tvs_sao_coerentes():
    """VRWM < Vbr <= Vbr máximo, em cada valor da ficha."""
    def tabela(p, k):
        v = p.eletrico.get(k)
        return v if isinstance(v, dict) else {"": v}

    vistos = 0
    for p in Biblioteca.carregar().pecas:
        if p.tipo != "protecao" or "vbr_v" not in p.eletrico:
            continue
        assert set(tabela(p, "vbr_v")) == set(tabela(p, "v_rwm_v")), p.id
        for k, vbr in tabela(p, "vbr_v").items():
            assert tabela(p, "v_rwm_v")[k] < vbr <= (tabela(p, "vbr_max_v").get(k) or vbr) < 1.12 * vbr, (p.id, k)
            vistos += 1
    assert vistos >= 46
