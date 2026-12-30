"""Modelos 3D criados pelo pcbsim para as peças que não têm nenhum, ao gerar o .pcb_sim.

Um modelo criado é uma caixa ou um cilindro em pé com o tamanho e a posição do corpo no
footprint (camada Fab). O que o footprint não diz, a começar pela altura (o `kicad_pcb.classify`
supõe-na pelo nome), fica em `supostas` no modelos3d.toml até alguém o confirmar: no ficheiro, com
`pcbsim modelos3d --altura`, na janela, ou com as medidas que a IA leu na datasheet e a pessoa aceitou.

Fica tudo ao lado do .pcb_sim, em `pcbsim-biblioteca/modelos3d/`; nunca se escreve na
pasta do KiCad nem na do firmware. Nada disto muda a simulação, o cobre nem o passa/falha.

`PASSOS` são as maneiras de arranjar um modelo para uma peça que o KiCad não tem, pela
ordem em que se tentam: cada passo recebe só as peças que os anteriores deixaram sem modelo.
"""

from __future__ import annotations

import hashlib
import json
import re
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import kicad_pcb, modelos3d
from .modelos3d import FALTAM, MEDIDAS, ErroModelo, _mm

ORIGEM = "criado pelo pcbsim"
_POLEGADA_WRL = 2.54  # o VRML do KiCad está em décimos de polegada
_CILINDRO = re.compile(r"_Radial|CP?_Elec_\d|LED_D\d", re.I)  # os que a Fab não desenha com um círculo inteiro
NOMES = {"largura_mm": "largura", "comprimento_mm": "comprimento", "altura_mm": "altura"}


# ---------------------------------------------------------------------------
# Do footprint às medidas, e das medidas ao ficheiro


def medir(fp: dict) -> dict:
    """O que o footprint diz do corpo da peça: forma, medidas, que medidas são supostas e quais
    são do footprint (seguem-no quando ele muda). O centro e os pinos, que só servem para o
    desenho, vão no referencial do modelo (Y para cima)."""
    nome = fp["lib"].split(":")[-1]
    x1, y1, x2, y2 = fp["caixa"]
    supostas = ["altura_mm"]
    if fp.get("caixa_de", "fab") != "fab":
        supostas = list(MEDIDAS)
    if fp.get("caixa_de") == "pads" and fp["pads"]:  # os centros dos pads não chegam ao fim deles
        folga = max(min(p["w"], p["h"]) for p in fp["pads"]) / 2
        x1, y1, x2, y2 = x1 - folga, y1 - folga, x2 + folga, y2 + folga
    w, d = max(x2 - x1, 0.4), max(y2 - y1, 0.4)
    deitada = "Horizontal" in nome
    forma = "cilindro" if (fp.get("redondo") or _CILINDRO.search(nome)) and not deitada else "caixa"
    if forma == "cilindro":
        w = d = min(w, d)
    # Um footprint no lado de baixo está no ficheiro com o Y espelhado; o modelo é o mesmo dos dois lados.
    s = 1 if fp.get("lado") == "B" else -1
    pinos = [kicad_pcb._rot(p["x"] - fp["x"], p["y"] - fp["y"], -fp["rot"]) for p in fp["pads"]]
    return {"forma": forma, "largura_mm": round(w, 3), "comprimento_mm": round(d, 3),
            "altura_mm": round(kicad_pcb.classify(fp["lib"], fp["ref"])[0], 3), "supostas": supostas,
            "do_footprint": [k for k in MEDIDAS if k not in supostas],
            "tipo": "condensador" if fp["tipo"] == "passivo" and fp["ref"].startswith("C") else "" if deitada and fp["tipo"] in ("header", "led", "led5") else fp["tipo"],
            "centro": ((x1 + x2) / 2, s * (y1 + y2) / 2), "pinos": [(x, s * y) for x, y in pinos]}


