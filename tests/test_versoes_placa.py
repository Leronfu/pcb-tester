"""`versoes_placa.py`: o resultado de cada versão da placa, guardado para a aba Testes dizer o que mudou."""

import json
import os
import shutil
import time
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcbsim import comparar_placa, espaco, janela, projeto_sim, server, testar_placa, versoes_placa
from pcbsim.versoes_placa import VERSOES_MAX, Versoes, da_placa, pasta
from test_comparar_placa import prova, res
from test_janela import _esperar, _sem_pistas

EXEMPLOS = Path(__file__).parent.parent / "examples"
FALHA, PASSA = prova(estado="falhou", motivo="85 °C"), prova(motivo="60 °C")


def v(i, gravada="2026-12-30 10:00"):
    return {"id": i, "gravada": gravada}


def tipos(c):
    return [(d["tipo"], d["titulo"]) for d in c["diferencas"]]


# ---------------------------------------------------------------------------
# A versão e onde fica


def test_a_versao_e_o_que_esta_gravado(tmp_path):
    sch, folha, pcb = tmp_path / "p.kicad_sch", tmp_path / "folha.kicad_sch", tmp_path / "p.kicad_pcb"
    sch.write_text('(kicad_sch (sheet (property "Sheetfile" "folha.kicad_sch")))', encoding="utf-8")
    folha.write_text("(kicad_sch)", encoding="utf-8")
    pcb.write_text("(kicad_pcb)", encoding="utf-8")
    os.utime(pcb, (0, time.mktime((2026, 12, 30, 9, 5, 0, 0, 0, -1))))
    for f in (sch, folha):
        os.utime(f, (0, 1000))
    a = da_placa(sch, pcb)
    assert a["gravada"] == "2026-12-30 09:05"
    vistas = {a["id"], da_placa(sch, None)["id"]}
    for f in (sch, folha, pcb):
        antes = f.read_text(encoding="utf-8")
        f.write_text(antes + " ", encoding="utf-8")
        vistas.add(da_placa(sch, pcb)["id"])
        f.write_text(antes, encoding="utf-8")  # voltar atrás é a mesma versão, com outra hora
        assert da_placa(sch, pcb)["id"] == a["id"]
    assert len(vistas) == 5
    folha.unlink()
    assert da_placa(sch, pcb)["id"] not in vistas  # sem uma folha, também não falha


def test_nunca_se_escreve_na_pasta_do_kicad_nem_na_do_firmware(tmp_path):
    kicad, sim, fw = (tmp_path / x for x in ("kicad", "sim", "fw"))
    for d in (kicad, sim, fw / "sub"):
        d.mkdir(parents=True)
    sch, pcb = kicad / "p.kicad_sch", kicad / "p.kicad_pcb"
    cfg = lambda f, firmware="": projeto_sim.ConfigSim(caminho=f, firmware=firmware)  # noqa: E731
    assert pasta(cfg(sim / "p.pcb_sim"), sch, pcb) == sim / ".pcbsim" / "testes" / "p"
    assert pasta(cfg(sim / "outro.pcb_sim"), sch, pcb) == sim / ".pcbsim" / "testes" / "outro"
    assert pasta(cfg(tmp_path / "p.pcb_sim"), sch, pcb) == tmp_path / ".pcbsim" / "testes" / "p"
    fora = {pasta(cfg(None), sch, pcb), pasta(cfg(kicad / "p.pcb_sim"), sch, pcb), pasta(cfg(fw / "sub" / "p.pcb_sim", ".."), sch, pcb),
            pasta(cfg(sim / "p.pcb_sim"), sch, sim / "p.kicad_pcb")}
    assert len(fora) == 4 and {d.parent for d in fora} == {espaco.casa() / "testes"}


# ---------------------------------------------------------------------------
# Com que versão se compara


