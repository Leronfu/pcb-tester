"""`testar_placa.py`: cada verificação diz se passou, falhou ou não se fez, e nenhum aviso se perde."""

import json
import shutil
import time
import urllib.request
from pathlib import Path

import pytest

from placas import ESP, J, LDO, LED, NMOS, NPN, R, RELE, ambiente, com_pcb, peca, pista
from pcbsim import cli, comparar_placa, dc, espaco, kicad, servidor_mcp, testar, testar_placa
from pcbsim.biblioteca import Biblioteca
from pcbsim.board import Periferico

EXEMPLOS = Path(__file__).parent.parent / "examples"


def provas(r, estado=None, area=None, ref=None):
    return [p for p in r.provas if (estado is None or p.estado == estado) and (area is None or p.area == area) and (ref is None or ref in p.refs)]


def C(ref, a, b, valor="10u"):
    return peca(ref, valor, "Device:C", {"1": ("", a), "2": ("", b)})


def base(io=None, *pecas, vin="+5V"):
    return [J("J1", vin), LDO(entrada=vin), ESP(io or {}), R("R9", "10k", "+3V3", "EN"), *pecas]


def exemplo(nome):
    cfg, sch, pcb, _, usar = cli.carregar_projeto(EXEMPLOS / nome)
    return cli._build(kicad.load(sch, use_kicad_cli=False), sch, usar, cfg, pcb)[0]


def test_uma_placa_boa_diz_o_que_mediu_e_o_que_ficou_por_testar(tmp_path):
    r = testar_placa.testar(ambiente(tmp_path, *base({2: "A"}, R("R1", "330", "A", "B"), LED("D1", "B", "GND"), C("C1", "+3V3", "GND"))))
    assert not r.falhou, r.texto()
    d1 = next(p for p in provas(r, "passou", "corrente", "D1"))
    assert d1.unidade == "A" and 0.003 < d1.valor < 0.005 and d1.limite == 0.025 and d1.margem_pct > 80
    assert provas(r, "passou", "tensao", "U2")[0].limite == 15.0
    assert "acende com o GPIO2 a 1" in provas(r, "passou", "circuito", "D1")[0].motivo
    # Sem PCB, sem comparar condensadores e sem correr o firmware: diz-se.
    titulos = {p.titulo for p in provas(r, "nao_testado")}
    assert {"Ligações da PCB", "Tensão dos condensadores", "Funcionamento", "Wi-Fi e Bluetooth", "Distâncias de isolamento"} <= titulos
    assert "ficaram por testar" in r.veredicto()
    assert all(p.motivo for p in r.provas) and json.dumps(r.para_dict())


def test_o_calor_mostra_a_conta(tmp_path):
    amb = ambiente(tmp_path, *base({}, R("R1", "330", "+5V", "GND", )))
    r = testar_placa.testar(amb)
    for p in provas(r, area="calor"):
        if p.valor is None:
            continue
        d, f = amb.medidas["temperaturas"][p.titulo], amb.termica.fichas[p.titulo]
        assert p.valor == pytest.approx(amb.termica.t_ambiente + d["p_w"] * f.theta_ja + d.get("vizinhos_c", 0))
        assert "°C/W" in p.como


@pytest.mark.parametrize("pecas, area, ref", [
    (base(vin="+24V"), "tensao", "U2"),  # acima dos 15 V do AMS1117
    (base({2: "A"}, R("R1", "10", "A", "B"), LED("D1", "B", "GND")), "corrente", "D1"),
    (base({2: "A"}, R("R1", "330", "A", "B"), LED("D1", "GND", "B")), "circuito", "D1"),  # ao contrário
])
def test_o_que_falha_aparece_uma_vez_e_na_area_certa(tmp_path, pecas, area, ref):
    r = testar_placa.testar(ambiente(tmp_path, *pecas))
    assert r.falhou and provas(r, "falhou", area, ref), r.texto()
    assert not provas(r, "passou", area, ref) or area == "corrente"
    motivos = [p.motivo for p in provas(r, "falhou")]
    assert len(motivos) == len(set(motivos))


