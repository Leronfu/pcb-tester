"""Modelos 3D criados ao gerar o .pcb_sim para as peças que não têm nenhum (criar_modelos3d.py)."""

import hashlib
import http.server
import json
import re
import shutil
import threading
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from pcbsim import componentes, criar_modelos3d, espaco, inicio, kicad_pcb, modelos3d, projeto_sim, servidor_mcp
from pcbsim.cli import main

EX = Path(__file__).resolve().parent.parent / "examples"
STEP = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
_DESCARREGAR = modelos3d._descarregar
CAP, IND = "Teste:CP_Radial_D10.0mm_P5.00mm", "Teste:L_12x8mm_H8mm"
OFICIAL = "${KICAD9_3DMODEL_DIR}/Teste.3dshapes/L_12x8mm_H8mm.wrl"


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
    assert [ent[IND][k] for k in modelos3d.MEDIDAS] == [12, 8, 8]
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
        assert m["centro"] == (5, -2)
        # KiCad: no lado de baixo o modelo roda 180° à volta do X (Y do modelo = Y do ficheiro); em cima, Y do modelo = -Y.
        y = m["centro"][1] * (1 if lado == "B" else -1)
        x1, y1, x2, y2 = fp["caixa"]
        assert (m["centro"][0], y) == ((x1 + x2) / 2, (y1 + y2) / 2)
        assert m["pinos"] == [pytest.approx((0, 0), abs=1e-3), pytest.approx((5, 0), abs=1e-3)]
        assert _caixa_do_wrl(criar_modelos3d.wrl(m)) == pytest.approx([-1, -6, 0, 11, 2, 8], abs=1e-3)


def _caixa_do_wrl(texto):
    """[x1, y1, z1, x2, y2, z2] em mm de todas as partes de um modelo criado."""
    caixas = []
    for x, y, z, solido in re.findall(r"translation (\S+) (\S+) (\S+).*?geometry (.*?) \}", texto, re.S):
        n = [float(v) for v in re.findall(r"-?\d+\.\d+", solido)]
        w, d, h = n if solido.startswith("Box") else (2 * n[0], 2 * n[0], n[1])
        c = [float(v) for v in (x, y, z)]
        caixas.append([v * 2.54 for v in (c[0] - w / 2, c[1] - d / 2, c[2] - h / 2, c[0] + w / 2, c[1] + d / 2, c[2] + h / 2)])
    return [min(c[i] for c in caixas) for i in range(3)] + [max(c[i] for c in caixas) for i in range(3, 6)]


@pytest.mark.parametrize("w, d, h", [(12, 8, 8), (3, 14, 0.5), (1, 1, 30)])
@pytest.mark.parametrize("tipo", ["", "generico", "condensador", *sorted({k for _, _, k in kicad_pcb.HEIGHTS})])
@pytest.mark.parametrize("forma", modelos3d.FORMAS)
def test_o_desenho_tem_sempre_as_medidas_da_peca(forma, tipo, w, d, h):
    """As partes (pinos, blindagem, parafusos) nunca saem das medidas nem ficam aquém: as folgas não enganam."""
    if forma == "cilindro":
        d = w
    m = {"forma": forma, "tipo": tipo, "largura_mm": w, "comprimento_mm": d, "altura_mm": h, "centro": (3, -1),
         "pinos": [(3, -1), (3 + w / 2 - 0.01, -1), (3, -1 - d / 2 + 0.01), (99, 99)]}
    assert _caixa_do_wrl(criar_modelos3d.wrl(m)) == pytest.approx([3 - w / 2, -1 - d / 2, 0, 3 + w / 2, -1 + d / 2, h], abs=1e-3)


def test_corpo_redondo_pela_fab(tmp_path):
    f = tmp_path / "a.kicad_pcb"
    circulo = '(fp_circle (center 2 0) (end 7 0) (layer "F.Fab"))'
    fps = [_fp("Meu:Bobina", "L1", "F", 0, (-3, -5, 7, 5), circulo), _fp("Meu:Caixa", "L2", "F", 0, (-3, -5, 7, 5), circulo.replace("7 0", "2.5 0")),
           _fp("Meu:Deitado_Horizontal", "L3", "F", 0, (-3, -5, 7, 5), circulo)]
    f.write_text(f"(kicad_pcb (version 20240108) {''.join(fps)})", encoding="utf-8")
    assert [criar_modelos3d.medir(c)["forma"] for c in kicad_pcb.parse_pcb(f)["componentes"]] == ["cilindro", "caixa", "caixa"]


