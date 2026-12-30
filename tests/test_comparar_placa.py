"""`comparar_placa.py`: o que se resolveu e o que piorou entre dois resultados do `testar-placa`."""

import copy
import json
import shutil
from pathlib import Path

import pytest

import test_isolamento as iso
from placas import ESP, J, LDO, LED, R, ambiente, com_pcb, pista
from pcbsim import cli, comparar_placa, kicad, testar_placa
from pcbsim.comparar_placa import comparar

EXEMPLOS = Path(__file__).parent.parent / "examples"


def resultado(amb) -> dict:
    """O resultado como fica no ficheiro."""
    return json.loads(json.dumps(testar_placa.testar(amb).para_dict()))


def placa(tmp_path, *pecas, vin="+5V"):
    return resultado(ambiente(tmp_path, J("J1", vin), LDO(entrada=vin), ESP({2: "A", 4: "C"}), R("R9", "10k", "+3V3", "EN"), *pecas))


def prova(area="calor", titulo="U2", estado="passou", motivo="m", refs=("U2",), valor=None, limite=None, unidade=""):
    return testar_placa.Prova(area, titulo, estado, motivo, list(refs), valor, limite, unidade).para_dict()


def res(*provas, pecas=("C1", "C2", "D1", "H1", "J1", "R1", "R2", "U1", "U2"), nets=("GND", "+5V", "A", "B"), codigo="x"):
    return {"provas": list(provas), "pecas": list(pecas), "nets": list(nets), "codigo": codigo}


def tipos(c):
    return [(d.tipo, d.prova["titulo"]) for d in c.diferencas]


def quais(c, tipo):
    return {(d.prova["titulo"], *d.prova["refs"]) for d in c.de_tipo(tipo)}


@pytest.fixture(scope="module")
def exemplos():
    nomes = "blink", "estacao", "reles-4-canais", "sem-mcu", "pisca-555", "potenciometro"
    return {n: json.loads(json.dumps(testar_placa.do_projeto(EXEMPLOS / n, sem_cli=True).para_dict())) for n in nomes}


def test_consigo_propria_nao_ha_diferencas(exemplos):
    for d in exemplos.values():
        c = comparar(d, copy.deepcopy(d))
        assert c.iguais and not c.notas and "sem diferenças" in c.texto()
        assert len(c.de_tipo("continua")) == d["contagem"]["falhou"] + d["contagem"]["ver"]  # o que falta resolver continua a ver-se


def test_nenhum_problema_se_perde(exemplos):
    """Mesmo entre placas que não têm nada a ver, cada problema de cada lado aparece uma vez."""
    problemas = lambda ps: sorted((p["titulo"], p["motivo"]) for p in ps if p is not None and p["estado"] in ("falhou", "ver"))  # noqa: E731
    for a in exemplos.values():
        for b in exemplos.values():
            c = comparar(a, b)
            assert problemas(d.antes for d in c.diferencas) == problemas(a["provas"])
            assert problemas(d.agora for d in c.diferencas) == problemas(b["provas"])


def test_uma_avaria_corrigida_e_outra_introduzida(tmp_path):
    """O LED D1 levava corrente a mais (10 Ω) e fica com 330 Ω; o D2 faz o contrário."""
    leds = LED("D1", "B", "GND"), LED("D2", "E", "GND")
    antes = placa(tmp_path, R("R1", "10", "A", "B"), R("R2", "330", "C", "E"), *leds)
    agora = placa(tmp_path, R("R1", "330", "A", "B"), R("R2", "10", "C", "E"), *leds)
    c = comparar(antes, agora)
    assert ("D1, LED", "D1") in quais(c, "resolvido") and ("D2, LED", "D2") in quais(c, "pior")
    assert not any("D2" in d.prova["refs"] for d in c.de_tipo("resolvido")) and not any("D1" in d.prova["refs"] for d in c.de_tipo("pior"))
    # O D1 já não aquece: não faz falta a ficha térmica dele, e agora faz a do D2.
    assert quais(c, "novo") == {("Temperatura das peças", "D2")} and quais(c, "desapareceu") == {("Temperatura das peças", "D1")}, c.texto()
    volta = comparar(agora, antes)
    assert ("D2, LED", "D2") in quais(volta, "resolvido") and ("D1, LED", "D1") in quais(volta, "pior")


