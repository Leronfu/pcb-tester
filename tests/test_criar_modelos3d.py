"""Modelos 3D criados ao gerar o .pcb_sim para as peças que não têm nenhum (criar_modelos3d.py)."""

import hashlib
import json
import re
import shutil
import tomllib
from pathlib import Path

import pytest

from pcbsim import criar_modelos3d, espaco, inicio, kicad_pcb, modelos3d, projeto_sim, servidor_mcp
from pcbsim.cli import main

EX = Path(__file__).resolve().parent.parent / "examples"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
CAP, IND = "Teste:CP_Radial_D10.0mm_P5.00mm", "Teste:L_12x8mm_H8mm"


def _fp(lib, ref, lado, rot, corpo, extra=""):
    """Footprint com o corpo (x1, y1, x2, y2) na camada Fab, como o KiCad o escreve nesse lado (em baixo, Y espelhado)."""
    x1, y1, x2, y2 = corpo if lado == "F" else (corpo[0], -corpo[3], corpo[2], -corpo[1])
    return f'''
  (footprint "{lib}" (layer "{lado}.Cu") (at 110 90 {rot})
    (property "Reference" "{ref}" (at 0 0) (layer "{lado}.SilkS"))
    (property "Value" "x" (at 0 0) (layer "{lado}.Fab"))
    (fp_rect (start {x1} {y1}) (end {x2} {y2}) (layer "{lado}.Fab"))
    (pad "1" thru_hole circle (at 0 0 {rot}) (size 1.6 1.6) (drill 0.8) (layers "*.Cu"))
    (pad "2" thru_hole circle (at 5 0 {rot}) (size 1.6 1.6) (drill 0.8) (layers "*.Cu")){extra})
'''


@pytest.fixture
def kicad(tmp_path, monkeypatch):
    """O exemplo potenciometro com três peças sem modelo: um condensador de cada lado e uma bobina rodada."""
    monkeypatch.setattr(modelos3d, "SISTEMA", [])
    monkeypatch.setattr(modelos3d, "cache", lambda: tmp_path / "cache")
    monkeypatch.setattr(modelos3d, "_descarregar", lambda rel: pytest.fail("a geração não descarrega modelos"))
    for v in ("KICAD10_3DMODEL_DIR", "KICAD9_3DMODEL_DIR", "KICAD8_3DMODEL_DIR", "KICAD7_3DMODEL_DIR", "KICAD6_3DMODEL_DIR", "KISYS3DMOD"):
        monkeypatch.delenv(v, raising=False)
    d = tmp_path / "kicad"
    shutil.copytree(EX / "potenciometro", d, ignore=shutil.ignore_patterns("*.pcb_sim", ".pcbsim", ".pio"))
    f = next(d.glob("*.kicad_pcb"))
    corpo = (-2.5, -5, 7.5, 5)
    novas = _fp(CAP, "C90", "F", 90, corpo) + _fp(CAP, "C91", "B", 0, corpo) + _fp(IND, "L90", "F", 45, (-1, -2, 11, 6))
    f.write_text(f.read_text(encoding="utf-8").rstrip().removesuffix(")") + novas + ")\n", encoding="utf-8")
    return d


def _impressao(d: Path) -> dict:
    return {str(f.relative_to(d)): hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(d.rglob("*")) if f.is_file()}