def test_as_correcoes_de_uma_sessao_juntam_se(tmp_path):
    """A sessão começa na A; a B resolve a U2 e a C a U1. Na C veem-se as duas, e pode pedir-se só o que mudou desde a B."""
    u1, u2 = prova(titulo="U1", refs=["U1"], estado="falhou"), prova(estado="falhou")
    u1_boa = prova(titulo="U1", refs=["U1"])
    x = Versoes(tmp_path / "t")
    assert x.comparar(v("a"), res(u1, u2)) is None  # ainda não há com que comparar
    b = x.comparar(v("b", "2026-12-30 11:00"), res(u1, PASSA))
    assert (b["versao"], b["com"], b["nova"]) == ("b", "a", True) and tipos(b) == [("resolvido", "U2"), ("continua", "U1")]
    c = x.comparar(v("c"), res(u1_boa, PASSA))
    assert c["com"] == "a" and tipos(c) == [("resolvido", "U1"), ("resolvido", "U2")]
    assert c["versoes"] == [{"id": "b", "gravada": "2026-12-30 11:00", "falhou": 1, "ver": 0}, {"id": "a", "gravada": "2026-12-30 10:00", "falhou": 2, "ver": 0}]
    c = x.comparar(v("c"), res(u1_boa, PASSA), com="b")
    assert c["com"] == "b" and tipos(c) == [("resolvido", "U1")]
    assert x.comparar(v("c"), res(u1_boa, PASSA), com="já não existe")["com"] == "a"
    # Voltar atrás: a A já é conhecida, e compara-se com a que se estava a ver.
    a = x.comparar(v("a"), res(u1, u2), com="a")
    assert (a["com"], a["nova"]) == ("c", True) and tipos(a) == [("pior", "U1"), ("pior", "U2")]


def test_a_sessao_seguinte_lembra_se(tmp_path):
    x = Versoes(tmp_path / "t")
    for i, p in (("a", FALHA), ("b", PASSA)):
        x.comparar(v(i), res(p))
    x.comparar(v("a"), res(FALHA))  # acabou na A
    y = Versoes(tmp_path / "t")  # abre com a mesma placa: a mudança mais recente
    c = y.comparar(v("a"), res(FALHA))
    assert (c["com"], c["nova"], y.base) == ("b", False, "a") and tipos(c) == [("pior", "U2")]
    assert y.comparar(v("c"), res(PASSA))["com"] == "a"
    z = Versoes(tmp_path / "t")  # a placa mudou com o NeoSim fechado: a última que ele viu
    z_ = z.comparar(v("d"), res(FALHA))
    assert (z_["com"], z_["nova"]) == ("c", True) and tipos(z_) == [("pior", "U2")]


def test_so_se_grava_quando_muda(tmp_path, monkeypatch):
    escritas = []
    grava = Versoes._no_disco
    monkeypatch.setattr(Versoes, "_no_disco", lambda self, i, d: (escritas.append(i), grava(self, i, d)))
    x = Versoes(tmp_path / "t")
    for i, d in (("a", res(FALHA)), ("a", res(FALHA)), ("a", res(PASSA)), ("b", res(PASSA)), ("b", res(PASSA)), ("a", res(PASSA))):
        x.comparar(v(i), d)
    assert escritas == ["a", "a", "b", "a"]  # a última, para a ordem ficar certa na sessão seguinte
    assert sorted(f.name for f in (tmp_path / "t").iterdir()) == ["a.json", "b.json"]
    guardado = comparar_placa.ler(tmp_path / "t" / "a.json")  # serve também para o --comparar
    assert guardado["provas"] == [PASSA]


def test_as_antigas_saem_mas_fica_a_ultima_de_cada_dia(tmp_path, monkeypatch):
    """Vinte gravações numa tarde não apagam a placa como estava no início das correções."""
    relogio = [time.mktime((2026, 12, 28, 22, 0, 0, 0, 0, -1))]
    monkeypatch.setattr(versoes_placa, "time", SimpleNamespace(time=lambda: relogio[0], strftime=time.strftime, localtime=time.localtime))
    onde = tmp_path / "t"
    x = Versoes(onde)
    for i in ("seg1", "seg2"):
        x.comparar(v(i), res(FALHA))
        relogio[0] += 60
    relogio[0] += 86400
    x = Versoes(onde)
    for n in range(2 * VERSOES_MAX):
        x.comparar(v(f"ter{n}"), res(PASSA), com="ter3")
        relogio[0] += 60
    ficaram = [f.stem for f in onde.iterdir()]
    assert sorted(ficaram) == sorted(x.todas) and len(ficaram) == VERSOES_MAX
    assert "seg1" not in ficaram and {"seg2", "ter3", f"ter{2 * VERSOES_MAX - 1}"} <= set(ficaram)  # a última do dia, a escolhida e a atual
    for n in range(VERSOES_MAX + 5):  # e uma por dia também não cresce sem fim
        relogio[0] += 86400
        c = Versoes(onde).comparar(v(f"dia{n}"), res(PASSA))
    assert len(list(onde.iterdir())) == VERSOES_MAX == len(c["versoes"]) + 1 and not (onde / "seg2.json").exists()