def cobre(tmp_path, *pistas, r2="R2"):
    pecas = [J("J1", "+5V"), R("R1", "1k", "+5V", "GND"), R(r2, "1k", "+5V", "GND")]
    onde = {"J1": {"1": (0, 0), "2": (0, 10)}, "R1": {"1": (20, 0), "2": (20, 10)}, r2: {"1": (40, 0), "2": (40, 10)}}
    return resultado(com_pcb(tmp_path, pecas, onde, *pistas))


def test_no_cobre_uma_pista_corrigida_e_outra_partida(tmp_path):
    v5, gnd = pista("+5V", 0.3, (0, 0), (20, 0), (40, 0)), pista("GND", 0.3, (0, 10), (20, 10), (40, 10))
    v5_mal, gnd_mal = pista("+5V", 0.3, (0, 0), (20, 0)), pista("GND", 0.3, (0, 10), (20, 10))
    boa, sem_v5, sem_gnd, nenhuma = (cobre(tmp_path, *x) for x in ((v5, gnd), (v5_mal, gnd), (v5, gnd_mal), (v5_mal, gnd_mal)))
    mas = lambda c, t: [d for d in c.de_tipo(t) if d.prova["titulo"] in ("Ligação em falta", "Ligações da PCB")]  # noqa: E731

    c = comparar(sem_v5, sem_gnd)
    (r,), (p,) = mas(c, "resolvido"), mas(c, "pior")
    assert "+5V" in r.antes["motivo"] and r.agora is None and "GND" in p.agora["motivo"] and p.antes is None
    assert "já não há este problema" in c.texto() and "não havia este problema" in c.texto()
    c = comparar(sem_v5, boa)
    assert mas(c, "resolvido")[0].agora["titulo"] == "Ligações da PCB" and not mas(c, "novo") and not c.de_tipo("pior"), c.texto()
    c = comparar(boa, sem_v5)
    assert mas(c, "pior")[0].antes["titulo"] == "Ligações da PCB" and not mas(c, "desapareceu") and not c.de_tipo("resolvido")
    c = comparar(nenhuma, sem_gnd)
    assert len(mas(c, "resolvido")) == 1 and len(mas(c, "continua")) == 1 and not mas(c, "pior")


def test_uma_peca_que_muda_de_referencia_nao_resolve_nada(tmp_path):
    v5, gnd = pista("+5V", 0.3, (0, 0), (20, 0)), pista("GND", 0.3, (0, 10), (20, 10), (40, 10))
    c = comparar(cobre(tmp_path, v5, gnd), cobre(tmp_path, v5, gnd, r2="R7"))
    assert not c.de_tipo("resolvido") and not c.de_tipo("pior")
    assert any("só antes: R2; só agora: R7" in n and "mudou de referência" in n for n in c.notas)


def test_sem_alimentacao_o_que_falhava_deixa_de_se_testar(tmp_path):
    pecas = ESP({2: "A"}), R("R1", "10", "A", "B"), LED("D1", "B", "GND"), R("R9", "10k", "+3V3", "EN")
    com, sem = resultado(ambiente(tmp_path, J("J1", "+5V"), LDO(), *pecas)), resultado(ambiente(tmp_path, *pecas))
    c = comparar(com, sem)
    assert not c.de_tipo("resolvido"), c.texto()
    d = next(d for d in c.de_tipo("pior") if d.antes and d.antes["titulo"] == "D1, LED")
    assert d.antes["estado"] == "falhou" and d.agora["estado"] == "nao_testado"
    assert "falhava, agora não se testa" in c.texto()


