"""Netlist SPICE pelo cobre (netlist_spice.py) e a mesma placa no ngspice e no dc.py."""

from pathlib import Path

import pytest

from pcbsim import biblioteca, cli, kicad, netlist_spice, spice

EX = Path(__file__).resolve().parent.parent / "examples"


def _ns(alvo, niveis=None, fechados=None):
    cfg, sch, pcb, _, usar = cli.carregar_projeto(alvo)
    amb, _, _, usada = cli._build(kicad.load(sch, use_kicad_cli=False), sch, usar, cfg, pcb)
    ns = netlist_spice.gerar(usada, biblioteca.Biblioteca.carregar(sch.parent), amb, amb.dc.rails, niveis, fechados)
    return amb, ns


def test_nomes_dos_nos():
    assert netlist_spice._no("GND") == "0" and netlist_spice._no("/LED_STATUS") == "LED_STATUS"
    assert netlist_spice._no("Net-(D1-A)") == "Net_D1_A" and netlist_spice._no("+5V") == "n5V"


def test_netlist_do_exemplo_sem_mcu():
    _, ns = _ns(EX / "sem-mcu" / "sem-mcu.pcb_sim", fechados={"SW2": True})
    t = ns.texto
    # Os contactos seguem o módulo da tensão na bobina (sem polaridade).
    assert "RK1_bob BOBINA 0 70" in t and "BK1_ctl ctl_K1 0 V=abs(V(BOBINA,0))" in t and "SK1_no n5V CARGA ctl_K1 0 SW_K1_no" in t
    assert ".param fechado_SW2=1" in t and ".param fechado_SW1=0" in t and "VJ1 n5V 0 DC 5" in t
    assert ns.controlos == {"SW1": "VCTL_SW1", "SW2": "VCTL_SW2"} and not ns.omitidos
    assert all(o == "ficha" for o in ns.origem.values())


def test_reles_omite_o_que_nao_tem_modelo_e_liga_os_gpios():
    _, ns = _ns(EX / "reles-4-canais", niveis={21: "0", 19: "1"})
    assert "U2" in ns.omitidos and ns.gpios == {19: "VGPIO19", 21: "VGPIO21"}
    assert "VGPIO19 gpio19 0 DC 3.3" in ns.texto and "FU5 " in ns.texto  # o opto: a luz como fonte de corrente
    _, ext = _ns(EX / "reles-4-canais")
    assert not ext.gpios


def test_campos_sim_do_kicad_e_modelo_do_fabricante(tmp_path):
    from pcbsim.board import Ambiente
    from pcbsim.netlist import Component, Netlist, Pin

    lib = tmp_path / "d.lib"
    lib.write_text(".subckt MEUDIODO A K\nD1 A K DX\n.model DX D(IS=1e-12)\n.ends\n")
    d = Component("D1", "MEU", "Device:D", fields={"Sim.Device": "SUBCKT", "Sim.Library": "d.lib", "Sim.Name": "MEUDIODO",
                                                  "Sim.Pins": "1=K 2=A"})
    d.pins = {"1": Pin("1", "K", "GND"), "2": Pin("2", "A", "/X")}
    r = Component("R1", "1k", "Device:R")
    r.pins = {"1": Pin("1", "", "+5V"), "2": Pin("2", "", "/X")}
    q = Component("Q1", "BC817", "Device:Q_NPN_BEC")
    q.pins = {"1": Pin("1", "B", "/X"), "2": Pin("2", "E", "GND"), "3": Pin("3", "C", "/X")}
    nl = Netlist(components={c.ref: c for c in (d, r, q)})
    ficha = {"id": "BC817-fab", "tipo": "npn", "prioridade": 500, "reconhecer": {"valor": ["BC817"]},
             "pinos": {"b": ["B", "1"], "e": ["E", "2"], "c": ["C", "3"]},
             "spice": {"modelo": "QFAB", "elemento": "Q", "pinos": ["c", "b", "e"]}}
    bib = biblioteca.Biblioteca.carregar(tmp_path, extras=[ficha])
    ns = netlist_spice.gerar(nl, bib, Ambiente(None, [], []), {"+5V": 5.0, "GND": 0.0}, pasta=tmp_path)
    assert f'.include "{lib}"' in ns.texto and "XD1 X 0 MEUDIODO" in ns.texto
    assert "QQ1 X X 0 QFAB" in ns.texto
    assert ns.origem == {"D1": "Sim.*", "Q1": "fabricante", "R1": "ficha"}