def test_um_ficheiro_estragado_diz_se_e_nao_conta(tmp_path):
    onde = tmp_path / "t"
    Versoes(onde).comparar(v("a"), res(FALHA))
    (onde / "b.json").write_text('{"provas": [', encoding="utf-8")
    sem_placa = {k: x for k, x in json.loads((onde / "a.json").read_text(encoding="utf-8")).items() if k != "placa"}
    (onde / "c.json").write_text(json.dumps(sem_placa), encoding="utf-8")
    x = Versoes(onde)
    assert list(x.todas) == ["a"] and [("b.json" in e, "c.json" in e) for e in x.erros] == [(True, False), (False, True)]
    assert x.comparar(v("d"), res(PASSA))["com"] == "a"


def test_se_nao_da_para_gravar_o_teste_continua(tmp_path):
    (tmp_path / "t").write_text("um ficheiro no sítio da pasta", encoding="utf-8")
    x = Versoes(tmp_path / "t" / "p")
    assert x.comparar(v("a"), res(FALHA)) is None and tipos(x.comparar(v("b"), res(PASSA))) == [("resolvido", "U2")]
    assert len(x.erros) == 1 and "não ficou guardado" in x.erros[0]


def test_os_cenarios_que_ja_correram_ficam(tmp_path):
    cenario, por_correr = prova("firmware", "Cenário «a»", "passou", "1 espera", []), prova("firmware", "Cenários", "nao_testado", "Há 1 por correr: «a».", [])
    leds = lambda *refs: prova("circuito", testar_placa.LEDS_DO_CIRCUITO, "nao_testado", "Quem os liga é o circuito", refs)  # noqa: E731
    onde = tmp_path / "t"
    r = lambda *ps, **k: {**res(*ps), "config": "c", "cenarios": "1", **k}  # noqa: E731
    guardado = lambda: [p["titulo"] for p in json.loads((onde / "a.json").read_text(encoding="utf-8"))["provas"]]  # noqa: E731
    x = Versoes(onde)
    x.comparar(v("a"), r(FALHA, cenario))
    x.comparar(v("b"), r(FALHA, por_correr), guardar=False)  # a correr: ainda não é um resultado
    assert list(x.todas) == ["a"] and not (onde / "b.json").exists()
    assert tipos(x.comparar(v("b"), r(PASSA, por_correr))) == [("resolvido", "U2"), ("por_correr", "Cenário «a»")]
    x.comparar(v("a"), r(FALHA, por_correr))  # abriu-se outra vez: nada mudou, só falta voltar a corrê-los
    assert guardado() == ["U2", "Cenário «a»"]
    x.comparar(v("a"), r(FALHA, cenario, leds("D2")))
    x.comparar(v("a"), r(FALHA, por_correr, leds("D1", "D2")))  # o D1 só se via no cenário
    assert guardado() == ["U2", "Cenário «a»", testar_placa.LEDS_DO_CIRCUITO]
    for muda in ({"cenarios": "2"}, {"config": "d"}, {"codigo": "y"}):
        Versoes(onde).comparar(v("a"), r(FALHA, cenario))
        Versoes(onde).comparar(v("a"), r(FALHA, por_correr, **muda))
        assert guardado() == ["U2", "Cenários"], muda
    Versoes(onde).comparar(v("a"), r(FALHA, cenario))
    Versoes(onde).comparar(v("a"), r(PASSA, por_correr))  # uma ficha nova: outro resultado da mesma placa
    assert guardado() == ["U2", "Cenários"]


# ---------------------------------------------------------------------------
# O .pcb_sim também conta


