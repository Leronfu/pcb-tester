"""Caminho de retorno das pistas rápidas: o plano por baixo delas tem um corte?

Num sinal com flancos rápidos a corrente volta pelo plano mesmo por baixo da pista. Se o plano tem lá um corte, dá a
volta: o laço cresce, e com ele o que a placa irradia e o ruído que apanha. Aqui segue-se cada pista rápida de
`PASSO_MM` em `PASSO_MM` e vê-se se há cobre de um plano (massa ou alimentação) na camada de cobre ao lado. Onde falta,
procura-se o caminho mais curto pelo plano entre os dois lados da falha: conta a volta que ele dá, não a largura do corte.

Sabe-se que uma net é rápida pelo nome (`nomes.e_rapida`), pelos pinos dos CIs e por estar num cristal. Não se
calcula quanto a placa irradia. Não conta: o cobre à volta da pista na camada dela, os saltos de camada nas vias
e o retorno por outra camada (condensadores e vias de costura).
"""

from __future__ import annotations

import heapq
import math
from collections import defaultdict
from dataclasses import dataclass, field

from .cobre import Cap, Cobre
from .nomes import e_alimentacao, e_massa, e_rapida

PASSO_MM = 0.25
SEM_PLANO_MM = 2.0  # troço sem plano por baixo que já se assinala (suposto)
VOLTA_MM = 5.0  # volta a mais que a corrente de retorno dá para se assinalar (suposto)
PROCURA_MM = 15.0  # até onde se procura o caminho pelo plano


@dataclass
class Falha:
    net: str
    camada: str
    plano: str  # a net do plano ("" se não há nenhum dos dois lados)
    linha: list[float]  # [x1, y1, x2, y2]
    mm: float  # comprimento de pista sem plano por baixo
    volta: float | None  # quanto o retorno anda a mais (mm); inf: mais de `PROCURA_MM`; None: o plano não continua do outro lado
    troca: str = ""  # o plano do outro lado, se é outro


@dataclass
class Retorno:
    nets: dict[str, tuple[float, float]] = field(default_factory=dict)  # net rápida -> (mm de pista, mm com plano)
    sem_pistas: list[str] = field(default_factory=list)
    falhas: list[Falha] = field(default_factory=list)
    planos: bool = True  # há planos na placa


def nets_rapidas(nl, bib) -> list[str]:
    out = {n for n in nl.nets if e_rapida(n)}
    for c in nl.components.values():
        tipo = bib.tipo(c)
        for p in c.pins.values() if tipo in ("ci", "cristal") else ():
            if p.net and not p.net.startswith("unconnected-") and (tipo == "cristal" or e_rapida(p.name)):
                out.add(p.net)
    return sorted(n for n in out if not e_massa(n) and not e_alimentacao(n))


def _vizinhas(z: dict[str, float]) -> dict[str, list[str]]:
    """As camadas de cobre logo acima e logo abaixo de cada uma."""
    ordem = sorted(z, key=z.get)
    return {c: [ordem[k] for k in (i - 1, i + 1) if 0 <= k < len(ordem)] for i, c in enumerate(ordem)}


def analisar(nl, bib, cb: Cobre, z: dict[str, float], rails=()) -> Retorno:
    """`z`: a profundidade de cada camada de cobre (`pistas.empilhamento`)."""
    planos: dict[str, list] = defaultdict(list)
    for it in cb.itens:
        if it.tipo == "zona" and (e_massa(it.net_ficheiro) or it.net_ficheiro in rails or e_alimentacao(it.net_ficheiro)):
            for c in it.camadas:
                planos[c] += [(f, it.net_ficheiro) for f in it.formas]
    r = Retorno(planos=any(planos.values()))
    pads = cb.pads()
    vizinhas = _vizinhas(z)
    rapidas = nets_rapidas(nl, bib)
    por_ilha: dict[int, list] = defaultdict(list)
    for i, it in enumerate(cb.itens):
        if it.tipo == "pista":
            por_ilha[cb.ilha[i]].append(it)
    for net in rapidas:
        ilhas = {cb.ilha[i] for ref, pino in nl.nets[net] for i in pads.get((ref, pino), ())}
        pistas = [it for k in ilhas for it in por_ilha[k]]
        if not pistas:
            r.sem_pistas.append(net)
            continue
        total = coberto = 0.0
        for camada in sorted({c for it in pistas for c in it.camadas if c in vizinhas}):
            t, c = _ver_camada(r, net, camada, [it for it in pistas if camada in it.camadas], [(v, planos[v]) for v in vizinhas[camada] if planos[v]])
            total, coberto = total + t, coberto + c
        r.nets[net] = (total, coberto)
    return r


def _plano_em(planos: list, x: float, y: float) -> tuple[str, str] | None:
    """(camada, net) do plano que passa neste ponto."""
    return next(((cam, net) for cam, zonas in planos for f, net in zonas if f.contains(x, y)), None)