# Nets quase soltas (ex.: o reset automático do reles-4-canais, cujo CH340 fica de fora, ou a
# base de um transístor com o opto apagado e sem resistência para a massa) só têm junções sem
# corrente: cada modelo, e cada versão do ngspice, põe-nas onde calha (a base do Q3 dá 0,50 V no
# ngspice 42 e -0,04 V no 47). Encontram-se correndo a mesma netlist com I_SONDA a entrar em cada
# nó: numa net com quem a imponha, a tensão quase não mexe (10 kΩ · 10 nA = 0,1 mV); numa quase
# solta (R de Thévenin > MEXE_SOLTA_V / I_SONDA = 2 MΩ), mexe.
I_SONDA = "10n"
MEXE_SOLTA_V = 0.02


def _com_sondas(texto: str, nos) -> str:
    return texto + "\n" + "\n".join(f"ISONDA{i} 0 {no} DC {I_SONDA}" for i, no in enumerate(sorted(set(nos)))) + "\n"
needs_ngspice = pytest.mark.skipif(not spice.disponivel(), reason="sem libngspice")


@needs_ngspice
@pytest.mark.parametrize("alvo,niveis,fechados", [
    (EX / "sem-mcu" / "sem-mcu.pcb_sim", {}, {"SW1": True, "SW2": True}),
    (EX / "blink" / "blink.pcb_sim", {2: "1"}, {}),
    (EX / "reles-4-canais", {21: "0", 19: "1", 18: "0", 5: "1"}, {}),
])
def test_ngspice_da_o_mesmo_que_o_dc(alvo, niveis, fechados):
    amb, ns = _ns(alvo, niveis, fechados)
    sp = spice.Ngspice.carregar()
    r = sp.correr(ns.texto, "op")
    r_sonda = sp.correr(_com_sondas(ns.texto, [no for no in ns.nos.values() if no != "0"]), "op")
    sol = amb.dc.resolver(niveis, None, None, fechados)
    comparadas = 0
    for net, no in ns.nos.items():
        vd = sol.tensao(net)
        if no == "0" or vd is None:
            continue
        vs = r[no][0]
        if abs(vs - r_sonda[no][0]) > MEXE_SOLTA_V:  # quase solta: não há valor certo para comparar
            continue
        # Os transístores têm modelos diferentes (Vbe fixo no dc.py, IS no SPICE): 0,1 V de folga.
        assert vs == pytest.approx(vd, abs=0.1), net
        comparadas += 1
    assert comparadas >= 3
    if "sem-mcu" in str(alvo):
        assert r["CARGA"][0] > 4.9  # o relé fechou pela bobina


def test_valores_si_do_kicad(tmp_path):
    """No KiCad "1M" é um mega e "4k7" são 4,7 kΩ; o SPICE lia 1 mΩ e 4 kΩ. Um condensador sem unidade fica de fora."""
    from pcbsim.board import Ambiente
    from pcbsim.netlist import Component, Netlist, Pin

    def comp(ref, valor, lib, a, b, **campos):
        return Component(ref, valor, lib, pins={"1": Pin("1", "", a), "2": Pin("2", "", b)}, fields=campos)

    nl = Netlist({c.ref: c for c in (
        comp("R1", "1M", "Device:R", "+5V", "/A", **{"Sim.Device": "R"}), comp("R2", "x", "Device:R", "/A", "GND", **{"Sim.Device": "R", "Sim.Params": "r=4k7"}),
        comp("C1", "2u2", "Device:C", "/A", "GND", **{"Sim.Device": "C"}), comp("C2", "2(CL-Cs)", "Device:C", "/A", "GND"), comp("C3", "10UF/16V", "Device:C", "/A", "GND"),
        comp("V1", "3V3", "Simulation_SPICE:VDC", "/B", "GND", **{"Sim.Device": "V", "Sim.Type": "DC"}))})
    ns = netlist_spice.gerar(nl, biblioteca.Biblioteca.carregar(), Ambiente(None, [], []), {"+5V": 5.0, "GND": 0.0})
    for linha in ("RR1 n5V A 1e+06", "RR2 A 0 4700", "CC1 A 0 2.2e-06", "CC3 A 0 1e-05", "VV1 B 0 DC 3.3"):
        assert linha in ns.texto
    assert "CC2" not in ns.texto and "não consigo ler o valor" in ns.omitidos["C2"]