@pytest.mark.parametrize("fazer", [
    lambda t: ambiente(t, *base(vin="+24V")),
    lambda t: ambiente(t, *base({2: "A"}, LED("D1", "A", "GND"))),
    lambda t: ambiente(t, *base({2: "A"}, R("R1", "1k", "A", "B"), NPN("Q1", "BC547", "K", "B", "GND"), RELE("K1", "+5V", "K", "X", "Y"))),
    lambda t: ambiente(t, ESP({2: "A"}), R("R1", "330", "A", "B"), LED("D1", "B", "GND")),
    *(lambda t, n=n: exemplo(n) for n in ("blink", "estacao", "reles-4-canais", "sem-mcu", "pisca-555", "potenciometro")),
])
def test_nenhum_erro_nem_aviso_se_perde(tmp_path, fazer):
    amb = fazer(tmp_path)
    r = testar_placa.testar(amb)
    for a in amb.avisos:
        quer = {"erro": {"falhou"}, "aviso": {"ver", "falhou"}}.get(a.gravidade)
        if quer is None:
            continue
        assert any(p.motivo == a.mensagem and p.estado in quer for p in r.provas), a.mensagem
    assert r.falhou == any(a.gravidade == "erro" for a in amb.avisos)


def test_uma_peca_que_nao_se_conhece_ou_sem_maximo_nao_passa(tmp_path):
    estranha = peca("U7", "XPTO123", "Lib:XPTO123", {"1": ("VCC", "+5V"), "2": ("GND", "GND"), "3": ("SDA", "S")})
    r = testar_placa.testar(ambiente(tmp_path, *base({}, estranha, NPN("Q1", "Q_NPN_BCE", "+5V", "S", "GND"))))
    assert not provas(r, "passou", ref="U7") and provas(r, "nao_testado", ref="U7")


def test_uma_corrente_nula_nao_e_uma_prova():
    """O LED de um 555: a solução DC não o acende e um "0 mA, abaixo do máximo" dava-o por testado."""
    r = testar_placa.testar(exemplo("pisca-555"))
    assert not provas(r, "passou", "corrente", "D1") and provas(r, "nao_testado", "corrente", "D1") and provas(r, "nao_testado", "circuito", "D1")
    assert "Falta o consumo de U1" in provas(r, area="corrente", ref="J1")[0].motivo  # o do 555 não está na solução DC


def _can(vcc="+3V3"):
    return peca("U4", "TCAN334DR", "Interface_CAN_LIN:TCAN334", {"1": ("TXD", "TX"), "2": ("GND", "GND"), "3": ("VCC", vcc), "4": ("RXD", "RX"),
                                                                "6": ("CANL", "L"), "7": ("CANH", "H")}, "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm")


def test_uma_ficha_so_com_o_modelo_nao_esconde_os_limites(tmp_path):
    """A ficha do projeto ganha à do pcbsim, mas os máximos que ela não traz vêm dela; os que traz mandam."""
    pasta = tmp_path / "pcbsim-biblioteca"
    pasta.mkdir()
    ficha = '[[peca]]\nid = "TCAN334DR"\ntipo = "ci"\nprioridade = 110\nreconhecer.valor = ["^TCAN334"]\npinos = { vcc = ["VCC"], gnd = ["GND"] }\n'
    limites = []
    for extra in ("", "eletrico = { v_max_alim_v = 3.0 }\n"):
        (pasta / "x.toml").write_text(ficha + extra, encoding="utf-8")
        r = testar_placa.testar(ambiente(tmp_path, *base({4: "TX", 5: "RX"}, _can())))
        (p,) = [p for p in provas(r, area="tensao", ref="U4") if "alimentação" in p.titulo]
        limites.append((p.limite, p.estado))
    assert limites == [(5.0, "passou"), (3.0, "falhou")]


def test_o_consumo_de_um_ci_aquece_o(tmp_path):
    amb = ambiente(tmp_path, *base({4: "TX", 5: "RX"}, _can()))
    sol = amb.dc.resolver({})
    assert sol.componentes["U4"]["p_w"] == pytest.approx(3.3 * 0.0197, rel=0.02)
    assert [p.estado for p in provas(testar_placa.testar(amb), area="calor", ref="U4")] == ["passou"]