def test_diz_se_quando_o_pcb_sim_tambem_mudou(tmp_path):
    shutil.copytree(EXEMPLOS / "estacao", tmp_path / "e", ignore=shutil.ignore_patterns(".pcbsim"))
    f = tmp_path / "e" / "estacao.pcb_sim"
    marca = lambda: comparar_placa.marca_config(projeto_sim.carregar(f))  # noqa: E731
    antes, texto = marca(), f.read_text(encoding="utf-8")
    f.write_text("# um comentário\n" + texto.replace('nome = "', 'nome = "outra ', 1), encoding="utf-8")
    assert marca() == antes
    cfg = projeto_sim.carregar(f)
    projeto_sim.guardar(cfg)  # gravar na janela muda o texto, não o que lá está
    assert comparar_placa.marca_config(cfg) == marca() == antes
    cfg.externos[0]["ligado"] = False
    assert comparar_placa.marca_config(cfg) != antes
    diz = lambda a, b: any(".pcb_sim também mudou" in n for n in comparar_placa.comparar({**res(FALHA), **a}, {**res(FALHA), **b}).notas)  # noqa: E731
    assert diz({"config": "1"}, {"config": "2"}) and not diz({"config": "1"}, {"config": "1"}) and not diz({}, {"config": "1"})


# ---------------------------------------------------------------------------
# Na janela: POST /testar com o projeto aberto


@pytest.fixture
def aberto(tmp_path):
    """O exemplo estacao com o KiCad numa pasta e o .pcb_sim noutra. `abrir()` dá uma sessão nova da janela."""
    kicad, sessoes = tmp_path / "kicad", []
    shutil.copytree(EXEMPLOS / "estacao", kicad, ignore=shutil.ignore_patterns(".pcbsim"))
    (tmp_path / "sim").mkdir()
    alvo = projeto_sim.guardar(projeto_sim.carregar(kicad / "estacao.pcb_sim"), tmp_path / "sim" / "estacao.pcb_sim")

    def abrir(espera_s=0.05):
        app = janela.Aplicacao(janela.Opcoes(sem_kicad_cli=True))
        app.espera_s = espera_s
        srv = server.serve(app, port=0)
        sessoes.append((app, srv))
        app.abrir(alvo)

        def testar(**corpo):
            q = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}/testar", json.dumps(corpo).encode(), {"Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(q, timeout=30).read())

        return app, testar

    yield SimpleNamespace(kicad=kicad, sim=alvo.parent, abrir=abrir)
    for app, srv in sessoes:
        app.fechar()
        srv.shutdown()


def test_na_janela_quando_a_placa_muda(aberto):
    pcb = aberto.kicad / "estacao.kicad_pcb"
    boa, ficheiros = pcb.read_text(encoding="utf-8"), sorted(f.relative_to(aberto.kicad) for f in aberto.kicad.rglob("*"))
    ligacoes = lambda c, tipo: [d for d in c["diferencas"] if d["tipo"] == tipo and d["titulo"].startswith("Ligação em falta")]  # noqa: E731
    app, testar = aberto.abrir()
    assert testar()["comparacao"] is None  # é a primeira versão
    antes = app.editor

    _sem_pistas(aberto.kicad)  # grava-se no KiCad, e o Preparar lê a placa outra vez
    assert _esperar(lambda: app.editor is not antes)
    c = testar()["comparacao"]
    assert c["nova"] and c["contagem"]["pior"] >= len(ligacoes(c, "pior")) > 0 and not c["contagem"]["resolvido"]
    assert testar() == testar()  # sem nada a mudar, a resposta é a mesma: a janela não desenha tudo outra vez
    antes = app.editor

    pcb.write_text(boa, encoding="utf-8")  # e desfaz-se
    assert _esperar(lambda: app.editor is not antes)
    c2 = testar()["comparacao"]
    assert (c2["versao"], c2["com"]) == (c["com"], c["versao"]) and ligacoes(c2, "resolvido") and not c2["contagem"]["pior"]

    app, testar = aberto.abrir(espera_s=60)  # outra sessão, e com a simulação a correr não se lê a placa outra vez
    assert not testar()["comparacao"]["nova"]
    _sem_pistas(aberto.kicad)
    assert testar()["comparacao"]["versao"] == c2["versao"]  # o que se testou é a placa que se leu
    assert testar(comparar=c["versao"])["comparacao"]["com"] == c["versao"] == testar(comparar=3)["comparacao"]["com"]

    pcb.write_text(boa, encoding="utf-8")
    assert sorted(f.relative_to(aberto.kicad) for f in aberto.kicad.rglob("*")) == ficheiros  # nada de novo na pasta do KiCad
    assert {f.stem for f in (aberto.sim / ".pcbsim" / "testes" / "estacao").iterdir()} == {c["versao"], c["com"]}