@pytest.mark.parametrize("antes, agora, tipo", [
    ("falhou", "passou", "resolvido"), ("ver", "passou", "resolvido"), ("falhou", "ver", "melhor"), ("nao_testado", "passou", "melhor"),
    ("passou", "falhou", "pior"), ("passou", "ver", "pior"), ("passou", "nao_testado", "pior"), ("ver", "falhou", "pior"),
    ("falhou", "nao_testado", "pior"), ("ver", "nao_testado", "pior"), ("nao_testado", "falhou", "pior"), ("nao_testado", "ver", "pior"),
])
def test_cada_mudanca_de_estado(antes, agora, tipo):
    assert tipos(comparar(res(prova(estado=antes)), res(prova(estado=agora)))) == [(tipo, "U2")]
    # Com outro título, como nas correntes: "D1, LED" e "Corrente máxima" das peças sem o máximo.
    if "nao_testado" in (antes, agora):
        lado = lambda e: prova("corrente", "Corrente máxima", e, "sem máximo", ["C1", "D1"]) if e == "nao_testado" else prova("corrente", "D1, LED", e, refs=["D1"])  # noqa: E731
        c = comparar(res(lado(antes)), res(lado(agora)))
        assert [d.tipo for d in c.diferencas if "D1" in d.prova["refs"]] == [tipo], c.texto()


def test_as_nao_testadas_comparam_se_peca_a_peca():
    g = lambda *refs: prova("tensao", "Tensão máxima", "nao_testado", "sem máximo", refs)  # noqa: E731
    c = comparar(res(g("C1", "R1")), res(g("C1", "R2", "U1")))
    assert [(d.tipo, d.prova["refs"]) for d in c.diferencas] == [("novo", ["R2", "U1"]), ("desapareceu", ["R1"])]


def test_mesmo_estado_outro_valor():
    t = lambda v: prova(motivo=f"chega a {v} °C", valor=v, limite=125.0, unidade="°C")  # noqa: E731
    assert tipos(comparar(res(t(60.0)), res(t(85.0)))) == [("valor", "U2")]
    c = comparar(res(t(60.0)), res(t(60.4)))
    assert not c.diferencas and c.pequenas == 1 and not c.iguais and "mudou pouco" in c.texto()
    i = lambda v, lim=0.1: prova("corrente", "D1, LED", motivo=f"{v} de {lim}", valor=v, limite=lim, unidade="A")  # noqa: E731
    c = comparar(res(i(0.02)), res(i(0.05)))
    assert "com a margem de 80 % para 50 %" in c.texto()
    assert tipos(comparar(res(i(0.02)), res(i(0.02, 0.03)))) == [("valor", "D1, LED")]  # mudou o máximo da peça
    # Sem valor, só a mensagem o diz: um rail que passou de 3,3 V para 5 V.
    v = lambda x: prova("alimentacao", "Tensão dos rails", motivo=f"+3V3 a {x} V")  # noqa: E731
    assert tipos(comparar(res(v("3,3")), res(v("5")))) == [("valor", "Tensão dos rails")]


def test_os_avisos_com_o_mesmo_titulo_nao_se_confundem():
    curto = lambda nets, *refs: prova("cobre", "Curto-circuito", "falhou", f"Curto-circuito entre {nets}.", refs)  # noqa: E731
    c = comparar(res(curto("+5V e A", "R1", "U1")), res(curto("GND e B", "R2", "U1")))
    assert [(d.tipo, d.prova["refs"]) for d in c.diferencas] == [("pior", ["R2", "U1"]), ("resolvido", ["R1", "U1"])]
    # Com menos peças ainda é o mesmo problema: não está resolvido.
    c = comparar(res(curto("+5V, A e B", "R1", "R2", "U1")), res(curto("+5V e A", "R1", "U1")))
    assert [d.tipo for d in c.diferencas] == ["valor"]


