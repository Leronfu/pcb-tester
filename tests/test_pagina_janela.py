"""A página da janela (ui/app.html) tem os elementos que o app.js usa, e cada id uma só vez."""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

UI = Path(__file__).resolve().parents[1] / "src" / "pcbsim" / "ui"


def test_ids_do_app_js_existem_no_app_html():
    html, js = (UI / "app.html").read_text(encoding="utf-8"), (UI / "app.js").read_text(encoding="utf-8")
    ids = Counter(re.findall(r'\sid="([^"]+)"', html))
    assert not [i for i, n in ids.items() if n > 1], "ids repetidos no app.html"
    usados = set(re.findall(r'\$\("([\w-]+)"\)', js))
    assert usados and not usados - set(ids), f"o app.js usa ids que não existem: {sorted(usados - set(ids))}"


def test_instrumentos_usam_o_mesmo_painel():
    html = (UI / "app.html").read_text(encoding="utf-8")
    for i in ("multimetro", "osc"):
        m = re.search(rf'<\w+ class="Instrumento" id="{i}" hidden>\s*<div class="TituloInst"><b>[^<]+</b><button class="fechar"', html)
        assert m, f"#{i} sem o título e o botão de fechar comuns (.Instrumento)"


def test_instrumentos_nao_acumulam_pedidos():
    """Os pedidos repetidos dos instrumentos esperam pela resposta anterior (aCada), senão enchem o servidor."""
    js = (UI / "app.js").read_text(encoding="utf-8")
    assert all(re.search(rf"\b{x}\.t = aCada\(", js) for x in ("mm", "ter", "en", "osc"))


def test_cada_aba_registada_existe():
    """As abas do app.js são das que o abas.js conhece, e cada aba de página tem a sua secção no app.html."""
    html, js, abas = ((UI / f).read_text(encoding="utf-8") for f in ("app.html", "app.js", "abas.js"))
    ordem = re.findall(r'"(\w+)"', re.search(r"const ORDEM = \[(.*?)\]", abas).group(1))
    registadas = re.findall(r'^registarAba\(\{ id: "(\w+)"', js, re.M)
    assert registadas and set(registadas) <= set(ordem)
    paginas = set(re.findall(r'^registarAba\(\{ id: "(\w+)".*pagina: true', js, re.M))
    assert paginas == set(re.findall(r'<section class="Pagina" id="aba-(\w+)" hidden>', html))


def test_modulos_da_janela_sao_servidos():
    """O app.js só importa módulos que o servidor serve."""
    from pcbsim import server

    js = (UI / "app.js").read_text(encoding="utf-8")
    assert set(re.findall(r'from "(/[\w.-]+)"', js)) <= set(server.STATIC)