def test_a_carga_de_fora_faz_falta_e_diz_se_qual(tmp_path):
    """Um MOSFET que só comanda uma bobina de fora: sem ela, não passa corrente; com `r_bobina_ohm`, V/R."""
    j2 = peca("J2", "Conn", "Connector:Conn_01x02", {"1": ("", "BOB"), "2": ("", "SDC")})
    q1 = NMOS("Q1", "BUK9M15-60EX", "BOB", "PORTA", "GND")
    det = {"saida_pre": "J2.1", "sdc": "J2.2", "acumulador_v": 400.0}
    estados = []
    for extra in ({}, {"r_bobina_ohm": 100.0}):
        amb = ambiente(tmp_path, *base({4: "PORTA"}, j2, q1))
        amb.perifericos += [Periferico("pre_carga", "TS", -1, "", "", detalhes={**det, **extra}),
                            Periferico("analogico", "SDC", -1, "", "", conector="J2.2", detalhes={"tensao_max_v": 12.0})]
        if not any(p.gpio == 4 for p in amb.perifericos):
            amb.perifericos.append(Periferico("sinal", "PORTA", 4, "alto", "PORTA"))
        dc.avisos_correntes(amb.dc, amb, Biblioteca.carregar())
        (p,) = provas(testar_placa.testar(amb), area="corrente", ref="Q1")
        estados.append((p.estado, p.valor))
        assert extra or ("J2.1" in p.falta or "r_bobina_ohm" in p.falta)
    assert estados[0][0] == "nao_testado" and estados[1] == ("passou", pytest.approx(0.12, rel=0.02))


def test_os_cenarios_a_correr_dizem_quantos_faltam(tmp_path):
    amb = ambiente(tmp_path, *base())
    m = [next(p.motivo for p in testar_placa.testar(amb, ["a", "b"], [], a_correr=x).provas if p.titulo == "Cenários") for x in (True, False)]
    assert "a correr: faltam 2 de 2" in m[0] and "Há 2 por correr" in m[1]


def test_sem_alimentacao_nao_se_mede_o_resto(tmp_path):
    amb = ambiente(tmp_path, ESP({2: "A"}), R("R1", "330", "A", "B"), LED("D1", "B", "GND"))
    assert amb.alimentacao
    r = testar_placa.testar(amb)
    assert not provas(r, "passou", "corrente") and not provas(r, "passou", "calor") and not provas(r, "passou", "circuito")
    assert r.falhou and any("não tem alimentação" in p.motivo for p in provas(r, "nao_testado", "corrente"))


def test_o_cobre(tmp_path):
    pecas = [J("J1", "+5V"), R("R1", "1k", "+5V", "GND")]
    onde = {"J1": {"1": (0, 0), "2": (0, 10)}, "R1": {"1": (20, 0), "2": (20, 10)}}
    ligada = com_pcb(tmp_path, pecas, onde, pista("+5V", 0.3, (0, 0), (20, 0)), pista("GND", 0.3, (0, 10), (20, 10)))
    r = testar_placa.testar(ligada)
    assert {"Ligações da PCB", "Pistas e vias"} <= {p.titulo for p in provas(r, "passou", "cobre")}
    r = testar_placa.testar(com_pcb(tmp_path, pecas, onde, pista("+5V", 0.3, (0, 0), (20, 0))))
    aberto = next(p for p in provas(r, "falhou", "cobre"))
    assert aberto.titulo == "Ligação em falta" and aberto.linhas and "Ligações da PCB" not in {p.titulo for p in provas(r, "passou")}


def test_os_cenarios_contam_quando_correm():
    amb = exemplo("sem-mcu")
    r = testar_placa.testar(amb, ["um", "dois"])
    assert "«um», «dois»" in next(p for p in provas(r, "nao_testado", "firmware")).motivo
    certo = {"nome": "um", "passou": True, "falhas": [], "esperas": [{"texto": "x", "passou": True, "porque": ""}], "simulado_s": 1.0, "refs": ["D1"]}
    errado = {"nome": "dois", "passou": False, "falhas": [], "esperas": [{"texto": "D2 aceso", "passou": False, "porque": "apagado"}], "simulado_s": 1.0, "refs": []}
    r = testar_placa.testar(amb, ["um", "dois"], [certo, errado])
    assert r.falhou and "D2 aceso: apagado" in provas(r, "falhou", "firmware")[0].motivo
    assert not provas(r, "nao_testado", "firmware") and "D1" not in provas(r, "nao_testado", "circuito")[0].refs


