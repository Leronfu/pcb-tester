"""A aba Testes (`ui/testes.js`), a correr no node com uma resposta do `POST /testar`."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from pcbsim import testar_placa
from pcbsim.comparar_placa import TIPOS, comparar
from test_comparar_placa import prova, res

UI = Path(__file__).resolve().parents[1] / "src" / "pcbsim" / "ui"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="precisa do node")


def js(tmp_path, expressao, d=None):
    """O valor de uma expressão com `t` (o módulo) e `d` (a resposta)."""
    (tmp_path / "testes.mjs").write_text((UI / "testes.js").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "d.json").write_text(json.dumps(d), encoding="utf-8")
    (tmp_path / "corre.mjs").write_text('import * as t from "./testes.mjs"; import fs from "node:fs"; const d = JSON.parse(fs.readFileSync(new URL("d.json", import.meta.url)));\n'
                                        f"console.log(JSON.stringify({expressao}));", encoding="utf-8")
    r = subprocess.run(["node", str(tmp_path / "corre.mjs")], capture_output=True, encoding="utf-8", timeout=30, env={**os.environ, "TZ": "Europe/Lisbon"})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def resposta(antes, agora) -> dict:
    """Uma resposta do /testar com uma comparação."""
    provas = agora["provas"]
    c = {**comparar(antes, agora).para_dict(), "versao": "b", "nova": True, "com": "a", "versoes": [{"id": "a", "gravada": "2026-12-30 10:42", "falhou": 1, "ver": 2}]}
    return {**agora, "contagem": {e: sum(p["estado"] == e for p in provas) for e in testar_placa.ESTADOS}, "areas": testar_placa.AREAS, "notas": ["Supôs-se 25 °C"], "comparacao": c}


@pytest.fixture
def d():
    """Uma diferença de cada tipo, e um rail que se cortou: cinco peças deixaram de se testar."""
    n = [f"R{i}" for i in range(1, 6)]
    antes = res(prova(titulo="U1", refs=["U1"]), prova(titulo="U2", refs=["U2"], estado="falhou", motivo="85 °C"), prova(titulo="C1", refs=["C1"], estado="falhou", motivo="1"),
                prova(titulo="C2", refs=["C2"], estado="falhou", motivo="2"), prova(titulo="H1", refs=["H1"], motivo="60 °C", valor=60, limite=100, unidade="°C"),
                prova(titulo="D1", refs=["D1"], estado="ver", motivo="continua"), prova("firmware", "Cenário «a»", "passou", "1 espera", []),
                *(prova("corrente", r, "passou", "1 mA", [r]) for r in n), pecas=("U1", "U2", "C1", "C2", "H1", "D1", *n))
    agora = res(prova(titulo="U1", refs=["U1"], estado="falhou", motivo="<b>90 °C</b>"), prova(titulo="U2", refs=["U2"]), prova(titulo="C1", refs=["C1"], estado="ver", motivo="1"),
                prova(titulo="J1", refs=["J1"], estado="ver", motivo="novo"), prova(titulo="H1", refs=["H1"], motivo="80 °C", valor=80, limite=100, unidade="°C"),
                prova(titulo="D1", refs=["D1"], estado="ver", motivo="continua"), prova("firmware", "Cenários", "nao_testado", "Há 1 por correr: «a».", []),
                *(prova("corrente", r, "nao_testado", "sem corrente", [r]) for r in n), pecas=("U1", "U2", "C1", "C2", "H1", "D1", "J1", *n))
    r = resposta(antes, agora)
    assert {x["tipo"] for x in r["comparacao"]["diferencas"]} == set(TIPOS)
    return r


def test_o_que_mudou_mostra_cada_diferenca_uma_vez(tmp_path, d):
    html, visiveis = js(tmp_path, "[t.mudancas(d, 0, new Set()), t.visiveis(d, true)]", d)
    linhas = re.findall(r'data-i="(\d+)".*?<span class="t">(.*?)</span>', html)
    esperadas = [(str(i), x["titulo"]) for i, x in enumerate(d["comparacao"]["diferencas"]) if x["tipo"] != "continua"]
    assert sorted(linhas) == sorted(esperadas)
    assert [visiveis[int(i)]["titulo"] for i, _ in linhas] == [t for _, t in linhas]  # carregar numa linha leva à peça dela
    assert re.findall(r'<section class="(\w+)"', html) == ["pior", "resolvido", "melhor", "novo", "desapareceu", "valor", "por_correr"]
    assert "&lt;b&gt;90 °C" in html and "<b>90" not in html and not re.search("undefined|null|NaN", html)
    dobra = re.search(r'<details class="nao_testado" data-dobra="pior nao_testado" ><summary>.*?<span>(.*?)</span><small>(\d+)</small>', html)
    assert dobra.groups() == ("Deixaram de se testar", "5") and html.count("<details") == 1  # só o que são muitas fica fechado
    assert "<em>Falhava, agora passa.</em> Antes: 85 °C" in html and "<b>Agora:</b> m." in html
    assert "<em>Passava, agora falha.</em>" in html and "<b>Antes:</b> m." in html
    assert "1 problema continua por resolver" in html


def test_sem_diferencas_diz_se(tmp_path, d):
    igual = resposta(d, d)
    html, resumo, mudou = js(tmp_path, "[t.mudancas(d, null, new Set()), t.resumo(d.comparacao), t.mudou(d.comparacao)]", igual)
    assert "Nenhuma prova mudou desde" in html and "<section" not in html and resumo == "Nada mudou" and not mudou
    pouco = resposta(res(prova(valor=60, limite=100, unidade="°C")), res(prova(valor=61, limite=100, unidade="°C")))
    html, resumo = js(tmp_path, "[t.mudancas(d, null, new Set()), t.resumo(d.comparacao)]", pouco)
    assert "Nenhuma prova mudou de estado" in html and "1 prova que passa mudou pouco de valor" in html and resumo == "Nenhum estado mudou"


def test_o_resumo_e_as_pecas_assinaladas(tmp_path, d):
    resumo, mudou, tudo, so_mudou, uma = js(tmp_path, "[t.resumo(d.comparacao), t.mudou(d.comparacao), t.assinaladas(t.visiveis(d, false), null, false), "
                                            "t.assinaladas(t.visiveis(d, true), null, true), t.assinaladas(t.visiveis(d, true), 0, true)]", d)
    assert re.sub("<.*?>", "", resumo) == "6 piores, 1 resolvido, 1 melhor" and mudou
    assert {(x["ref"], x["estado"]) for x in tudo} >= {("U1", "falhou"), ("D1", "ver"), ("R1", "nao_testado")} and "U2" not in {x["ref"] for x in tudo}
    assert {(x["ref"], x["estado"]) for x in so_mudou} == {("U1", "falhou"), ("U2", "passou"), ("C1", "ver"), ("J1", "ver")}  # sem as que continuam na mesma
    assert uma == [{"ref": "U1", "estado": "falhou"}]


def test_a_data_de_cada_versao(tmp_path, d):
    agora = 'new Date("2026-12-30T00:05")'
    casos = {"2026-12-30 00:01": "hoje, 00:01", "2026-12-29 23:59": "ontem, 23:59", "2026-12-28 09:00": "28/12, 09:00", "2025-06-01 09:00": "01/06/2025, 09:00", "?": "?"}
    assert js(tmp_path, f"{json.dumps(list(casos))}.map((x) => t.gravada(x, {agora}))") == list(casos.values())
    for dia, seguinte in (("2026-03-29", "2026-03-30"), ("2026-10-25", "2026-10-26")):  # os dias da mudança da hora têm 23 h e 25 h
        assert js(tmp_path, f't.gravada("{dia} 09:00", new Date("{seguinte}T23:30"))') == "ontem, 09:00"
    assert re.search(r'<option value="a">.*, 10:42 \(1 falhou, 2 a ver\)</option>', js(tmp_path, "t.versoes(d.comparacao)", d))