def _placa_com_fonte(dev, valor, pinos="", params="", enable="1", retorno="GND"):
    from pcbsim.board import Ambiente
    from pcbsim.netlist import Component, Netlist, Pin

    def terminais(a, b):
        return {"1": Pin("1", "", a), "2": Pin("2", "", b)}

    fonte = Component("X1", valor, f"Simulation_SPICE:{dev}DC", pins=terminais("/A", retorno),
                      fields={"Sim.Device": dev, "Sim.Type": "DC", "Sim.Params": params,
                              "Sim.Pins": pinos, "Sim.Enable": enable})
    pecas = [fonte, Component("R1", "1k", "Device:R", pins=terminais("/A", "GND"))]
    if retorno != "GND":
        pecas.append(Component("R2", "1k", "Device:R", pins=terminais(retorno, "GND")))
    return Netlist({c.ref: c for c in pecas}), biblioteca.Biblioteca.carregar(), Ambiente(None, [], []), {"GND": 0.0}


@pytest.mark.parametrize("dev,valor,params,volts", [
    ("V", "5", "", 5.0), ("V", "VDC", "dc=-3V3", -3.3), ("V", "2mil", "", 50.8e-6),
    ("I", "2m", "", -2.0), ("I", "IDC", "dc=250uA", -0.25), ("I", "-2e-3", "", 2.0),
])
def test_fonte_do_kicad_na_solucao_dc(dev, valor, params, volts):
    from pcbsim import dc

    placa = dc.construir(*_placa_com_fonte(dev, valor, params=params))
    sol = placa.resolver()
    assert sol.convergiu and sol.tensao("/A") == pytest.approx(volts)
    assert sol.componentes["X1"]["i_a"] == pytest.approx(-volts / 1000)
    assert sol.componentes["R1"]["p_w"] == pytest.approx(volts ** 2 / 1000)
    assert all(el.ref != "X1" for el in placa.sem_energia())


@needs_ngspice
@pytest.mark.parametrize("dev,valor", [("V", "5"), ("I", "2m")])
@pytest.mark.parametrize("pinos", ["1=+ 2=-", "1=- 2=+"])
@pytest.mark.parametrize("retorno", ["GND", "/B"])
def test_fonte_do_kicad_da_o_mesmo_em_dc_e_no_ngspice(dev, valor, pinos, retorno):
    from pcbsim import dc

    dados = _placa_com_fonte(dev, valor, pinos, retorno=retorno)
    ns = netlist_spice.gerar(*dados)
    resultado = spice.Ngspice.carregar().correr(ns.texto, "op")
    sol = dc.construir(*dados).resolver()
    assert sol.convergiu and ns.origem["X1"] == "Sim.*"
    for net in ["/A"] + (["/B"] if retorno != "GND" else []):
        # No ngspice os 10 GΩ de rshunt em paralelo com 1 kΩ tiram 0,2 µV aos 2 V.
        assert sol.tensao(net) == pytest.approx(resultado[ns.nos[net]][0], abs=1e-6)


@pytest.mark.parametrize("dev", ["V", "I"])
def test_fonte_do_kicad_desativada(dev):
    from pcbsim import dc

    dados = _placa_com_fonte(dev, "1m", enable="0")
    assert "X1" in netlist_spice.gerar(*dados).omitidos
    placa = dc.construir(*dados)
    assert "X1" not in placa.elementos and placa.resolver().tensao("/A") == 0


def test_fonte_de_tensao_entre_duas_nets_e_corrente_do_rail():
    from pcbsim import dc

    nl, bib, amb, rails = _placa_com_fonte("V", "2", retorno="/B")
    # O + da fonte está no rail de 5 V. O outro terminal fica a 3 V, com 3 mA em R2.
    placa = dc.construir(nl, bib, amb, {**rails, "/A": 5.0})
    placa.gpio_net[0] = "/B"
    sol = placa.resolver()
    assert sol.convergiu and sol.tensao("/B") == pytest.approx(3.0)
    assert sol.rth["/B"] == pytest.approx(0)
    assert sol.componentes["X1"]["i_a"] == pytest.approx(0.003)
    assert sol.i_rails["/A"] == pytest.approx(0.008)  # 5 mA em R1 e 3 mA pela fonte