_CORES = {"preto": "1b1b1d", "cinzento": "2f3134", "metal": "c9ccd1", "ceramica": "b89a6b", "azul": "1d4fb5", "verde": "2c8a4f",
          "modulo": "18242c", "branco": "eeeeea", "ouro": "e2b84f", "lente": "772222"}  # as das formas simples da janela


def _partes(m: dict) -> list[tuple]:
    """O desenho do modelo: (sólido, x, y, base, largura, comprimento, altura, cor), pelo tipo de peça, como as
    formas simples da janela. Todas as partes cabem nas medidas da peça e, juntas, chegam a elas: as folgas não enganam."""
    w, d, h = (float(m[k]) for k in MEDIDAS)
    cx, cy = m["centro"]
    caixa = lambda lw, ld, base, lh, cor, x=cx, y=cy: ("caixa", x, y, base, lw, ld, lh, cor)  # noqa: E731
    cil = lambda diam, base, lh, cor, x=cx, y=cy: ("cilindro", x, y, base, diam, diam, lh, cor)  # noqa: E731
    tipo, dentro = m["tipo"], [(x, y) for x, y in m["pinos"] if abs(x - cx) < w / 2 and abs(y - cy) < d / 2]
    if m["forma"] == "cilindro":
        return [cil(w, 0, h, "lente")] if tipo in ("led", "led5") else [cil(w, 0, 0.98 * h, "preto"), cil(0.8 * w, 0.98 * h, 0.02 * h, "metal")]
    if tipo == "modulo":  # a antena fica do lado de cima do footprint
        pcb, blindagem = min(0.8, h / 2), 0.7 * d
        return [caixa(w, d, 0, pcb, "modulo"), caixa(0.95 * w, blindagem, pcb, h - pcb, "metal", y=cy - (d - blindagem) / 2 + 0.02 * d)]
    if tipo == "header" and dentro:
        lado = min(0.64, w / 2, d / 2)
        dentro = [(x, y) for x, y in dentro if abs(x - cx) <= (w - lado) / 2 and abs(y - cy) <= (d - lado) / 2]
        return [caixa(w, d, 0, min(2.5, h / 2), "preto"), *(caixa(lado, lado, 0, h, "ouro", x, y) for x, y in dentro)]
    if tipo == "terminal" and dentro:
        diam = min(2.2, w / 2, d / 2)
        parafusos = [(x, y) for x, y in dentro if abs(x - cx) <= (w - diam) / 2 and abs(y - cy) <= (d - diam) / 2]
        return [caixa(w, d, 0, 0.97 * h if parafusos else h, "verde"), *(cil(diam, 0.97 * h, 0.03 * h, "metal", x, y) for x, y in parafusos)]
    if tipo in ("led", "led5"):
        return [caixa(w, d, 0, 0.45 * h, "branco"), caixa(0.8 * w, 0.8 * d, 0.45 * h, 0.55 * h, "lente")]
    if tipo in ("passivo", "condensador"):
        lw, ld, dx, dy = (0.2 * w, d, 0.4 * w, 0) if w >= d else (w, 0.2 * d, 0, 0.4 * d)
        corpo = (0.6 * w, 0.95 * d) if w >= d else (0.95 * w, 0.6 * d)
        return [caixa(*corpo, 0, 0.98 * h, "ceramica" if tipo == "condensador" else "preto"),
                *(caixa(lw, ld, 0, h, "metal", cx + s * dx, cy + s * dy) for s in (-1, 1))]
    if tipo == "botao":
        return [caixa(w, d, 0, 0.6 * h, "cinzento"), cil(min(w, d) / 2, 0.6 * h, 0.4 * h, "preto")]
    return [caixa(w, d, 0, h, {"rele": "azul", "terminal": "verde", "usb": "metal", "cristal": "metal", "ic": "preto", "smd": "preto",
                               "header": "preto", "jack": "preto", "rj45": "preto"}.get(tipo, "cinzento"))]