def test_uma_sobretensao_corrigida_na_net(tmp_path):
    """O título da prova traz a net: mudar a entrada do regulador de +24V para +12V muda o título."""
    mal, bem = placa(tmp_path, vin="+24V"), placa(tmp_path, vin="+12V")
    c = comparar(mal, bem)
    (d,) = [d for d in c.diferencas if d.prova["titulo"].startswith("U2 na entrada")]
    assert d.tipo == "resolvido" and d.agora["titulo"] == "U2 na entrada (+12V)" and "Agora: U2 na entrada (+12V): 12 V" in c.texto()
    (d,) = [d for d in comparar(bem, mal).diferencas if d.prova["titulo"].startswith("U2 na entrada")]
    assert d.tipo == "pior"
    # Com dois pinos de alimentação que mudaram os dois, não se sabe qual é qual.
    v = lambda net, e: prova("tensao", f"U2 na alimentação ({net})", e)  # noqa: E731
    c = comparar(res(v("+5V", "falhou"), v("+3V3", "passou")), res(v("A", "passou"), v("B", "falhou")))
    assert {d.tipo for d in c.diferencas} == {"novo", "desapareceu"}


def test_a_queda_e_o_cobre_fino_reconhecem_se_pela_net():
    mal = prova("cobre", "Pistas", "ver", "Queda nas pistas: o U1 recebe menos 0,4 V do que o J1 dá na +5V (8 % dos 5 V), por causa da resistência do cobre.", ["U1"])
    boa = prova("cobre", "Queda na +5V", "passou", "o U1 recebe menos 10,0 mV do que o J1 dá.", ["U1"], 0.01, 0.15, "V")
    assert [d.tipo for d in comparar(res(mal), res(boa)).diferencas] == ["resolvido"]
    assert [d.tipo for d in comparar(res(boa), res(mal)).diferencas] == ["pior"]
    fino = prova("cobre", "Pistas", "ver", "Cobre fino: a net +5V leva 3,00 A por uma pista; aquece cerca de 40 °C acima da placa (IPC-2221).", [])
    pistas = prova("cobre", "Pistas e vias", "passou", "das 3 nets com corrente...", [], 5.0, 20.0, "°C")
    assert [d.tipo for d in comparar(res(fino), res(pistas)).de_tipo("resolvido")] == ["resolvido"]
    assert tipos(comparar(res(fino), res(pistas, nets=("GND",))))[-1] == ("desapareceu", "Pistas")  # a net já não existe
    assert not comparar(res(fino), res()).de_tipo("resolvido")  # não se voltou a medir


def test_as_mensagens_do_pcbsim_ainda_dizem_a_net(tmp_path):
    """Se o texto dos avisos mudar no `quedas.py` ou no `cobre.py`, as expressões daqui têm de mudar com ele."""
    pecas = [J("J1", "+5V"), R("R1", "1", "+5V", "GND")]
    onde = {"J1": {"1": (0, 0), "2": (0, 10)}, "R1": {"1": (90, 0), "2": (90, 10)}}
    d = resultado(com_pcb(tmp_path, pecas, onde, pista("+5V", 0.1, (0, 0), (90, 0)), pista("GND", 3, (0, 10), (90, 10))))
    ids = {i.id for i in comparar_placa._itens(d)}
    assert {"Queda na +5V", "Cobre fino na +5V"} <= ids, ids
    d = resultado(com_pcb(tmp_path, pecas, onde, pista("GND", 3, (0, 10), (90, 10))))
    assert "Ligação em falta na +5V" in {i.id for i in comparar_placa._itens(d)}