def _led_no_rail(tmp_path, tensao, com_fonte=True):
    from placas import J, LED, R, ambiente, peca
    from pcbsim.projeto_sim import ConfigSim

    cfg = ConfigSim(nome="teste", externos=[{"id": "J1", "tipo": "fonte", "conector": "J1.1", "parametros": {"tensao_v": tensao}}])
    pecas = [J("J1", "+5V"), R("R1", "330", "+5V", "A"), LED("D1", "A", "GND")]
    if com_fonte:
        pecas.append(peca("V1", "5", "Simulation_SPICE:VDC", {"1": ("+", "+5V"), "2": ("-", "GND")}, **{"Sim.Device": "V"}))
    return ambiente(tmp_path, *pecas, cfg=cfg)


def test_fonte_de_tensao_em_conflito_com_rails_fixos(tmp_path):
    amb, sem = _led_no_rail(tmp_path, 5.1), _led_no_rail(tmp_path, 5.1, com_fonte=False)
    sol = amb.dc.resolver()
    assert sol.convergiu and sol.tensao("+5V") == pytest.approx(5.1)
    assert sol.componentes["D1"]["i_a"] > 1e-3
    assert sol.componentes["D1"]["i_a"] == pytest.approx(sem.dc.resolver().componentes["D1"]["i_a"])
    assert any(a.refs == ["V1"] and "5 V" in a.mensagem and "5.1 V" in a.mensagem for a in amb.avisos)
    for tensao in (4.99, 0.0, 5.0):
        sol = amb.dc.resolver(tensoes={"+5V": tensao})
        assert sol.convergiu and sol.tensao("+5V") == tensao
        if tensao == 5.0:
            assert not sol.avisos
        else:
            assert len(sol.avisos) == 1 and f"{tensao:g} V" in sol.avisos[0].mensagem


def test_aviso_quando_a_tensao_do_rail_muda(tmp_path):
    from pcbsim.sim import Preparacao

    sim = Preparacao(_led_no_rail(tmp_path, 5.0), None)
    eventos = []
    sim.listeners.append(eventos.append)
    for v in (4.99, 4.98, 0.0, 5.0, 5.1):
        sim.energia.tensoes["+5V"] = v
        sim.passo_circuito()
        led = next(c for c in sim.snapshot()["perifericos"] if c["ref"] == "D1")
        assert led["aceso"] == (v > 0)
    # Um aviso no início de cada conflito, não um por passo do circuito.
    avisos = [e.dados["motivo"] for e in eventos if e.tipo == "sistema" and e.dados.get("aviso")]
    assert len(avisos) == 2 and "4.99 V" in avisos[0] and "5.1 V" in avisos[1]


@pytest.mark.parametrize("campos", [{}, {"Sim.Enable": "0"}])
def test_sim_enable_nao_retira_uma_resistencia_da_placa(campos):
    from placas import R, netlist
    from pcbsim import dc, eletrico
    from pcbsim.board import Ambiente

    nl = netlist(R("R1", "1k", "+5V", "M"), R("R2", "1k", "M", "GND", **campos))
    bib = biblioteca.Biblioteca.carregar()
    rails = {"+5V": 5.0, "GND": 0.0}
    sol = dc.construir(nl, bib, Ambiente(None, [], []), rails).resolver()
    assert sol.convergiu and sol.tensao("M") == pytest.approx(2.5)
    circ = eletrico._build(nl, bib, ["M"], rails, "", False)
    ctx, ok = eletrico.solve(circ.elementos, circ.nos, rails)
    assert ok and ctx.v("M") == pytest.approx(2.5)


def test_fonte_dc_no_circuito_do_gpio():
    from pcbsim import eletrico

    nl, bib, _, rails = _placa_com_fonte("I", "IDC", params="dc=2m", pinos="1=- 2=+")
    circ = eletrico._build(nl, bib, ["/A"], rails, "", False)
    ctx, ok = eletrico.solve(circ.elementos, circ.nos, rails)
    assert ok and ctx.v("/A") == pytest.approx(2.0)
    assert "X1" not in circ.nao_reconhecidos


def test_so_a_fonte_dc_lida_deixa_de_ser_peca_sem_ficha(tmp_path):
    nl, *_ = _placa_com_fonte("V", "5")
    amb, *_ = cli._build(nl, tmp_path / "fonte.kicad_sch", False)
    assert "X1" not in amb.nao_reconhecidas
    assert not any("sem ficha" in a.mensagem and "X1" in a.mensagem for a in amb.avisos)
    assert amb.dc.resolver().tensao("/A") == pytest.approx(5)
    nl.components["X1"].value = "VDC"
    amb, *_ = cli._build(nl, tmp_path / "fonte.kicad_sch", False)
    assert "X1" in amb.nao_reconhecidas and "X1" not in amb.dc.elementos


