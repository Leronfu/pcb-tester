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
    for i in ("multimetro", "termica", "osc"):
        m = re.search(rf'<\w+ class="Instrumento" id="{i}" hidden>\s*<div class="TituloInst"><b>[^<]+</b><button class="fechar"', html)
        assert m, f"#{i} sem o título e o botão de fechar comuns (.Instrumento)"


def test_instrumentos_nao_acumulam_pedidos():
    """Os pedidos repetidos dos instrumentos esperam pela resposta anterior (aCada), senão enchem o servidor."""
    js = (UI / "app.js").read_text(encoding="utf-8")
    assert all(re.search(rf"\b{x}\.t = aCada\(", js) for x in ("mm", "ter", "osc"))