def wrl(m: dict) -> str:
    """O modelo em VRML, no referencial do KiCad (X, Y para cima na placa, Z para fora). A segunda linha
    diz com que medidas foi feito (`_feito_com`)."""
    u = lambda v: f"{v / _POLEGADA_WRL + 0.0:.5f}"  # noqa: E731
    out = [f"#VRML V2.0 utf8\n# {ORIGEM}: {m['forma']}, {' x '.join(f'{float(m[k]):g}' for k in MEDIDAS)} mm\n"]
    for solido, x, y, base, w, d, h, cor in _partes(m):
        r, g, b = (int(_CORES[cor][i:i + 2], 16) / 255 for i in (0, 2, 4))
        geometria = f"Box {{ size {u(w)} {u(d)} {u(h)} }}" if solido == "caixa" else f"Cylinder {{ radius {u(w / 2)} height {u(h)} }}"
        roda = "" if solido == "caixa" else " rotation 1 0 0 1.570796"  # o eixo do cilindro do VRML é o Y
        out.append(f"Transform {{ translation {u(x)} {u(y)} {u(base + h / 2)}{roda} children [ Shape {{\n"
                   f"  appearance Appearance {{ material Material {{ diffuseColor {r:.3f} {g:.3f} {b:.3f} specularColor 0.2 0.2 0.2 shininess 0.3 }} }}\n"
                   f"  geometry {geometria} }} ] }}\n")
    return "".join(out)


_FEITO_COM = re.compile(rf"^# {ORIGEM}: (\w+), (\S+) x (\S+) x (\S+) mm$", re.M)


def _feito_com(f: Path) -> tuple[str, ...] | None:
    """A forma e as medidas (em texto) com que o pcbsim fez este ficheiro, ou None se não foi ele que o fez."""
    try:
        with f.open(encoding="utf-8", errors="replace") as g:
            m = _FEITO_COM.search(g.read(300))
    except OSError:
        return None
    return m.groups() if m else None


def atualizado(d: dict, base: Path) -> bool:
    """O ficheiro de uma entrada criada foi feito com as medidas que lá estão agora?"""
    return _feito_com(base / d["ficheiro"]) == (d["forma"], *(f"{float(d[k]):g}" for k in MEDIDAS))


# ---------------------------------------------------------------------------
# Escrever na biblioteca do projeto


def pasta_do_projeto(cfg, sch: Path | None, pcb: Path | None = None) -> Path:
    """A pasta do .pcb_sim, ou ErroModelo se ainda não existe ou está dentro das pastas do KiCad ou do firmware."""
    from .espaco import _dentro

    if not (cfg.caminho and Path(cfg.caminho).exists()):
        raise ErroModelo("os modelos criados ficam ao lado do .pcb_sim, e este projeto ainda não o tem (cria-o com `pcbsim criar` ou guarda-o na janela)")
    fw = cfg.firmware_path
    for o in (sch, pcb, fw):
        if o is None:
            continue
        o = Path(o).parent if Path(o).suffix in (".kicad_sch", ".kicad_pcb", ".net", ".ino") else Path(o)
        if _dentro(modelos3d.dir_projeto(cfg.pasta), o):
            raise ErroModelo(f"o .pcb_sim está dentro de {o}, a pasta do KiCad ou do firmware, onde o pcbsim não escreve: "
                             "cria o projeto no espaço de trabalho com `pcbsim criar`")
    return Path(cfg.pasta)


def _entradas(toml: Path) -> list[dict]:
    if not toml.is_file():
        return []
    try:
        doc = tomllib.loads(toml.read_text(encoding="utf-8")).get("modelo", [])
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ErroModelo(f"não consigo ler {toml} ({e}); corrige-o primeiro") from None
    return [d for d in doc if isinstance(d, dict)] if isinstance(doc, list) else []


