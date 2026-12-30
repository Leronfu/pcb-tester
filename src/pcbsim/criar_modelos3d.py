"""Modelos 3D criados pelo pcbsim para as peças que não têm nenhum, ao gerar o .pcb_sim.

Um modelo criado é uma caixa ou um cilindro em pé com o tamanho e a posição do corpo no
footprint (camada Fab). O que o footprint não diz, a começar pela altura, fica em
`supostas` no modelos3d.toml até alguém o confirmar: no ficheiro, com `pcbsim modelos3d
--altura`, na janela, ou com as medidas que a IA leu na datasheet e a pessoa aceitou.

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
_CILINDRO = re.compile(r"_Radial|C(?:P)?_Elec|LED_D\d|Buzzer", re.I)
NOMES = {"largura_mm": "largura", "comprimento_mm": "comprimento", "altura_mm": "altura"}


# ---------------------------------------------------------------------------
# Do footprint às medidas, e das medidas ao ficheiro


def medir(fp: dict) -> dict:
    """O que o footprint diz do corpo da peça: forma, medidas, centro (no referencial do modelo,
    Y para cima), que medidas são supostas e quais são do footprint (seguem-no quando ele muda)."""
    x1, y1, x2, y2 = fp["caixa"]
    supostas = ["altura_mm"]
    if fp.get("caixa_de", "fab") != "fab":
        supostas = list(MEDIDAS)
    if fp.get("caixa_de") == "pads" and fp["pads"]:  # os centros dos pads não chegam ao fim deles
        folga = max(min(p["w"], p["h"]) for p in fp["pads"]) / 2
        x1, y1, x2, y2 = x1 - folga, y1 - folga, x2 + folga, y2 + folga
    w, d = max(x2 - x1, 0.4), max(y2 - y1, 0.4)
    forma = "cilindro" if _CILINDRO.search(fp["lib"].split(":")[-1]) and "Horizontal" not in fp["lib"] else "caixa"
    if forma == "cilindro":
        w = d = min(w, d)
    # Um footprint no lado de baixo está no ficheiro com o Y espelhado; o modelo é o mesmo dos dois lados.
    cy = (y1 + y2) / 2 * (1 if fp.get("lado") == "B" else -1)
    altura = kicad_pcb.classify(fp["lib"], fp["ref"])[0]
    return {"forma": forma, "largura_mm": round(w, 3), "comprimento_mm": round(d, 3), "altura_mm": round(altura, 3),
            "centro_mm": [round((x1 + x2) / 2, 3) + 0.0, round(cy, 3) + 0.0], "supostas": supostas,
            "do_footprint": [k for k in MEDIDAS if k not in supostas]}


def wrl(m: dict) -> str:
    """O modelo em VRML, no referencial do KiCad (X, Y para cima na placa, Z para fora)."""
    u = lambda v: f"{v / _POLEGADA_WRL:.5f}"  # noqa: E731
    w, d, h = (float(m[k]) for k in MEDIDAS)
    cx, cy = m.get("centro_mm") or (0.0, 0.0)
    if m["forma"] == "cilindro":
        roda, solido, cor = "rotation 1 0 0 1.570796", f"Cylinder {{ radius {u(w / 2)} height {u(h)} }}", "0.13 0.16 0.24"
    else:
        roda, solido, cor = "", f"Box {{ size {u(w)} {u(d)} {u(h)} }}", "0.16 0.16 0.17"
    return (f"#VRML V2.0 utf8\n# {ORIGEM}: {m['forma']}, {w:g} x {d:g} x {h:g} mm\n"
            f"Transform {{ translation {u(cx)} {u(cy)} {u(h / 2)} {roda} children [\n"
            f"  Shape {{ appearance Appearance {{ material Material {{ diffuseColor {cor} specularColor 0.2 0.2 0.2 shininess 0.3 }} }}\n"
            f"    geometry {solido} }}\n] }}\n")


def _nome(m: dict, chave: str) -> str:
    radical = re.sub(r"[^A-Za-z0-9._-]+", "_", chave.split(":")[-1]).strip("._-")[:60] or "modelo"
    return f"{radical}-{hashlib.sha256(wrl(m).encode()).hexdigest()[:8]}.wrl"


def atualizado(d: dict) -> bool:
    """O ficheiro de uma entrada criada corresponde às medidas que lá estão? (o nome traz o SHA-256)"""
    return str(d.get("ficheiro") or "") == _nome(d, str(d.get("footprint") or d.get("ref") or d.get("mpn") or ""))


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
    entrada = {chave: valor, "ficheiro": _nome(m, valor), "origem": ORIGEM, "forma": m["forma"], **{k: float(m[k]) for k in MEDIDAS},
               "centro_mm": [float(x) for x in m["centro_mm"]], "supostas": [k for k in MEDIDAS if k in m["supostas"]],
               "do_footprint": [k for k in MEDIDAS if k in m["do_footprint"]]}
    if m.get("fonte_medidas"):
        entrada["fonte_medidas"] = m["fonte_medidas"]
    if velha is not None:  # o que alguém acertou à mão fica
        entrada |= {k: velha[k] for k in ("nome", "offset_mm", "rotacao_graus", "escala") if k in velha}
    modelos3d._medidas(entrada)  # recusa medidas impossíveis antes de escrever
    destino = base / entrada["ficheiro"]
    if velha == entrada and destino.is_file():
        return False
    base.mkdir(parents=True, exist_ok=True)
    novo = not destino.exists()
    if novo:
        tmp = destino.with_name(destino.name + ".parcial")
        tmp.write_text(wrl(m), encoding="utf-8")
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
    if f"# {ORIGEM}: " in f.read_text(encoding="utf-8", errors="replace")[:200]:
        f.unlink()


def _confirmadas(d: dict, base: Path) -> dict[str, float]:
    """As medidas que alguém confirmou numa entrada (nem supostas nem do footprint). Um valor
    mudado à mão no ficheiro conta como confirmado, mesmo que o nome dele tenha ficado nessas listas."""
    supostas = [*(d.get("supostas") or []), *(d.get("do_footprint") or [])]
    f = base / str(d.get("ficheiro") or "")
    if supostas and d.get("forma") and f.is_file():
        num = r"([\d.e+-]+)"
        m = re.search(rf"# {ORIGEM}: \w+, {num} x {num} x {num} mm", f.read_text(encoding="utf-8", errors="replace")[:300])
        if m:
            supostas = [k for k, v in zip(MEDIDAS, m.groups()) if k in supostas and f"{float(d.get(k) or 0):g}" == v]
    return {k: modelos3d.medida(k, d[k]) for k in MEDIDAS if k in d and k not in supostas}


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
            for titulo, quais in (("Alturas supostas, por confirmar", [c for c in self.criados if not c["confirmada"]]),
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
    comp = {id(c): c for c in placa["componentes"]}
    for passo in PASSOS:
        refs = {(i["ref"], i["footprint"]) for i in por_ref(*FALTAM, "criado")}
        faltam = [c for c in comp.values() if (c["ref"], c["lib"]) in refs and not c.get("dnp")]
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