@pytest.fixture
def oficial(tmp_path, monkeypatch):
    """Uma biblioteca oficial do KiCad a fingir: um servidor com os modelos que se puserem em `.pasta`."""
    pasta = tmp_path / "oficial"
    pasta.mkdir()
    pedidos = []

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a):
            super().__init__(*a, directory=str(pasta))

        def log_message(self, *a):
            pedidos.append(f"{self.command} {self.path}")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(modelos3d, "OFICIAL", f"http://127.0.0.1:{srv.server_address[1]}/")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield SimpleNamespace(pasta=pasta, pedidos=pedidos)
    srv.shutdown()


def _com_modelo(kicad, ficheiro):
    """O footprint da L90 passa a indicar este modelo."""
    f = next(kicad.glob("*.kicad_pcb"))
    l90 = (IND, "L90", "F", 45, (-1, -2, 11, 6))
    texto = f.read_text(encoding="utf-8")
    assert _fp(*l90) in texto
    f.write_text(texto.replace(_fp(*l90), _fp(*l90, f'(model "{ficheiro}")')), encoding="utf-8")


def test_um_footprint_oficial_com_um_modelo_que_nao_existe(kicad, oficial, capsys, monkeypatch):
    """Muitos footprints do KiCad apontam para um modelo que a biblioteca oficial nunca teve."""
    monkeypatch.setattr(modelos3d, "_descarregar", _DESCARREGAR)
    _com_modelo(kicad, OFICIAL)
    for c in kicad_pcb.parse_pcb(next(kicad.glob("*.kicad_pcb")))["componentes"]:  # as do exemplo existem
        for m in c["modelos"]:
            if "Teste" not in m["ficheiro"]:
                g = oficial.pasta / m["ficheiro"].split("}/")[1].replace(".wrl", ".step")
                g.parent.mkdir(exist_ok=True)
                g.write_bytes(STEP)
    sim = _criar(kicad)
    assert "L90: 8 mm" in capsys.readouterr().out and oficial.pedidos and all(p.startswith("HEAD") for p in oficial.pedidos)
    comp, ent = _ler(sim)
    assert set(ent) == {CAP, IND} and comp["L90"]["modelos"][0]["criado"]
    assert modelos3d.obter(comp["R1"]["modelos"][0]["ficheiro"], kicad) == (STEP, "step")  # as outras continuam a vir do KiCad
    # A resposta fica guardada: nem a janela nem uma geração nova voltam a perguntar.
    oficial.pedidos.clear()
    assert main(["criar", str(kicad), "--substituir"]) == 0
    assert modelos3d.obter(OFICIAL, kicad) is None
    assert not [p for p in oficial.pedidos if "Teste" in p]
    # Se um dia o KiCad o fizer, ganha ao criado.
    (oficial.pasta / "Teste.3dshapes").mkdir()
    (oficial.pasta / "Teste.3dshapes" / "L_12x8mm_H8mm.step").write_bytes(STEP)
    assert main(["modelos3d", str(sim), "--descarregar"]) == 0
    comp, _ = _ler(sim)
    assert comp["L90"]["modelos"][0]["ficheiro"].endswith("L_12x8mm_H8mm.wrl") and not comp["L90"]["modelos"][0].get("criado")


def test_sem_rede_nao_se_supoe_que_o_modelo_nao_existe(kicad, capsys):
    _com_modelo(kicad, OFICIAL)
    comp, ent = _ler(_criar(kicad))
    out = capsys.readouterr().out
    assert set(ent) == {CAP} and not comp["L90"]["modelos"][0].get("criado")
    assert re.search(r"não consegui perguntar à biblioteca oficial do KiCad .*L90", out) and "C90, C91: 16 mm" in out