def _entrada_de(toml: Path, chave: str, valor: str) -> dict | None:
    """A entrada do modelos3d.toml com esta chave, como está no ficheiro (a última ganha)."""
    norma = modelos3d._mpn if chave == "mpn" else str.strip
    return next((d for d in reversed(_entradas(toml)) if norma(str(d.get(chave) or "")) == valor), None)


def _gravar(pasta: Path, chave: str, valor: str, m: dict) -> bool:
    """Escreve o modelo e a entrada dele. False se já lá estava igual."""
    base = modelos3d.dir_projeto(pasta)
    toml = base / modelos3d.TOML
    velha = _entrada_de(toml, chave, valor)
    texto = wrl(m)
    radical = re.sub(r"[^A-Za-z0-9._-]+", "_", valor.split(":")[-1]).strip("._-")[:60] or "modelo"
    ficheiro = f"{radical}-{hashlib.sha256(texto.encode()).hexdigest()[:8]}.wrl"
    entrada = {chave: valor, "ficheiro": ficheiro, "origem": ORIGEM, "forma": m["forma"], **{k: float(m[k]) for k in MEDIDAS},
               "supostas": [k for k in MEDIDAS if k in m["supostas"]], "do_footprint": [k for k in MEDIDAS if k in m["do_footprint"]]}
    if m.get("fonte_medidas"):
        entrada["fonte_medidas"] = m["fonte_medidas"]
    if velha is not None:  # o que alguém acertou à mão fica
        entrada |= {k: velha[k] for k in ("nome", "offset_mm", "rotacao_graus", "escala") if k in velha}
    modelos3d._medidas(entrada)  # recusa medidas impossíveis antes de escrever
    destino = base / ficheiro
    if velha == entrada and destino.is_file():
        return False
    base.mkdir(parents=True, exist_ok=True)
    novo = not destino.exists()
    if novo:
        tmp = destino.with_name(destino.name + ".parcial")
        tmp.write_text(texto, encoding="utf-8")
        tmp.replace(destino)
    try:
        modelos3d._escrever(toml, entrada, chave, valor, False, manter_comentarios=True)
    except ErroModelo:
        if novo:
            destino.unlink(missing_ok=True)
        raise
    if velha is not None and velha.get("forma"):
        _tirar_sem_uso(base, toml, str(velha.get("ficheiro") or ""))
    return True


def _tirar_sem_uso(base: Path, toml: Path, nome: str) -> None:
    """Apaga o ficheiro de um modelo criado que já nenhuma entrada usa (nunca um importado)."""
    f = base / nome
    if not nome or Path(nome).name != nome or not f.is_file() or any(d.get("ficheiro") == nome for d in _entradas(toml)):
        return
    if _feito_com(f):
        f.unlink()


def _confirmadas(d: dict, base: Path) -> dict[str, float]:
    """As medidas que alguém confirmou numa entrada (nem supostas nem do footprint). Um valor
    mudado à mão no ficheiro conta como confirmado, mesmo que o nome dele tenha ficado nessas listas."""
    medidas = {k: modelos3d.medida(k, d[k]) for k in MEDIDAS if k in d}
    por_confirmar = [*(d.get("supostas") or []), *(d.get("do_footprint") or [])]
    feito = _feito_com(base / str(d.get("ficheiro") or "")) if d.get("forma") else None
    if feito:
        por_confirmar = [k for k, v in zip(MEDIDAS, feito[1:]) if k in por_confirmar and k in medidas and f"{medidas[k]:g}" == v]
    return {k: v for k, v in medidas.items() if k not in por_confirmar}


