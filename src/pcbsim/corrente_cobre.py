"""A corrente em cada pista e via da placa numa solução DC, para a aba Cobre da janela.

As contas são as de `quedas.py` (a corrente que cada peça tira por cada pad, na rede de resistências do
cobre de `pistas.py`), mas do estado que se quer ver, e não só o pior caso. De cada pedaço de pista ou via:
a corrente, a densidade (A/mm²), a tensão perdida desde o pino por onde a net é alimentada e o aquecimento
da IPC-2221. Por dentro de um plano não há uma largura definida: conta para a queda, mas não se desenha.
"""

from __future__ import annotations

import numpy as np

from . import quedas
from .nomes import e_massa

I_DESENHA_A = 1e-5  # abaixo disto uma pista conta como parada


def _ilhas(rede) -> np.ndarray:
    """O número da ilha de cobre de cada pino: entre ilhas não há corrente nem queda que se compare."""
    n = len(rede.pinos)
    ilha = np.full(n, -1)
    for k in range(n):
        fila = [k] if ilha[k] < 0 else []
        while fila:
            a = fila.pop()
            if ilha[a] < 0:
                ilha[a] = k
                fila += [int(b) for b in np.flatnonzero(rede.g[a]) if ilha[b] < 0]
    return ilha


def _nome(net: str, rede, i: np.ndarray) -> str:
    """Como se diz a net: o nome dela ou, numa sem nome, as peças entre as quais passa a corrente."""
    if not net.startswith(("Net-(", "unconnected-(")):
        return net.lstrip("/")
    refs = list(dict.fromkeys(rede.pinos[k][0] for k in np.argsort(-np.abs(i), kind="stable") if abs(i[k]) >= I_DESENHA_A))
    return " – ".join(refs[:2]) if len(refs) > 1 else net


def _g(x: float) -> float:
    """3 algarismos: o mesmo estado dá o mesmo texto, e a janela só desenha quando muda alguma coisa."""
    return float(f"{x:.3g}")


def calcular(placa: quedas._Placa, est, sol, fechados: dict[str, bool] | None = None,
             externas: dict[str, tuple[float, float, str]] | None = None) -> dict:
    """{"nets": [...], "trocos": [...], "convergiu"}: as nets da maior corrente para a menor. Cada troço:
    [índice da net, "pista" ou "via", camada, largura (mm), [x1, y1, x2, y2], A, A/mm², V, °C]."""
    nets, trocos = [], []
    for net, i in placa.correntes(sol, est, fechados or {}, externas or {}).items():
        total = float(np.maximum(i, 0.0).sum())
        if total < I_DESENHA_A:
            continue
        rede = placa.redes[net]
        v = rede.potenciais(i)
        ilha = _ilhas(rede)
        ref_v = {}  # ilha -> a tensão no pino por onde passa mais corrente (a fonte ou, na massa, o retorno dela)
        for k in np.argsort(np.abs(i), kind="stable"):
            ref_v[ilha[k]] = v[k]
        queda = max((abs(v[k] - ref_v[ilha[k]]) for k in range(len(i)) if abs(i[k]) >= I_DESENHA_A), default=0.0)
        nos = rede.nos(v)
        n = {"net": net, "nome": _nome(net, rede, i), "massa": e_massa(net), "i_a": _g(total), "j_a_mm2": None, "queda_v": _g(queda), "dt_c": None, "ponto": None}
        pior = 0.0
        for a, b, r, ts in rede.arestas:
            amp = abs(nos[a] - nos[b]) / r if r > 0 else 0.0
            if amp < I_DESENHA_A:
                continue
            meio = (nos[a] + nos[b]) / 2
            perto = min(ref_v.values(), key=lambda x, m=meio: abs(x - m)) if len(ref_v) > 1 else next(iter(ref_v.values()))
            for t in ts:
                j = amp / t.seccao if t.seccao > 0 else 0.0
                dt = quedas.aquecimento(amp, t.seccao, t.tipo == "pista" and t.camada in ("F.Cu", "B.Cu"))
                trocos.append([len(nets), t.tipo, t.camada, round(t.largura, 3), [round(float(x), 3) for x in t.p], _g(amp), _g(j), _g(abs(meio - perto)), _g(dt)])
                n["dt_c"] = max(n["dt_c"] or 0.0, _g(dt))
                if j > pior:
                    pior, n["j_a_mm2"] = j, _g(j)
                    n["ponto"] = [round((t.p[0] + t.p[2]) / 2, 3), round((t.p[1] + t.p[3]) / 2, 3)]
        nets.append(n)
    ordem = sorted(range(len(nets)), key=lambda k: (-nets[k]["i_a"], nets[k]["nome"]))
    novo = {k: x for x, k in enumerate(ordem)}
    return {"nets": [nets[k] for k in ordem], "trocos": [[novo[t[0]], *t[1:]] for t in trocos], "convergiu": bool(sol.convergiu)}