def test_o_isolamento_de_uma_placa_corrigida(tmp_path):
    """Como numa placa de tração: tira-se o cobre sem net e muda-se o furo de fixação de sítio."""
    pistas = pista("TS_POS", 0.4, (5, 5), (10, 5)), pista("+5V", 0.4, (30, 5), (35, 5))
    furo = lambda x, y: (f'(footprint "MountingHole" (layer "F.Cu") (at {x} {y}) (property "Reference" "H1") '  # noqa: E731
                         '(pad "" np_thru_hole circle (at 0 0) (size 3.2 3.2) (drill 3.2) (layers "*.Cu" "*.Mask")))')
    solta = pista("", 0.4, (12, 5), (13, 5))
    antes = resultado(iso.placa(tmp_path, *pistas, solta, furo(5, 28), tensao_v=600))
    agora = resultado(iso.placa(tmp_path, *pistas, furo(36, 20), tensao_v=600))
    problemas = {("Cobre sem net junto ao TS",), ("Furos de fixação", "H1")}
    assert problemas <= quais(comparar(antes, agora), "resolvido")
    assert problemas <= quais(comparar(agora, antes), "pior")
    # Sem a PCB não se mede nada: o que estava a ver deixou de se testar.
    sem = resultado(ambiente(tmp_path, J("J1", "TS_POS", "TS_NEG"), J("J2", "+5V"), cfg=iso.cfg(tensao_v=600)))
    c = comparar(antes, sem)
    assert problemas <= {(d.antes["titulo"], *d.antes["refs"]) for d in c.de_tipo("pior") if d.antes} and not c.de_tipo("resolvido"), c.texto()


def test_no_isolamento_so_se_resolve_o_que_se_voltou_a_medir():
    furos = prova("isolamento", "Furos de fixação", "ver", "H1 a 0,5 mm do cobre TS", ["H1"], 0.5, 20.0, "mm")
    solto = prova("isolamento", "Cobre sem net junto ao TS", "ver", "2 vias: ...", [])
    marca = prova("isolamento", "Marcação na serigrafia", "passou", "estão escritos", [])
    por_medir = prova("isolamento", "Distâncias TS/LV", "nao_testado", "Sem a PCB não se medem.", [])
    c = comparar(res(furos, solto, marca), res(marca))
    assert [d.tipo for d in c.diferencas] == ["resolvido"] * 2
    assert [d.tipo for d in comparar(res(marca), res(furos, marca)).diferencas] == ["pior"]
    assert {d.tipo for d in comparar(res(furos, solto, marca), res(por_medir)).diferencas} == {"pior"}
    assert {d.tipo for d in comparar(res(furos, solto, marca), res()).diferencas} == {"desapareceu"}
    # Uma peça entre os dois lados: só conta como verificada se ainda está na placa.
    liga = prova("isolamento", "R1 liga os dois lados", "falhou", "R1 liga...", ["R1"])
    assert tipos(comparar(res(liga, marca), res(marca))) == [("resolvido", "R1 liga os dois lados")]
    assert tipos(comparar(res(liga, marca), res(marca, pecas=("U1",)))) == [("desapareceu", "R1 liga os dois lados")]


def test_um_conector_protegido():
    sem = prova("emc", "Pinos do J1 sem proteção", "ver", "J1.2 (A): não tem TVS", ["J1"])
    com = prova("emc", "Descarga no J1.2 (A)", "passou", "0,5 A", ["J1", "D1", "U1"], 0.5, 1.33, "A")
    outro = prova("emc", "Descargas eletrostáticas", "nao_testado", "não se sabe", ["J1"])
    assert tipos(comparar(res(sem), res(com))) == [("resolvido", "Pinos do J1 sem proteção")]  # e a prova que passa não se repete em "novo"
    assert tipos(comparar(res(com), res(sem))) == [("pior", "Pinos do J1 sem proteção")]
    solto = prova("emc", "Descargas no J1 que as peças aguentam", "passou", "J1.2 (Ilha-(J1-2)): não chega a nenhum semicondutor.", ["J1"])
    assert not comparar(res(sem), res(solto)).de_tipo("resolvido")  # a pista partiu-se
    assert not comparar(res(sem), res(com, outro)).de_tipo("resolvido")
    assert not comparar(res(sem, outro), res(com, outro)).de_tipo("resolvido")