def _juntar(m: dict, medidas: dict[str, float]) -> None:
    """Põe em `m` medidas confirmadas (num cilindro, a largura e o comprimento são o diâmetro)."""
    lados = [medidas[k] for k in MEDIDAS[:2] if k in medidas]
    if m["forma"] == "cilindro" and lados:
        if len(set(lados)) > 1:
            raise ErroModelo("num cilindro, a largura e o comprimento são o diâmetro: têm de ser iguais")
        medidas = {**medidas, "largura_mm": lados[0], "comprimento_mm": lados[0]}
    m.update(medidas)
    for lista in ("supostas", "do_footprint"):
        m[lista] = [k for k in m[lista] if k not in medidas]


# ---------------------------------------------------------------------------
# Ao gerar o .pcb_sim


@dataclass
class Procura:
    """O que um passo precisa para arranjar modelos: as peças ainda sem modelo e onde os guardar."""

    faltam: list[dict]  # componentes da placa (kicad_pcb), sem modelo ou com um criado
    placa: dict
    pasta: Path  # a do .pcb_sim: a biblioteca é modelos3d.dir_projeto(pasta)
    mpns: dict[str, str]
    notas: list[str] = field(default_factory=list)


def _chave(fp: dict) -> tuple[str, str]:
    return ("footprint", fp["lib"]) if fp["lib"] else ("ref", fp["ref"])


def criar_simples(p: Procura) -> None:
    """O último passo: uma caixa ou um cilindro por footprint, com as medidas confirmadas que já houver."""
    base = modelos3d.dir_projeto(p.pasta)
    feitos = set()
    for fp in p.faltam:
        chave, valor = _chave(fp)
        if not valor or not fp["pads"] or (chave, valor) in feitos:  # sem pads é um logótipo ou um desenho
            continue
        feitos.add((chave, valor))
        try:
            m = medir(fp)
            velha = _entrada_de(base / modelos3d.TOML, chave, valor)
            if velha is not None:
                m["forma"] = velha.get("forma") or m["forma"]
                m["fonte_medidas"] = velha.get("fonte_medidas")
                _juntar(m, _confirmadas(velha, base))
                if m["forma"] == "cilindro":
                    m["largura_mm"] = m["comprimento_mm"] = min(m["largura_mm"], m["comprimento_mm"])
            _gravar(p.pasta, chave, valor, m)
        except ErroModelo as e:
            p.notas.append(f"{fp['ref']}: não criei o modelo 3D ({e})")


# Depois dos modelos do KiCad e dos importados. Um passo novo (ex.: a LCSC) entra antes do criar_simples.
PASSOS: list[Callable[[Procura], None]] = [criar_simples]


@dataclass
class Resumo:
    criados: list[dict] = field(default_factory=list)  # {"refs", "footprint", "altura_mm", "confirmada"}
    notas: list[str] = field(default_factory=list)

    def texto(self) -> str:
        """Para o fim do `criar`: os modelos criados e o que falta confirmar. "" se não houve nada."""
        out = []
        if self.criados:
            n = sum(len(c["refs"]) for c in self.criados)
            out.append(f"Modelos 3D: {n} peça(s) sem modelo no KiCad ficaram com um criado a partir do footprint.")
            for titulo, quais in (("Alturas supostas, por confirmar (na janela, em baixo à direita)", [c for c in self.criados if not c["confirmada"]]),
                                  ("Alturas confirmadas", [c for c in self.criados if c["confirmada"]])):
                if quais:
                    out.append(titulo + ":")
                    out += [f"- {', '.join(c['refs'])}: {_mm(c['altura_mm'])} ({c['footprint'].split(':')[-1] or 'sem footprint'})" for c in quais]
        return "\n".join(out + [f"Modelos 3D: {x}" for x in self.notas])


