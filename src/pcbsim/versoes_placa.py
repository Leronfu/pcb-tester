"""As versões da placa testadas na janela: o último resultado de cada uma, para as comparar (`comparar_placa.py`).

Uma versão é o que está gravado no esquemático (com as folhas) e na .kicad_pcb: gravar no KiCad faz outra, e voltar
atrás volta à que era. O esquemático também conta porque os valores das peças vêm dele.

Fica um JSON por versão, como o do `testar-placa --json`, em `.pcbsim/testes/<nome>/` ao lado do .pcb_sim. Se o
.pcb_sim está na pasta do KiCad ou na do firmware, que só se leem, vão para `~/.pcbsim/testes/`.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from . import comparar_placa, espaco, kicad, testar, testar_placa

VERSOES_MAX = 20  # por projeto (`Versoes._a_tirar` diz quais saem)


def da_placa(sch: Path, pcb: Path | None) -> dict:
    """`id` (o conteúdo dos ficheiros do KiCad) e `gravada` (quando se gravou o último). Pede-se ao ler a placa: com a
    simulação a correr, os ficheiros no disco já podem ser outros."""
    h, gravada = hashlib.sha1(), 0.0
    for f in [*kicad.folhas(sch), *([Path(pcb)] if pcb else [])]:
        try:
            dados, quando = f.read_bytes(), f.stat().st_mtime
        except OSError:  # uma folha que falta: quem lê o esquemático já o diz
            continue
        h.update(len(dados).to_bytes(8, "big") + dados)
        gravada = max(gravada, quando)
    return {"id": h.hexdigest()[:12], "gravada": time.strftime("%Y-%m-%d %H:%M", time.localtime(gravada))}


def pasta(cfg, sch: Path, pcb: Path | None) -> Path:
    """Onde ficam as versões deste projeto: nunca dentro da pasta do KiCad nem da do firmware."""
    f = Path(cfg.caminho or sch).resolve()
    origens = [Path(sch).parent, Path(pcb).parent if pcb else None, cfg.firmware_path]
    if cfg.caminho and not any(o is not None and espaco._dentro(f.parent, o) for o in origens):
        return testar.pasta_de_trabalho(f) / "testes" / f.stem
    return espaco.casa() / "testes" / f"{espaco.slug(f.stem)}-{hashlib.sha1(str(f).encode()).hexdigest()[:8]}"


def _cenarios_ficam(antigo: dict, novo: dict) -> bool:
    """O mesmo resultado, só com os cenários por correr outra vez: abriu-se o projeto de novo. Fica o que já correu."""
    correu = lambda d: any(p["titulo"].startswith("Cenário «") for p in d["provas"])  # noqa: E731
    outras = lambda d: [p for p in d["provas"] if not p["titulo"].startswith(("Cenário", "Funcionamento", testar_placa.LEDS_DO_CIRCUITO))]  # noqa: E731
    return correu(antigo) and not correu(novo) and outras(antigo) == outras(novo) and all(antigo.get(k) == novo.get(k) for k in ("codigo", "config", "cenarios"))


class Versoes:
    """As de um projeto, desde que se abriu na janela. Compara-se com a que havia ao abrir (`base`), para as
    correções de uma sessão se irem juntando, e não com a da última vez que se gravou no KiCad."""

    def __init__(self, onde: Path):
        self.pasta = onde
        self.erros: list[str] = []
        self.base = ""
        self.novas: set[str] = set()  # testadas pela primeira vez desde que se abriu o projeto
        self._gravadas: set[str] = set()
        lidas = []
        for f in sorted(onde.glob("*.json")):
            try:
                d = comparar_placa.ler(f)
                d["placa"] = {"gravada": str(d["placa"]["gravada"]), "testada": float(d["placa"]["testada"])}
                lidas.append((d["placa"]["testada"], f.stem, d))
            except (comparar_placa.ErroComparar, KeyError, TypeError, ValueError):
                self.erros.append(f"O resultado de uma versão anterior da placa não se consegue ler, e não se compara com ela. Podes apagar o ficheiro {f}.")
        self.todas = {i: d for _, i, d in sorted(lidas, key=lambda x: x[:2])}  # id -> resultado; a última testada no fim

    def comparar(self, placa: dict, d: dict, com: str = "", guardar: bool = True) -> dict | None:
        """Guarda o resultado `d` da versão `placa` e compara-o com o da versão `com`; sem ela, com a `base` ou, se é
        essa que se está a ver, com a que se testou antes. None se ainda não há outra."""
        i = placa["id"]
        d = json.loads(json.dumps(d))  # como os que se leem do disco
        self.base = self.base or (i if i in self.todas else next(reversed(self.todas), i))
        if i not in self.todas:
            self.novas.add(i)
        if guardar:
            self._guardar(placa, d, {i, com, self.base})
        outras = [x for x in reversed(self.todas) if x != i]
        if not outras:
            return None
        com = next((x for x in (com, self.base) if x in outras), outras[0])
        return {"versao": i, "nova": i in self.novas, "com": com, "versoes": [self._resumo(x) for x in outras],
                **comparar_placa.comparar(self.todas[com], d).para_dict()}

    def _resumo(self, i: str) -> dict:
        d = self.todas[i]
        return {"id": i, "gravada": d["placa"]["gravada"], **{e: sum(p["estado"] == e for p in d["provas"]) for e in ("falhou", "ver")}}

    def _guardar(self, placa: dict, d: dict, ficam: set[str]) -> None:
        i = placa["id"]
        ultima, antiga = next(reversed(self.todas), None), self.todas.pop(i, None)
        if antiga is not None and _cenarios_ficam(antiga, d):
            d = antiga
        self.todas[i] = nova = {**d, "placa": {"gravada": placa["gravada"], "testada": time.time()}}
        while len(self.todas) > VERSOES_MAX and (velha := self._a_tirar(ficam)):
            del self.todas[velha]
            self._no_disco(velha, None)
        sem_hora = lambda x: {**x, "placa": x["placa"]["gravada"]}  # noqa: E731
        if i not in self._gravadas or i != ultima or sem_hora(antiga) != sem_hora(nova):
            self._gravadas.add(i)
            self._no_disco(i, nova)

    def _a_tirar(self, ficam: set[str]) -> str | None:
        """A mais antiga que não seja a última testada no dia dela, para o princípio de umas correções que levam dias
        não se perder ao fim de uma tarde a gravar no KiCad. Se são todas, a mais antiga."""
        do_dia = {time.strftime("%Y%m%d", time.localtime(d["placa"]["testada"])): i for i, d in self.todas.items()}.values()
        podem = [i for i in self.todas if i not in ficam]
        return next((i for i in podem if i not in do_dia), podem[0] if podem else None)

    def _no_disco(self, i: str, d: dict | None) -> None:
        f = self.pasta / f"{i}.json"
        try:
            if d is None:
                f.unlink(missing_ok=True)
                return
            self.pasta.mkdir(parents=True, exist_ok=True)
            tmp = f.with_name(f.name + ".tmp")
            tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
            tmp.replace(f)
        except OSError as e:
            erro = f"Este resultado não ficou guardado para comparar mais tarde: {e.strerror or e}."
            if erro not in self.erros:
                self.erros.append(erro)