@pytest.mark.parametrize("campo,valor", [("Sim.Type", "PULSE"), ("Sim.Pins", "1=+")])
def test_fonte_transitoria_ou_com_pinos_incompletos_nao_entra_em_dc(campo, valor):
    from pcbsim import dc

    dados = _placa_com_fonte("V", "5")
    dados[0].components["X1"].fields[campo] = valor
    assert "X1" not in dc.construir(*dados).elementos
    assert "X1" not in netlist_spice.gerar(*dados).origem


def _fonte_de_corrente(tipo="DC", params="", pinos="1=+ 2=-"):
    from pcbsim.board import Ambiente
    from pcbsim.netlist import Component, Netlist, Pin

    i = Component("I1", "2m", "Simulation_SPICE:IDC", pins={"1": Pin("1", "", "GND"), "2": Pin("2", "", "/A")},
                  fields={"Sim.Device": "I", "Sim.Type": tipo, "Sim.Params": params, "Sim.Pins": pinos})
    r = Component("R1", "1k", "Device:R", pins={"1": Pin("1", "", "/A"), "2": Pin("2", "", "GND")},
                  fields={"Sim.Device": "R"})
    return netlist_spice.gerar(Netlist({"I1": i, "R1": r}), biblioteca.Biblioteca.carregar(), Ambiente(None, [], []), {"GND": 0.0})


def test_fonte_de_corrente_dc_do_kicad():
    ns = _fonte_de_corrente()
    assert "II1 0 A DC 0.002" in ns.texto.splitlines()
    assert ns.origem["I1"] == "Sim.*" and not ns.avisos
    # O parâmetro dc prevalece sobre o valor da peça e Sim.Pins inverte o sentido.
    ns = _fonte_de_corrente("", "dc=250uA", "1=- 2=+")
    assert "II1 A 0 DC 0.00025" in ns.texto.splitlines()
    assert "II1 0 A DC -0.0025" in _fonte_de_corrente(params="dc=-2m5").texto.splitlines()
    assert "II1 " not in _fonte_de_corrente(pinos="1=+").texto
    ns = _fonte_de_corrente("PULSE", "dc=1m")
    assert "II1 " not in ns.texto
    assert any("Sim.Device I ainda não é lido" in aviso for aviso in ns.avisos)


def _fonte_dc_kicad(dev, valor, params=""):
    from pcbsim.board import Ambiente
    from pcbsim.netlist import Component, Netlist, Pin

    def peca(ref, valor, lib, a, b, **campos):
        return Component(ref, valor, lib, pins={"1": Pin("1", "", a), "2": Pin("2", "", b)}, fields=campos)

    x = peca("X1", valor, f"Simulation_SPICE:{dev}DC", "/A", "GND",
             **{"Sim.Device": dev, "Sim.Type": "DC", "Sim.Params": params})
    r = peca("R1", "1k", "Device:R", "/B", "GND", **{"Sim.Device": "R"})
    v = peca("V2", "5", "Simulation_SPICE:VDC", "/B", "GND",
             **{"Sim.Device": "V", "Sim.Type": "DC"})
    return netlist_spice.gerar(Netlist({c.ref: c for c in (x, r, v)}), biblioteca.Biblioteca.carregar(),
                               Ambiente(None, [], []), {"GND": 0.0})


@pytest.mark.parametrize("dev,valor,params,lido", [
    ("V", "VDC", "", "VDC"),
    ("I", "IDC", "", "IDC"),
    ("V", "5", "dc=VDC", "VDC"),
    ("I", "2m", "dc=IDC", "IDC"),
    ("V", "", "", ""),
])
def test_fonte_dc_sem_valor_numerico(dev, valor, params, lido):
    ns = _fonte_dc_kicad(dev, valor, params)
    assert not any(l.startswith(dev + "X1 ") for l in ns.texto.splitlines())
    assert "X1" in ns.omitidos and "X1" not in ns.origem
    assert any("X1" in a and repr(lido) in a and "dc=" in a and "Sim.Params" in a for a in ns.avisos)
    assert "RR1 B 0 1000" in ns.texto and "VV2 B 0 DC 5" in ns.texto