def test_existe(oficial):
    (oficial.pasta / "a.step").write_bytes(STEP)
    (oficial.pasta / "entrar.html").write_text("<html>")
    assert [componentes.existe(modelos3d.OFICIAL + f) for f in ("a.step", "b.step", "entrar.html")] == [True, False, None]
    assert componentes.existe("http://127.0.0.1:9/a.step") is None


@pytest.mark.parametrize("rel", ["a.3dshapes/../../../x.step", "/tmp/a.3dshapes/x.step"])
def test_um_caminho_que_sai_da_cache_nao_e_oficial(tmp_path, rel):
    assert modelos3d.resolve("${KICAD9_3DMODEL_DIR}/" + rel, tmp_path)[1] is None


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
    _com_modelo(kicad, "${KIPRJMOD}/l.step")
    sim = _criar(kicad)
    placa = kicad_pcb.parse_pcb(next(kicad.glob("*.kicad_pcb")))
    l90 = next(c for c in placa["componentes"] if c["ref"] == "L90")
    modelos3d.aplicar(placa, sim.parent)
    assert l90["modelos"][0]["criado"]
    (kicad / "l.step").write_bytes(STEP)
    for quem in (modelos3d.aplicar(placa, sim.parent), modelos3d.aplicar(placa, sim.parent)):  # com a placa já aberta
        assert l90["modelos"][0]["ficheiro"] == "${KIPRJMOD}/l.step" and quem in (["L90"], [])
    assert _ler(sim)[0]["L90"]["modelos"][0]["ficheiro"] == "${KIPRJMOD}/l.step"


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


@pytest.mark.parametrize("nome, altura, tipo", [
    ("Capacitor_THT:CP_Radial_D10.0mm_P5.00mm", 16, "generico"), ("Capacitor_THT:CP_Radial_D5.0mm_P2.50mm", 11, "generico"),
    ("Capacitor_SMD:CP_Elec_6.3x7.7", 7.7, "generico"), ("Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm", 5, "generico"), ("X:L_12x12mm_H8mm", 8, "generico"),
    ("Inductor_SMD:L_10.4x10.4_H4.8", 4.8, "smd"), ("Inductor_SMD:L_Bourns_SDR0604", 3, "smd"), ("Buzzer_Beeper:Buzzer_12x9.5RM7.6", 9.5, "generico"),
    ("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P10.16mm_Horizontal", 2.5, "generico"), ("Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P2.54mm_Vertical", 9.3, "generico"),
    ("Package_TO_SOT_THT:TO-220-3_Vertical", 21.5, "smd"), ("Package_TO_SOT_THT:TO-220-3_Horizontal_TabDown", 4.5, "smd"), ("X:TO-247-3_Vertical", 25.5, "generico"),
    ("LED_THT:LED_D3.0mm_Horizontal_O3.81mm_Z2.0mm", 3.8, "led"), ("LED_THT:LED_D5.0mm", 8.6, "led5"), ("Diode_SMD:D_SMB_Modified", 2.2, "smd"),
    ("Resistor_SMD:R_0805_2012Metric", 0.6, "passivo"), ("Fuse:Fuse_1206_3216Metric", 0.65, "passivo"), ("Fuse:Fuse_Bourns_MF-RG700", 11.5, "generico"),
    # Nas bibliotecas do KiCad, um bocado do nome não engana: BarRELjack, FLANge, xxUIR, MountingHoles.
    ("Connector_BarrelJack:BarrelJack_Horizontal", 9, "jack"), ("Connector_Phoenix_MC:PhoenixContact_MCV_1,5_2-GF-3.5_1x02_P3.50mm_Vertical_ThreadedFlange", 8.5, "terminal"),
    ("Converter_DCDC:Converter_DCDC_TRACO_THN10-xxxxUIR_THT", 10, "generico"), ("Connector_Dsub:DSUB-9_Female_Horizontal_MountingHolesOffset10.89mm", 12.5, "generico"),
    ("Connector_Harting:Harting_har-flex_MountingHoles", 6.5, "generico"), ("MountingHole:MountingHole_3.2mm_M3", 0, "nenhum"), ("X:RELAY_SRD", 15.5, "rele"),
])
def test_altura_e_tipo_pelo_nome(nome, altura, tipo):
    assert kicad_pcb.classify(nome, "X1") == (altura, tipo)
