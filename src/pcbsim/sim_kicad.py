"""Campos Sim.* do KiCad que a solução DC e a netlist do ngspice leem da mesma maneira."""
from __future__ import annotations

import math
import re

from .biblioteca import valor_si
from .netlist import Component, Pin


def desativado(comp: Component) -> bool:
    return (comp.fields.get("Sim.Enable") or "").strip().lower() in ("0", "false", "no")


def parametros(comp: Component) -> str:
    # M é mega no KiCad e mili no SPICE.
    return re.sub(r"=(\d+(?:\.\d+)?)M(?=\s|$)", r"=\1Meg", (comp.fields.get("Sim.Params") or "").strip())


def ordem(comp: Component, nomes: list[str]) -> list[Pin | None]:
    """Pinos do símbolo pela ordem dos terminais do modelo (por número se não há Sim.Pins)."""
    pinos = dict(re.findall(r"(\S+?)=(\S+)", comp.fields.get("Sim.Pins") or ""))
    if pinos:
        por_modelo = {m.lower(): comp.pins.get(num) for num, m in pinos.items()}
        return [por_modelo.get(n.lower()) for n in nomes]
    nums = sorted(comp.pins, key=lambda x: (len(x), x))
    return [comp.pins[nums[i]] if i < len(nums) else None for i in range(len(nomes))]


def tipo_fonte_dc(comp: Component) -> str:
    dev = (comp.fields.get("Sim.Device") or "").strip().upper()
    tipo = (comp.fields.get("Sim.Type") or "").strip().upper()
    return dev if dev in ("V", "I") and tipo in ("", "DC") else ""


def fonte_dc_desativada(comp: Component) -> bool:
    # Na placa real, Sim.Enable não tira as peças montadas, como uma resistência.
    return desativado(comp) and bool(tipo_fonte_dc(comp))


# O ngspice lê ainda valores como 2e-3 e 2mil. Depois do sufixo ignora as letras da unidade.
_ESCALAS = {"meg": 1e6, "mil": 25.4e-6, "t": 1e12, "g": 1e9, "k": 1e3, "m": 1e-3,
            "u": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}


def valor_dc(comp: Component, dev: str) -> tuple[str, float | None]:
    """Texto para o SPICE e valor em V ou A. Um dc= explícito prevalece mesmo se for inválido."""
    dc = re.search(r"(?i)(?:^|\s)dc=(\S+)", parametros(comp))
    texto = (dc.group(1) if dc else comp.value).strip()
    si = valor_si(texto.lstrip("+-"), "A" if dev == "I" else "V")
    if si is not None and math.isfinite(si):
        if texto.startswith("-"):
            si = -si
        return f"{si:.6g}", si
    m = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)([A-Za-z]*)", texto)
    if not m:
        return texto, None
    sufixo = m[2].lower()
    escala = _ESCALAS.get(sufixo[:3], _ESCALAS.get(sufixo[:1], 1.0))
    valor = float(m[1]) * escala
    return texto, valor if math.isfinite(valor) else None