def test_um_cenario_por_correr_nao_e_pior():
    """Falta corrê-lo: não se sabe se piorou. Sem cenários no projeto, deixou mesmo de se testar."""
    c1 = prova("firmware", "Cenário «a»", "falhou", "D1 aceso: apagado", [])
    por_correr = prova("firmware", "Cenários", "nao_testado", "Há 1 por correr: «a».", [])
    nenhum = prova("firmware", "Funcionamento", "nao_testado", "O firmware não correu neste teste", ["U1"])
    c = comparar(res(c1), res(por_correr))
    assert [d.tipo for d in c.diferencas] == ["por_correr"] and "falhava, ainda não correu agora" in c.texto()
    assert [d.tipo for d in comparar(res(c1), res(nenhum)).diferencas] == ["pior"]
    # Ao contrário: passaram a testar-se, um a um.
    c2 = prova("firmware", "Cenário «b»", "passou", "1 espera", [])
    for antes in (por_correr, nenhum):
        assert tipos(comparar(res(antes), res(c1, c2))) == [("pior", "Cenário «a»"), ("melhor", "Cenário «b»")]
    # Dos que já não aparecem em lado nenhum, um que falhava também não fica resolvido.
    assert [d.tipo for d in comparar(res(c1), res(prova("firmware", "Cenário «b»", "passou", "1 espera", []))).diferencas] == ["novo", "desapareceu"]


def test_um_led_do_circuito_muda_com_o_cenario_que_o_ve():
    """Sem o cenário corrido, o D1 volta às não testadas: não é novo na placa, e quem o diz é o cenário."""
    cfg, sch, pcb, _, usar = cli.carregar_projeto(EXEMPLOS / "sem-mcu")
    amb = cli._build(kicad.load(sch, use_kicad_cli=False), sch, usar, cfg, pcb)[0]

    def corrido(passou):
        r = {"nome": "a", "passou": passou, "falhas": [], "esperas": [{"texto": "D1 aceso", "passou": passou, "porque": ""}], "simulado_s": 1.0, "refs": ["D1"] * passou}
        return json.loads(json.dumps(testar_placa.testar(amb, ["a"], [r]).para_dict()))

    certo, errado, por_correr = corrido(True), corrido(False), json.loads(json.dumps(testar_placa.testar(amb, ["a"]).para_dict()))
    leds = lambda r: next(p["refs"] for p in r["provas"] if p["titulo"] == testar_placa.LEDS_DO_CIRCUITO)  # noqa: E731
    assert leds(certo) == ["D2", "D3", "K1"] and leds(por_correr) == leds(errado) == ["D1", "D2", "D3", "K1"]
    for antes, agora, tipo in ((certo, por_correr, "por_correr"), (por_correr, certo, "melhor"), (por_correr, errado, "pior"),
                               (certo, errado, "pior"), (errado, certo, "resolvido")):
        assert tipos(comparar(antes, agora)) == [(tipo, "Cenário «a»"), ("continua", "Pinos do J1 sem proteção")]
    antes = {**certo, "pecas": [r for r in certo["pecas"] if r != "D1"]}  # um LED que não havia na placa é mesmo novo
    assert quais(comparar(antes, por_correr), "novo") == {(testar_placa.LEDS_DO_CIRCUITO, "D1")}


def test_versoes_diferentes_do_pcbsim_dizem_se():
    marca = prova("isolamento", "Marcação na serigrafia", "passou", "estão escritos", [])
    furos = prova("isolamento", "Furos de fixação", "ver", "H1", ["H1"])
    novo = prova("cobre", "Verificação nova", "falhou", "não passa", ["R1"])
    for codigo in ("y", ""):
        c = comparar(res(marca, codigo=codigo), res(marca, furos, novo))
        assert {d.tipo for d in c.diferencas} == {"novo"} and "podem vir do programa" in c.notas[0]
        assert "--json" in c.texto() and "--json" not in c.notas[0]  # na janela não se escreve nenhum comando
        assert {d.tipo for d in comparar(res(marca, furos, codigo=codigo), res(marca)).diferencas} == {"desapareceu"}