def completar(placa: dict, pasta: Path, mpns: dict[str, str]) -> Resumo:
    """Arranja um modelo para cada peça da placa que não tem nenhum, pelos PASSOS, e põe-nos na placa."""
    r = Resumo()
    ass = modelos3d.associacoes(pasta)
    _entradas(modelos3d.dir_projeto(pasta) / modelos3d.TOML)  # um modelos3d.toml que não se lê é um erro só, não um por peça
    modelos3d.aplicar(placa, pasta, mpns, ass)
    projeto = Path(placa["fonte"]).resolve().parent
    por_ref = lambda *estados: [i for i in modelos3d.estado(placa, projeto) if i["estado"] in estados]  # noqa: E731
    if por_saber := modelos3d.ver_oficiais(placa, projeto):
        quais = ", ".join(por_saber[:8]) + ("..." if len(por_saber) > 8 else "")
        r.notas.append(f"não consegui perguntar à biblioteca oficial do KiCad se tem os de {len(por_saber)} peça(s) ({quais}). "
                       "Se ficarem sem modelo na janela, corre `pcbsim modelos3d <projeto> --criar` com rede.")
    for passo in PASSOS:
        refs = {(i["ref"], i["footprint"]) for i in por_ref(*FALTAM, "criado")}
        faltam = [c for c in placa["componentes"] if (c["ref"], c["lib"]) in refs and not c.get("dnp")]
        if not faltam:
            break
        passo(Procura(faltam, placa, pasta, mpns, r.notas))
        modelos3d.aplicar(placa, pasta, mpns)
    grupos: dict[tuple, dict] = {}
    for i in por_ref("criado"):
        k = (i["footprint"], i["altura_mm"], i["altura_estado"])
        grupos.setdefault(k, {"refs": [], "footprint": i["footprint"], "altura_mm": i["altura_mm"],
                              "confirmada": i["altura_estado"] == "confirmada"})["refs"].append(i["ref"])
    r.criados = list(grupos.values())
    return r


def ao_gerar(cfg, nl, sch: Path, pcb: Path | None) -> str:
    """Chamado por quem gera o .pcb_sim, depois de o gravar. Devolve o resumo para mostrar.
    Um problema aqui diz-se no resumo; o .pcb_sim já está feito e a simulação não precisa disto."""
    if pcb is None:
        return ""
    try:
        pasta = pasta_do_projeto(cfg, sch, pcb)
        return completar(kicad_pcb.parse_pcb(pcb), pasta, modelos3d.mpns(nl, Path(sch).parent)).texto()
    except Exception as e:  # noqa: BLE001 — só para a vista 3D: nunca estraga a geração
        return f"Modelos 3D: não criei os que faltam ({e})"


# ---------------------------------------------------------------------------
# Confirmar medidas