# --- comando, janela e MCP ---------------------------------------------------------------------------------


@pytest.fixture
def copia(tmp_path):
    d = tmp_path / "placa"
    shutil.copytree(EXEMPLOS / "sem-mcu", d, ignore=shutil.ignore_patterns(".pcbsim"))
    return d


@pytest.fixture
def projeto(copia, tmp_path):
    """O .pcb_sim numa pasta à parte da do esquemático, como no espaço de trabalho."""
    sim = tmp_path / "sim"
    sim.mkdir()
    toml = (copia / "sem-mcu.pcb_sim").read_text(encoding="utf-8").replace('"sem-mcu.net"', '"../placa/sem-mcu.net"')
    (sim / "sem-mcu.pcb_sim").write_text(toml, encoding="utf-8")
    return sim / "sem-mcu.pcb_sim"


def test_o_comando(copia, tmp_path, capsys):
    f = tmp_path / "r.json"
    assert cli.main(["testar-placa", str(copia), "--resumo", "--json", str(f)]) == 0
    saida, d = capsys.readouterr().out, json.loads(f.read_text(encoding="utf-8"))
    assert "NÃO TESTADO" in saida and "PASSOU (" not in saida
    assert d["contagem"]["falhou"] == 0 and sum(d["contagem"].values()) == len(d["provas"])
    (copia / "cenarios.toml").write_text("formato = 'cenarios'\n", encoding="utf-8")
    assert cli.main(["testar-placa", str(copia)]) == 1 and "Ficheiro de cenários" in capsys.readouterr().out


def test_o_pedido_da_janela_corre_os_cenarios(copia):
    from pcbsim import server
    from pcbsim.sim import Preparacao

    cfg, sch, pcb, _, usar = cli.carregar_projeto(copia)
    nl = kicad.load(sch)
    amb, _, _, usada = cli._build(nl, sch, usar, cfg, pcb)
    prep = Preparacao(amb, None)
    srv = server.serve(prep, editor=cli.Editor(cfg, nl, sch, pcb, usar, usada, amb))

    def pedir(**corpo):
        q = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/testar", json.dumps(corpo).encode(), {"Content-Type": "application/json"})
        return json.loads(urllib.request.urlopen(q, timeout=60).read())

    try:
        d = pedir()
        assert d["contagem"]["passou"] and not d["cenarios"]["a_correr"] and len(d["cenarios"]["nomes"]) == 3
        assert pedir(correr=True)["cenarios"]["total"] == 3
        fim = time.monotonic() + 60
        while (d := pedir())["cenarios"]["a_correr"] and time.monotonic() < fim:
            time.sleep(0.2)
        assert d["cenarios"]["feitos"] == 3 and not d["cenarios"]["erro"]
        passaram = lambda provas: sum(p["titulo"].startswith("Cenário «") and p["estado"] == "passou" for p in provas)  # noqa: E731
        assert passaram(d["provas"]) == 3 and d["comparacao"] is None  # só há esta versão da placa
        (guardado,) = (espaco.casa() / "testes").glob("*/*.json")
        assert passaram(comparar_placa.ler(guardado)["provas"]) == 3
        with (copia / "cenarios.toml").open("a", encoding="utf-8") as f:
            f.write("\n# mudou\n")
        assert pedir()["cenarios"]["feitos"] == 0  # os resultados eram dos cenários de antes
    finally:
        srv.shutdown()


def chamar(nome, **args):
    r = servidor_mcp.tratar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nome, "arguments": args}})["result"]
    return r["isError"], r["content"]


CENARIOS = '''formato = "cenarios"
versao = 1
projeto = "sem-mcu.pcb_sim"
duracao_s = 0.5
[[cenario]]
nome = "SW1 acende o D1"
entradas = ["SW1=1@0.1"]
[[cenario.espera]]
ref = "D1"
valor = %s
aos_s = 0.4
'''