def _mcp(nome, **args):
    r = servidor_mcp.tratar({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": nome, "arguments": args}})["result"]
    return r["isError"], r["content"][0]["text"]


def _ler(sim: Path):
    """(placa com os modelos postos, entradas do modelos3d.toml do projeto por chave)."""
    cfg = projeto_sim.carregar(sim)
    placa = kicad_pcb.parse_pcb(cfg.pcb_path)
    modelos3d.aplicar(placa, cfg.pasta)
    toml = modelos3d.dir_projeto(cfg.pasta) / modelos3d.TOML
    ent = {d.get("footprint") or d.get("ref"): d for d in tomllib.loads(toml.read_text(encoding="utf-8"))["modelo"]}
    return {c["ref"]: c for c in placa["componentes"]}, ent


def _criar(kicad) -> Path:
    assert main(["criar", str(kicad)]) == 0
    return next(espaco.raiz().glob("*/*.pcb_sim"))


def _pelo_inicio(kicad, tmp_path):
    notas = []
    p = espaco.Espaco.carregar().importar_kicad(kicad, notas=notas)
    return Path(p["placas"][0]["pcb_sim"]), "\n".join(notas)


def _pelo_mcp(kicad, tmp_path):
    erro, t = _mcp("criar_pcb_sim", projeto=str(kicad))
    assert not erro, t
    return next(espaco.raiz().glob("*/*.pcb_sim")), t


def _pelo_mcp_com_destino(kicad, tmp_path):
    (tmp_path / "sim").mkdir()
    erro, t = _mcp("criar_pcb_sim", projeto=str(kicad), destino=str(tmp_path / "sim" / "a.pcb_sim"))
    assert not erro, t
    return tmp_path / "sim" / "a.pcb_sim", t


@pytest.mark.parametrize("caminho", ["terminal", "terminal -o", _pelo_inicio, _pelo_mcp, _pelo_mcp_com_destino])
def test_gerar_cria_os_modelos_em_falta(kicad, tmp_path, capsys, caminho):
    antes = _impressao(kicad)
    if callable(caminho):
        sim, texto = caminho(kicad, tmp_path)
    elif caminho == "terminal":
        sim = _criar(kicad)
        texto = capsys.readouterr().out
    else:
        sim = tmp_path / "saida" / "a.pcb_sim"
        sim.parent.mkdir()
        assert main(["criar", str(kicad), "-o", str(sim)]) == 0
        texto = capsys.readouterr().out
    assert _impressao(kicad) == antes
    assert "C90, C91: 16 mm" in texto and "L90: 8 mm" in texto and "supostas" in texto
    comp, ent = _ler(sim)
    for ref in ("C90", "C91", "L90"):
        assert comp[ref]["modelos"][0]["criado"] and comp[ref]["altura_estado"] == "suposta"
    assert comp["C90"]["modelos"] == comp["C91"]["modelos"]  # o mesmo modelo serve aos dois lados
    assert ent[CAP]["forma"] == "cilindro" and ent[IND]["forma"] == "caixa"
    assert [ent[IND][k] for k in modelos3d.MEDIDAS] == [12, 8, 8] and ent[IND]["centro_mm"] == [5, -2]
    assert all(e["supostas"] == ["altura_mm"] for e in ent.values())
    # Uma peça com modelo na biblioteca oficial, por descarregar, não conta como em falta.
    assert not any(c.get("modelos") and c["modelos"][0].get("criado") for r, c in comp.items() if r not in ("C90", "C91", "L90"))


def test_o_corpo_fica_no_sitio_do_footprint_dos_dois_lados(kicad):
    """O centro do modelo, levado para a placa como o KiCad faz, cai no centro da Fab."""
    corpo = (-1, -2, 11, 6)
    for lado in "FB":
        f = kicad / f"{lado}.kicad_pcb"
        f.write_text(f'(kicad_pcb (version 20240108) {_fp(IND, "L1", lado, 30, corpo)})', encoding="utf-8")
        fp = kicad_pcb.parse_pcb(f)["componentes"][0]
        m = criar_modelos3d.medir(fp)
        assert m["centro_mm"] == [5, -2]
        # KiCad: no lado de baixo o modelo roda 180° à volta do X (Y do modelo = Y do ficheiro); em cima, Y do modelo = -Y.
        y = m["centro_mm"][1] * (1 if lado == "B" else -1)
        x1, y1, x2, y2 = fp["caixa"]
        assert (m["centro_mm"][0], y) == ((x1 + x2) / 2, (y1 + y2) / 2)
        t = [float(v) * 2.54 for v in re.search(r"translation (\S+) (\S+) (\S+)", criar_modelos3d.wrl(m)).groups()]
        assert t == pytest.approx([5, -2, 4], abs=1e-3)


def test_confirmar_e_gerar_outra_vez(kicad, capsys):
    sim = _criar(kicad)
    base = modelos3d.dir_projeto(sim.parent)
    assert main(["modelos3d", str(sim), "--para", "C91", "--altura", "12,5", "--fonte", "datasheet, p. 3"]) == 0
    assert "Confirmado para C90, C91" in capsys.readouterr().out
    assert len(list(base.glob("CP_Radial*.wrl"))) == 1  # o modelo antigo foi-se
    for _ in range(2):
        comp, ent = _ler(sim)
        assert comp["C90"]["altura"] == comp["C91"]["altura"] == 12.5 and comp["C90"]["altura_estado"] == "confirmada"
        assert ent[CAP]["supostas"] == [] and ent[CAP]["fonte_medidas"] == "datasheet, p. 3" and ent[IND]["supostas"] == ["altura_mm"]
        assert main(["criar", str(kicad), "--substituir"]) == 0
        assert "C90, C91: 12,5 mm" in capsys.readouterr().out.split("Alturas confirmadas")[1]
    antes = _impressao(base)
    assert main(["modelos3d", str(sim), "--criar"]) == 0
    assert _impressao(base) == antes
    assert main(["modelos3d", str(sim), "--para", "L90", "--forma", "cilindro"]) == 0
    _, ent = _ler(sim)
    assert ent[IND]["forma"] == "cilindro" and ent[IND]["largura_mm"] == ent[IND]["comprimento_mm"] == 8 and ent[IND]["supostas"] == ["altura_mm"]


def test_um_footprint_que_muda_muda_o_modelo(kicad):
    sim = _criar(kicad)
    assert main(["modelos3d", str(sim), "--para", "L90", "--altura", "9"]) == 0
    f = next(kicad.glob("*.kicad_pcb"))
    f.write_text(f.read_text(encoding="utf-8").replace("(end 11 6)", "(end 14 6)"), encoding="utf-8")
    assert main(["criar", str(kicad), "--substituir"]) == 0
    _, ent = _ler(sim)
    assert [ent[IND][k] for k in modelos3d.MEDIDAS] == [15, 8, 9] and ent[IND]["supostas"] == []


def test_medidas_mudadas_a_mao_contam_como_confirmadas(kicad):
    sim = _criar(kicad)
    toml = modelos3d.dir_projeto(sim.parent) / modelos3d.TOML
    texto = toml.read_text(encoding="utf-8")
    toml.write_text("# as minhas notas\n" + texto.replace("altura_mm = 8.0", "altura_mm = 9.5"), encoding="utf-8")
    assert any("--criar" in e for e in modelos3d.associacoes(sim.parent).erros)
    assert main(["modelos3d", str(sim), "--criar"]) == 0
    comp, ent = _ler(sim)
    assert ent[IND]["altura_mm"] == 9.5 and ent[IND]["supostas"] == [] and comp["L90"]["altura_estado"] == "confirmada"
    assert "x 9.5 mm" in Path(comp["L90"]["modelos"][0]["ficheiro"]).read_text(encoding="utf-8")
    assert ent[CAP]["supostas"] == ["altura_mm"] and toml.read_text(encoding="utf-8").startswith("# as minhas notas")
    assert not modelos3d.associacoes(sim.parent).erros


def test_um_modelo_importado_ganha_ao_criado_e_fica(kicad, tmp_path):
    sim = _criar(kicad)
    assert main(["modelos3d", str(sim), "--para", "C90", "--altura", "12.5"]) == 0
    step = tmp_path / "cap.step"
    step.write_bytes(STEP)
    modelos3d.importar(step, footprint=CAP)  # na biblioteca do utilizador, como a janela faz
    comp, _ = _ler(sim)
    assert comp["C90"]["modelos"][0]["ficheiro"].endswith(".step") and comp["C90"]["altura"] == 12.5
    modelos3d.importar(step, footprint=IND, pasta_projeto=sim.parent)  # no projeto, sem --substituir
    toml = modelos3d.dir_projeto(sim.parent) / modelos3d.TOML
    antes = toml.read_bytes()
    assert main(["criar", str(kicad), "--substituir"]) == 0
    comp, ent = _ler(sim)
    assert ent[IND]["ficheiro"].endswith(".step") and "criado" not in comp["L90"]["modelos"][0] and toml.read_bytes() == antes


def test_importar_por_cima_do_criado_guarda_a_altura_confirmada(kicad, tmp_path):
    sim = _criar(kicad)
    assert main(["modelos3d", str(sim), "--para", "C90", "--altura", "12.5"]) == 0
    step = tmp_path / "cap.step"
    step.write_bytes(STEP)
    a = modelos3d.importar(step, footprint=CAP, pasta_projeto=sim.parent)
    assert a.altura == 12.5 and a.altura_confirmada and not a.forma


def test_um_modelo_do_kicad_que_aparece_depois_ganha(kicad):
    sim = _criar(kicad)
    f = next(kicad.glob("*.kicad_pcb"))
    (kicad / "l.step").write_bytes(STEP)
    pcb = f.read_text(encoding="utf-8").replace(_fp(IND, "L90", "F", 45, (-1, -2, 11, 6)),
                                                _fp(IND, "L90", "F", 45, (-1, -2, 11, 6), '(model "${KIPRJMOD}/l.step")'))
    f.write_text(pcb, encoding="utf-8")
    comp, _ = _ler(sim)
    assert comp["L90"]["modelos"][0]["ficheiro"] == "${KIPRJMOD}/l.step"


def test_confirmar_so_a_altura_de_uma_peca_com_modelo(kicad, capsys):
    sim = _criar(kicad)
    comp, _ = _ler(sim)
    ref, fp = next((r, c) for r, c in comp.items() if c["modelos"] and not c["modelos"][0].get("criado") and c["tipo"] != "nenhum")
    assert main(["modelos3d", str(sim), "--para", ref, "--altura", "3"]) == 0
    comp, ent = _ler(sim)
    assert (comp[ref]["altura"], comp[ref]["altura_estado"]) == (3, "confirmada") and comp[ref]["modelos"] == fp["modelos"]
    assert "ficheiro" not in ent[fp["lib"]]
    assert main(["modelos3d", str(sim), "--para", ref, "--largura", "3"]) == 1
    assert "só se confirma a altura" in capsys.readouterr().err


def test_a_altura_confirmada_para_uma_peca_estica_o_modelo_dela(kicad):
    sim = _criar(kicad)
    toml = modelos3d.dir_projeto(sim.parent) / modelos3d.TOML
    toml.write_text(toml.read_text(encoding="utf-8") + '\n[[modelo]]\nref = "C91"\naltura_mm = 32\n', encoding="utf-8")
    comp, _ = _ler(sim)
    assert comp["C91"]["altura"] == 32 and comp["C91"]["modelos"][0]["escala"] == [1, 1, 2]
    assert comp["C90"]["altura"] == 16 and comp["C90"]["modelos"][0]["escala"] == [1, 1, 1]


@pytest.mark.parametrize("altura", ["0", "-3", "nan", "inf", "9999", "alta"])
def test_medidas_impossiveis(kicad, capsys, altura):
    sim = _criar(kicad)
    antes = _impressao(sim.parent)
    assert main(["modelos3d", str(sim), "--para", "C90", f"--altura={altura}"]) == 1
    assert "altura" in capsys.readouterr().err and _impressao(sim.parent) == antes


def test_entradas_com_medidas_erradas(tmp_path):
    base = modelos3d.dir_projeto(tmp_path)
    base.mkdir(parents=True)
    casos = ['altura_mm = 0', 'altura_mm = "3"', 'altura_mm = 3\nlargura_mm = 2', 'altura_mm = 3\nsupostas = ["cor"]',
             'forma = "cone"\nficheiro = "a.wrl"', 'forma = "caixa"\nficheiro = "a.wrl"\naltura_mm = 3',
             'forma = "cilindro"\nficheiro = "a.wrl"\naltura_mm = 3\nlargura_mm = 3\ncomprimento_mm = 4']
    (base / modelos3d.TOML).write_text("".join(f'[[modelo]]\nfootprint = "F{i}"\n{c}\n\n' for i, c in enumerate(casos)), encoding="utf-8")
    ass = modelos3d.associacoes(tmp_path)
    assert len(ass.erros) == len(casos) and not ass.mapa


def test_toml_estragado_nao_impede_a_geracao(kicad, capsys):
    sim = _criar(kicad)
    toml = modelos3d.dir_projeto(sim.parent) / modelos3d.TOML
    toml.write_text("[[modelo]\n", encoding="utf-8")
    assert main(["criar", str(kicad), "--substituir"]) == 0
    assert capsys.readouterr().out.count("não consigo ler") == 1 and toml.read_text(encoding="utf-8") == "[[modelo]\n"


def test_nunca_na_pasta_do_kicad(kicad, capsys):
    antes = _impressao(kicad)
    assert main(["criar", str(kicad), "-o", str(kicad / "a.pcb_sim")]) == 0  # o sítio pediu-o quem o escreveu
    assert "não escreve" in capsys.readouterr().out
    (kicad / "a.pcb_sim").unlink()
    assert _impressao(kicad) == antes


def test_um_passo_novo_entra_antes_do_ultimo_recurso(kicad, monkeypatch, tmp_path):
    """Como a #140 vai fazer: um passo dá modelo a uma peça e o seguinte só vê as que sobram."""
    step = tmp_path / "x.step"
    step.write_bytes(STEP)
    vistos = []

    def de_fora(p):
        vistos.append(sorted(c["ref"] for c in p.faltam))
        modelos3d.importar(step, footprint=IND, pasta_projeto=p.pasta)

    monkeypatch.setattr(criar_modelos3d, "PASSOS", [de_fora, criar_modelos3d.criar_simples])
    comp, ent = _ler(_criar(kicad))
    assert vistos == [["C90", "C91", "L90"]] and "forma" not in ent[IND] and ent[CAP]["forma"] == "cilindro"


def test_a_ia_propoe_e_so_grava_com_o_codigo(kicad):
    sim = _criar(kicad)
    args = {"projeto": str(sim), "para": "C90", "datasheet": "https://exemplo.pt/cap.pdf", "medidas": {"altura_mm": {"valor": 12.5, "pagina": 3}}}
    antes = _impressao(sim.parent)
    erro, t = _mcp("propor_modelo3d", **args)
    assert not erro and "altura: 12,5 mm" in t and "p. 3" in t and "C90, C91" in t and _impressao(sim.parent) == antes
    codigo = re.search(r"Código da proposta: (\w+)", t)[1]
    for mau in ({"codigo": "x"}, {}, {"codigo": codigo, "medidas": {"altura_mm": {"valor": 13, "pagina": 3}}}):
        erro, t = _mcp("guardar_modelo3d", **{**args, **mau})
        assert erro and _impressao(sim.parent) == antes
    erro, t = _mcp("guardar_modelo3d", **args, codigo=codigo)
    assert not erro, t
    comp, ent = _ler(sim)
    assert comp["C91"]["altura_estado"] == "confirmada" and ent[CAP]["fonte_medidas"] == "https://exemplo.pt/cap.pdf: altura p. 3"
    erro, t = _mcp("modelos3d_em_falta", projeto=str(sim))
    assert {i["ref"]: i["altura_estado"] for i in json.loads(t.split("Dados (JSON):\n")[1])["criados"]} == {"C90": "confirmada", "C91": "confirmada", "L90": "suposta"}
    for medidas in ({"altura_mm": 12}, {"altura_mm": {"valor": 12}}, {"altura_mm": {"valor": -1, "pagina": 1}}, {"cor": {"valor": 1, "pagina": 1}}, {}):
        assert _mcp("propor_modelo3d", **{**args, "medidas": medidas})[0]


def test_a_janela_confirma_a_altura(kicad):
    from pcbsim import janela

    sim = _criar(kicad)
    app = janela.Aplicacao(janela.Opcoes(sem_kicad_cli=True))
    app.abrir(str(sim))
    api = janela.Api(app, inicio.Estado())
    r = api.confirmar_altura3d("C91", "12,5")
    assert set(r["componentes"]) == {"C90", "C91"} and r["componentes"]["C90"]["altura_estado"] == "confirmada"
    assert app.projeto.mudou() == []
    assert "só o número" in api.confirmar_altura3d("C91", "alta")["erro"] and "maior do que 0" in api.confirmar_altura3d("C91", "0")["erro"]


@pytest.mark.parametrize("nome, altura", [
    ("Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", 16), ("Capacitor_THT:CP_Radial_D5.0mm_P2.50mm", 11), ("X:L_12x12mm_H8mm", 8),
    ("Capacitor_SMD:CP_Elec_6.3x7.7", 7.7), ("Package_TO_SOT_THT:TO-220-3_Vertical", 20), ("Package_TO_SOT_THT:TO-220-3_Horizontal_TabDown", 5),
    ("Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm", 7), ("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal", 2.5),
    ("Resistor_SMD:R_0805_2012Metric", 0.6), ("MountingHole:MountingHole_3.2mm_M3", 0),
])
def test_altura_pelo_nome(nome, altura):
    assert kicad_pcb.classify(nome, "X1")[0] == altura