def preparar(placa: dict, pasta: Path, mpns: dict[str, str], ref: str, medidas: dict[str, float], fonte: str = "", forma: str = "") -> dict:
    """O que se gravaria ao confirmar estas medidas da peça `ref`, sem escrever nada:
    {"chave", "valor", "refs", "modelo" (ou None: só a altura), "altura_mm", "fonte"}."""
    fp = next((c for c in placa["componentes"] if c["ref"] == ref), None)
    if fp is None:
        raise ErroModelo(f"não há {ref} na placa")
    if estranhas := sorted(set(medidas) - set(MEDIDAS)):
        raise ErroModelo(f"não conheço a medida {', '.join(estranhas)} (são {', '.join(MEDIDAS)})")
    if not medidas and not forma:
        raise ErroModelo("falta pelo menos uma medida")
    if forma and forma not in modelos3d.FORMAS:
        raise ErroModelo(f"forma = {forma!r}: só conheço {', '.join(modelos3d.FORMAS)}")
    medidas = {k: modelos3d.medida(k, medidas[k]) for k in MEDIDAS if k in medidas}
    base = modelos3d.dir_projeto(pasta)
    ass = modelos3d.associacoes(pasta)
    modelos3d.aplicar(placa, pasta, mpns, ass)
    estado = next((i["estado"] for i in modelos3d.estado(placa, Path(placa["fonte"]).resolve().parent) if i["ref"] == ref), None)
    if estado is None:
        raise ErroModelo(f"{ref} não é uma peça montada: não tem modelo 3D")
    chave, valor = _chave(fp)
    # A altura fica onde o projeto já a tem confirmada (ex.: só para uma referência), que ganha ao footprint.
    alt = ass.altura(ref, fp["lib"], mpns.get(ref, ""))
    if alt is not None and alt.altura_confirmada and alt.origem == "projeto" and set(medidas) == {"altura_mm"} and not forma:
        chave, valor = alt.chave, alt.valor
    velha = _entrada_de(base / modelos3d.TOML, chave, valor)
    usa = {"footprint": lambda c: _chave(c) == _chave(fp), "mpn": lambda c: modelos3d._mpn(mpns.get(c["ref"], "")) == valor,
           "ref": lambda c: c["ref"] == ref}[chave]
    r = {"chave": chave, "valor": valor, "refs": [c["ref"] for c in placa["componentes"] if usa(c)],
         "modelo": None, "altura_mm": medidas.get("altura_mm"), "fonte": fonte}
    if estado in (*FALTAM, "criado") and (chave, valor) == _chave(fp) and (velha is None or modelos3d._ultimo_recurso(velha)):
        m = medir(fp)
        m["forma"] = forma or (velha or {}).get("forma") or m["forma"]
        if velha is not None:
            _juntar(m, {k: v for k, v in _confirmadas(velha, base).items() if k not in medidas and not (m["forma"] == "cilindro" and k != "altura_mm" and len(medidas.keys() & set(MEDIDAS[:2])))})
        _juntar(m, medidas)
        if m["forma"] == "cilindro":
            m["largura_mm"] = m["comprimento_mm"] = min(m["largura_mm"], m["comprimento_mm"])
        m["fonte_medidas"] = "; ".join(dict.fromkeys(x for x in ((velha or {}).get("fonte_medidas"), fonte) if x)) or None
        r["modelo"] = m
    elif set(medidas) != {"altura_mm"} or forma:
        raise ErroModelo(f"{ref} já tem um modelo 3D ({modelos3d.ESTADOS[estado]}): só se confirma a altura")
    return r


def confirmar(placa: dict, pasta: Path, mpns: dict[str, str], ref: str, medidas: dict[str, float], fonte: str = "", forma: str = "") -> dict:
    """Grava medidas confirmadas por uma pessoa: refaz o modelo criado, ou só guarda a altura de
    uma peça que já tem outro modelo. Devolve o mesmo que `preparar`, com a placa já atualizada."""
    r = preparar(placa, pasta, mpns, ref, medidas, fonte, forma)
    if r["modelo"] is not None:
        _gravar(pasta, r["chave"], r["valor"], r["modelo"])
    else:
        toml = modelos3d.dir_projeto(pasta) / modelos3d.TOML
        entrada = {**(_entrada_de(toml, r["chave"], r["valor"]) or {r["chave"]: r["valor"]}), "altura_mm": r["altura_mm"]}
        entrada.pop("fonte_medidas", None)
        if fonte:
            entrada["fonte_medidas"] = fonte
        if "supostas" in entrada:
            entrada["supostas"] = [k for k in entrada["supostas"] if k != "altura_mm"]
        modelos3d._escrever(toml, entrada, r["chave"], r["valor"], True, manter_comentarios=True)
    modelos3d.aplicar(placa, pasta, mpns)
    return r


def descrever(r: dict) -> str:
    """As medidas de um `preparar`, uma por linha, com o que é suposto."""
    m = r["modelo"]
    if m is None:
        return f"- altura: {_mm(r['altura_mm'])}"
    return "\n".join([f"- forma: {m['forma']}"] + [f"- {NOMES[k]}: {_mm(m[k])}" + (" (suposta)" if k in m["supostas"] else "") for k in MEDIDAS])


def codigo(r: dict) -> str:
    """Identifica uma proposta: só se grava com o código das medidas que a pessoa viu."""
    return hashlib.sha256(json.dumps(r, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:8]