@pytest.mark.parametrize("dev,valor,params,esperado", [
    ("V", "3V3", "", "3.3"),
    ("V", "-3V3", "", "-3.3"),
    ("I", "IDC", "dc=2m", "0.002"),
    ("I", "5", "", "5"),          # Ampere sem sufixo: o valor_si não o lê.
    ("I", "-2e-3", "", "-2e-3"),  # Notação científica aceite pelo ngspice.
    ("V", "2mil", "", "2mil"),    # Sufixo próprio do SPICE.
])
def test_fonte_dc_com_valor_numerico(dev, valor, params, esperado):
    ns = _fonte_dc_kicad(dev, valor, params)
    assert f"{dev}X1 A 0 DC {esperado}" in ns.texto.splitlines()
    assert ns.origem["X1"] == "Sim.*" and "X1" not in ns.omitidos and not ns.avisos


@needs_ngspice
@pytest.mark.parametrize("dev", ["V", "I"])
def test_fonte_dc_invalida_nao_impede_ngspice(dev):
    ns = _fonte_dc_kicad(dev, dev + "DC")
    resultado = spice.Ngspice.carregar().correr(ns.texto, "op")
    assert resultado["B"][0] == pytest.approx(5)


@needs_ngspice
@pytest.mark.parametrize("pinos,volts", [("1=+ 2=-", 2.0), ("1=- 2=+", -2.0)])
def test_fonte_de_corrente_no_ngspice(pinos, volts):
    """2 mA numa resistência de 1 kΩ. Inverter os pinos da fonte troca o sinal da tensão."""
    ns = _fonte_de_corrente(pinos=pinos)
    resultado = spice.Ngspice.carregar().correr(ns.texto, "op")
    assert resultado["A"][0] == pytest.approx(volts)


@pytest.mark.skipif(not spice.disponivel(), reason="sem a libngspice")
@pytest.mark.parametrize("fechados", [{}, {"SW1.1": True}, {"SW1.2": True}, {"SW2": True}, {"SW3": True}])
def test_interruptores_de_varios_contactos_dao_o_mesmo(tmp_path, fechados):
    """Um DIP de duas posições, um comutador e um comutador duplo: o ngspice e a solução DC da placa."""
    from placas import J, R, ambiente, peca, spice_de

    nets = ("A", "B", "C1", "C3", "D1", "D3", "D4", "D6")
    pecas = [J("J1", "+5V"),
             peca("SW1", "SW_DIP_x02", "Switch:SW_DIP_x02", {"1": ("", "+5V"), "2": ("", "+5V"), "3": ("", "B"), "4": ("", "A")}),
             peca("SW2", "SW_SPDT", "Switch:SW_SPDT", {"1": ("A", "C1"), "2": ("B", "+5V"), "3": ("C", "C3")}),
             peca("SW3", "SW_DPDT", "Switch:SW_DPDT_x2", {"1": ("A", "D1"), "2": ("B", "+5V"), "3": ("C", "D3"),
                                                          "4": ("A", "D4"), "5": ("B", "+5V"), "6": ("C", "D6")}),
             *(R(f"R{i}", "10k", n, "GND") for i, n in enumerate(nets, 1))]
    amb = ambiente(tmp_path, *pecas)
    ns = spice_de(amb, *pecas, fechados=fechados)
    v, sol = spice.Ngspice.carregar().correr(ns.texto, "op"), amb.dc.resolver({}, fechados=fechados)
    assert [v[ns.no(n).lower()][-1] for n in nets] == pytest.approx([sol.nets[n] or 0.0 for n in nets], abs=0.02)
    assert sum((sol.nets[n] or 0.0) > 4.9 for n in nets) == 3 + ("SW1.1" in fechados or "SW1.2" in fechados)


@pytest.mark.skipif(not spice.disponivel(), reason="sem a libngspice")
def test_recorte_so_com_uma_alimentacao():
    """A ponta do osciloscópio numa alimentação (+3V3): fica uma fonte com a tensão dela."""
    amb, ns = _ns(EX / "reles-4-canais", niveis={21: "0"})
    r = netlist_spice.recortar(ns, {"/+3.3V"} & set(ns.rigidas) or {sorted(ns.rigidas)[0]}, dict.fromkeys(ns.rigidas, 3.21))
    net = next(iter(r.recorte))
    assert spice.Ngspice.carregar().correr(r.texto, "op")[r.no(net).lower()][-1] == pytest.approx(3.21)