def _ver_camada(r: Retorno, net: str, camada: str, pistas: list, planos: list) -> tuple[float, float]:
    amostras: list[tuple[float, float, float, tuple | None]] = []  # x, y, mm que representa, plano
    for it in pistas:
        for f in it.formas:
            if not isinstance(f, Cap):
                continue
            x1, y1, x2, y2 = f.seg
            compr = math.hypot(x2 - x1, y2 - y1)
            n = max(1, math.ceil(compr / PASSO_MM))
            for k in range(n + 1):
                x, y = x1 + (x2 - x1) * k / n, y1 + (y2 - y1) * k / n
                amostras.append((x, y, compr / n * (0.5 if k in (0, n) else 1), _plano_em(planos, x, y)))
    total, coberto = sum(a[2] for a in amostras), sum(a[2] for a in amostras if a[3])
    if not planos:  # sem planos ao lado, não há corte nenhum: di-lo quem chama, uma vez
        return total, coberto
    celulas: dict[tuple[int, int], list[int]] = defaultdict(list)
    raio = 1.2 * PASSO_MM
    for i, a in enumerate(amostras):
        celulas[int(a[0] // raio), int(a[1] // raio)].append(i)

    def perto(i: int):
        x, y = amostras[i][:2]
        for cx in range(int(x // raio) - 1, int(x // raio) + 2):
            for cy in range(int(y // raio) - 1, int(y // raio) + 2):
                yield from (j for j in celulas.get((cx, cy), ()) if math.dist(amostras[j][:2], (x, y)) <= raio)

    vistos: set[int] = set()
    for i, a in enumerate(amostras):
        if a[3] or i in vistos:
            continue
        grupo, fila, margens = [], [i], {}
        vistos.add(i)
        while fila:  # o troço todo sem plano, e os pontos com plano de cada lado
            k = fila.pop()
            grupo.append(k)
            for j in perto(k):
                if amostras[j][3]:
                    margens[j] = amostras[j]
                elif j not in vistos:
                    vistos.add(j)
                    fila.append(j)
        _ver_troco(r, net, camada, [amostras[k] for k in grupo], list(margens.values()), planos)
    return total, coberto


def _ver_troco(r: Retorno, net: str, camada: str, troco: list, margens: list, planos: list) -> None:
    mm = sum(a[2] for a in troco)
    longe = lambda ps: max(((p, q) for p in ps for q in ps), key=lambda x: math.dist(x[0][:2], x[1][:2]))  # noqa: E731
    a, b = longe(margens) if margens else (None, None)
    if a is None or math.dist(a[:2], b[:2]) <= 1.2 * PASSO_MM:  # sai do plano e não volta a entrar
        if mm >= SEM_PLANO_MM:
            p, q = longe(troco[:: max(1, len(troco) // 60)])
            r.falhas.append(Falha(net, camada, a[3][1] if a else "", [p[0], p[1], q[0], q[1]], mm, None))
        return
    linha = [a[0], a[1], b[0], b[1]]
    if a[3][1] != b[3][1]:
        r.falhas.append(Falha(net, camada, a[3][1], linha, mm, None, b[3][1]))
        return
    direto = math.dist(a[:2], b[:2])
    formas = [f for cam, zonas in planos if cam in (a[3][0], b[3][0]) for f, n in zonas if n == a[3][1]]
    caminho = _caminho(formas, a[:2], b[:2], direto + PROCURA_MM)
    volta = math.inf if caminho is None else max(0.0, caminho - direto)
    if volta >= VOLTA_MM:
        r.falhas.append(Falha(net, camada, a[3][1], linha, mm, volta))


def _caminho(formas: list, a, b, maximo: float) -> float | None:
    """O caminho mais curto por dentro das formas (A* numa grelha de `PASSO_MM`); None se passa de `maximo`."""
    alvo = (round((b[0] - a[0]) / PASSO_MM), round((b[1] - a[1]) / PASSO_MM))
    dentro: dict[tuple[int, int], bool] = {(0, 0): True, alvo: True}

    def livre(c) -> bool:
        if c not in dentro:
            x, y = a[0] + c[0] * PASSO_MM, a[1] + c[1] * PASSO_MM
            dentro[c] = any(f.contains(x, y) for f in formas)
        return dentro[c]

    falta = lambda c: PASSO_MM * math.dist(c, alvo)  # noqa: E731
    fila, custo = [(falta((0, 0)), (0, 0))], {(0, 0): 0.0}
    fechados = set()
    while fila:
        f, c = heapq.heappop(fila)
        if c == alvo:
            return custo[c]
        if f > maximo:
            return None
        if c in fechados:
            continue
        fechados.add(c)
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                v = (c[0] + dx, c[1] + dy)
                g = custo[c] + PASSO_MM * math.hypot(dx, dy)
                if (dx or dy) and v not in fechados and g < custo.get(v, math.inf) and livre(v):
                    custo[v] = g
                    heapq.heappush(fila, (g + falta(v), v))
    return None