def test_o_que_deixou_de_se_testar_nunca_fica_resolvido(exemplos):
    """Cada prova de uma placa real, uma de cada vez, a deixar de se testar."""
    d = exemplos["reles-4-canais"]
    for i, p in enumerate(d["provas"]):
        if p["estado"] == "nao_testado":
            continue
        for estado in ("falhou", "ver", "passou"):
            antes, agora = copy.deepcopy(d), copy.deepcopy(d)
            antes["provas"][i] = {**p, "estado": estado}
            agora["provas"][i] = {**p, "estado": "nao_testado", "motivo": "não se fez"}
            c = comparar(antes, agora)
            assert not c.de_tipo("resolvido") and c.de_tipo("pior"), (p["titulo"], c.texto())


# --- o ficheiro e o comando --------------------------------------------------------------------------------


@pytest.mark.parametrize("texto, diz", [
    ("{", "estragado"), ("[]", "não é um resultado"), ('{"provas": 3}', "não é um resultado"), ('{"formato": "cenarios", "provas": []}', "não é um resultado"),
    ('{"formato": "testar-placa", "versao": 2, "provas": []}', "não conhece"), ('{"provas": [{"area": "cobre"}]}', "a prova 1"),
    ('{"provas": [{"area": "cobre", "titulo": "x", "motivo": "y", "estado": "bom"}]}', "a prova 1"),
    ('{"provas": [{"area": "cobre", "titulo": "x", "motivo": "y", "estado": "passou", "valor": NaN}]}', "a prova 1"),
    ('{"provas": [{"area": "cobre", "titulo": "x", "motivo": "y", "estado": "passou", "margem_pct": "3"}]}', "a prova 1"),
    ('{"provas": [], "pecas": "R1"}', "peças"),
])
def test_um_ficheiro_que_nao_serve(tmp_path, texto, diz):
    f = tmp_path / "antes.json"
    f.write_text(texto, encoding="utf-8")
    with pytest.raises(SystemExit) as e:
        cli.main(["testar-placa", str(EXEMPLOS / "sem-mcu"), "--comparar", str(f)])
    assert diz in str(e.value) and "antes.json" in str(e.value)


def test_um_ficheiro_binario_ou_que_nao_existe(tmp_path):
    (tmp_path / "a.json").write_bytes(b"\xff\xfe\x00\x81")
    for f in (tmp_path / "a.json", tmp_path / "nao-ha.json", tmp_path):
        with pytest.raises(comparar_placa.ErroComparar):
            comparar_placa.ler(f)


def test_o_comando(tmp_path, capsys):
    d = tmp_path / "placa"
    shutil.copytree(EXEMPLOS / "sem-mcu", d, ignore=shutil.ignore_patterns(".pcbsim"))
    f = tmp_path / "antes.json"
    assert cli.main(["testar-placa", str(d), "--json", str(f)]) == 0
    capsys.readouterr()
    assert cli.main(["testar-placa", str(d), "--comparar", str(f)]) == 0
    assert "Comparação com antes.json (20" in (s := capsys.readouterr().out) and "sem diferenças" in s and "PASSOU" not in s and str(d) not in s
    outra = shutil.copytree(d, tmp_path / "v2")
    assert cli.main(["testar-placa", str(outra), "--comparar", str(f)]) == 0
    assert str(d) in capsys.readouterr().out  # o «antes» é de outra pasta: pode ser a versão anterior, ou um engano
    net = d / "sem-mcu.net"
    assert '(value "1k")' in net.read_text(encoding="utf-8")
    net.write_text(net.read_text(encoding="utf-8").replace('(value "1k")', '(value "10")'), encoding="utf-8")
    # O mesmo ficheiro pode servir de «antes» e levar o resultado novo.
    assert cli.main(["testar-placa", str(d), "--comparar", str(f), "--json", str(f)]) == 1
    assert "PIOR (" in capsys.readouterr().out
    novo = comparar_placa.ler(f)
    assert novo["comparacao"]["contagem"]["pior"] and novo["codigo"] and novo["pecas"]