def test_mcp_testar_e_simular(projeto):
    erro, c = chamar("testar_placa", projeto=str(projeto))
    assert not erro and "NÃO TESTADO" in c[0]["text"]
    erro, c = chamar("simular", projeto=str(projeto), duracao_s=0.5, entradas=["SW1=1@0.2"], tensoes=["+5V"])
    t = c[0]["text"]
    assert not erro and "Simulados 0,5 s" in t and "D1: aceso" in t and "+5V: 5,000 V" in t and "Registo" in t, t
    for mal in ({"duracao_s": 1000}, {"duracao_s": True}, {"tensoes": "+5V"}, {"entradas": ["SW1=1@9"]}, {"avarias": ["partir R1"]}):
        assert chamar("simular", projeto=str(projeto), **mal)[0], mal
    erro, c = chamar("simular", projeto=str(projeto), duracao_s=0.2, tensoes=["NAO_HA"])
    assert "não há a net NAO_HA" in c[0]["text"]


def test_mcp_cenarios(projeto, copia):
    assert "[[cenario.espera]]" in chamar("formato", assunto="cenarios")[1][0]["text"]
    f = projeto.with_name("sem-mcu.cenarios.toml")
    erro, c = chamar("escrever_cenarios", projeto=str(projeto), conteudo=(CENARIOS % "true").replace("SW1=1@0.1", "SW1=1@3"))
    assert erro and "depois do fim" in c[0]["text"] and not f.exists() and not list(projeto.parent.glob("*.tmp"))
    assert not chamar("escrever_cenarios", projeto=str(projeto), conteudo=CENARIOS % "true")[0] and f.exists()
    erro, c = chamar("correr_cenarios", projeto=str(projeto))
    assert not erro and "1 de 1 cenário(s) passaram" in c[0]["text"], c
    erro, c = chamar("escrever_cenarios", projeto=str(projeto), conteudo=CENARIOS % "false")
    assert erro and "substituir" in c[0]["text"] and "valor = true" in f.read_text(encoding="utf-8")
    assert not chamar("escrever_cenarios", projeto=str(projeto), conteudo=CENARIOS % "false", substituir=True)[0]
    t = chamar("correr_cenarios", projeto=str(projeto))[1][0]["text"]
    assert "FALHOU: SW1 acende o D1" in t and "errado:" in t and "Registo" in t
    assert not (copia / ".pcbsim").exists()


def test_mcp_nao_escreve_na_pasta_do_esquematico(copia, tmp_path, monkeypatch):
    monkeypatch.setenv("PCBSIM_CASA", str(tmp_path / "casa"))
    antes = sorted(x.name for x in copia.iterdir())
    assert chamar("escrever_cenarios", projeto=str(copia), conteudo=CENARIOS % "true", substituir=True)[0]
    assert not chamar("simular", projeto=str(copia), duracao_s=0.1)[0]
    assert sorted(x.name for x in copia.iterdir()) == antes


def test_a_imagem_do_ecra_vai_num_png():
    import base64
    import struct
    import zlib

    img = servidor_mcp._ecras({"ecras": {"OLED1": {"imagem": "01" + "00" * 1023, "estado": {"ligado": True}}}})
    png = base64.b64decode(img[1]["data"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and struct.unpack(">II", png[16:24]) == (512, 256)
    i = png.index(b"IDAT")
    pix = zlib.decompress(png[i + 4:i + 4 + struct.unpack(">I", png[i - 4:i])[0]])
    assert pix[1:6] == b"\xff\xff\xff\xff\0" and len(pix) == 256 * 513
    assert servidor_mcp._ecras({"ecras": {"OLED1": {"imagem": "00" * 1024, "estado": {}}}}) == []


def test_o_mcu_parado_diz_porque(tmp_path):
    from placas import simulacao

    sem = simulacao(ambiente(tmp_path, ESP({2: "A"}), R("R1", "330", "A", "GND")))
    assert sem.mcu_parado().startswith("U1 parado:") and sem.snapshot()["mcu_parado"]
    assert simulacao(ambiente(tmp_path, *base({}))).mcu_parado() == ""
    assert testar.Cenario("x", 1.0, explorar=True).simula
