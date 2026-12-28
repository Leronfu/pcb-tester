"""Fluxo de potência da placa, das fontes até às peças (aba Energia da janela).

Junta a árvore da alimentação (`energia.Estado`: o que passa por cada regulador e por cada peça em
série) com a potência de cada peça (`dc.Solucao`). Cada peça conta no rail de onde a corrente lhe
chega: parte-se dos rails e anda-se pelas nets do circuito, de peça em peça. As peças em série com
a que toca no rail (o transístor da bobina, a resistência do LED) ficam no mesmo grupo.

O que a árvore diz que sai de um rail e nenhuma peça explica (módulos ligados aos conectores, tabelas
de consumo) fica num nó à parte, para o balanço fechar à vista.
"""

from __future__ import annotations

from copy import deepcopy

from .nomes import e_massa

P_VISIVEL_W = 0.0005  # abaixo disto uma peça não conta para o diagrama
FRACAO_PEQUENA = 0.02  # grupos abaixo desta fração do que entra juntam-se num só
P_DESLIGADA_W = 0.02  # uma peça desligada só aparece se, ligada, gastar pelo menos isto
GRUPOS_MAX = 6  # grupos com nome por rail; os outros juntam-se


def tudo_ligado(amb) -> tuple:
    """(Estado, dc.Solucao) com cada saída do MCU no nível que mais gasta e ligado tudo o que se pode ligar
    na alimentação. Trabalha em cópias: a placa a simular não muda."""
    from .quedas import nivel_que_mais_gasta

    en, placa = deepcopy(amb.energia), deepcopy(amb.dc)
    niveis = nivel_que_mais_gasta(amb, placa)
    with en.tudo_ligado():
        est = en.passo(niveis)
        sol = placa.resolver(niveis, est.tensoes, est)
        est = en.passo(niveis, circuito=placa.consumo(sol))
        return est, placa.resolver(niveis, est.tensoes, est)


def _potencias(sol, est) -> dict[str, float]:
    """Potência de cada peça como carga: sem o que dissipa por estar em série na alimentação (é das passagens)."""
    p = {ref: float(c.get("p_w") or 0.0) for ref, c in sol.componentes.items()}
    for ref in est.reguladores:
        if ref in p and "gpios" not in sol.componentes[ref]:  # num módulo com regulador, o p_w é o do MCU
            p[ref] = 0.0
    for lig in est.ligacoes:
        if lig.tipo != "regulador" and lig.ref in p:
            p[lig.ref] = max(p[lig.ref] - _perda(sol, est, lig), 0.0)
    return p


def _perda(sol, est, lig) -> float:
    """O que uma peça em série na alimentação dissipa por a corrente passar por ela."""
    c = sol.componentes.get(lig.ref, {})
    if "i_contacto_a" not in c and c.get("p_w") is not None:
        return float(c["p_w"])  # com a resistência da ficha, que a árvore pode não contar na tensão
    # Um relé também tem a potência da bobina: aqui só conta o contacto.
    return max(est.tensoes.get(lig.entrada, 0.0) - est.tensoes.get(lig.saida, 0.0), 0.0) * est.passagens.get(lig.chave, 0.0)


def _dao_corrente(placa, sol) -> set[str]:
    """As nets dos pinos do MCU que dão corrente ao que lá está ligado."""
    gpios = sol.componentes.get(placa.mcu_ref, {}).get("gpios") or {}
    return {placa.gpio_net[g] for g in placa.gpio_net if (gpios.get(f"GPIO{g}") or {}).get("i_a", 0.0) > 1e-6}


def _cabecas(placa, rails: set[str], peso: dict[str, float], da_corrente: set[str]) -> dict[str, tuple[str, str]]:
    """ref -> (rail, cabeça do grupo): por onde a corrente lhe chega, em largura a partir dos rails. O MCU só
    alimenta o que está nos pinos que dão corrente (`da_corrente`); um pino a 0 é por onde ela sai."""
    nets_de = {ref: {p.net for p in c.pins.values() if p.net and not e_massa(p.net)} for ref, c in placa.nl.components.items()}
    na_net: dict[str, list[str]] = {}
    for ref, nets in nets_de.items():
        for n in nets:
            na_net.setdefault(n, []).append(ref)
    out: dict[str, tuple[str, str]] = {}
    ordem = lambda refs: sorted(set(refs), key=lambda r: (-peso.get(r, 0.0), r))  # noqa: E731
    vistas = set(rails)
    frente = []
    # O MCU fica no rail dele, mesmo que outro pino toque noutro.
    if placa.mcu_ref and placa.mcu_rail in rails:
        out[placa.mcu_ref] = (placa.mcu_rail, placa.mcu_ref)
        frente.append(placa.mcu_ref)
    for ref in ordem(r for n in rails for r in na_net.get(n, ())):
        if ref in out or ref not in peso:
            continue
        # Uma peça entre dois rails é do de tensão mais alta: é de lá que a corrente vem.
        rail = max(nets_de[ref] & rails, key=lambda n: (placa.rails.get(n, 0.0), n))
        out[ref] = (rail, ref)
        frente.append(ref)
    while frente:
        seguinte = []
        for ref in frente:
            rail, cabeca = out[ref]
            nets = nets_de.get(ref, set()) - vistas
            for net in sorted(nets & da_corrente if ref == placa.mcu_ref else nets):
                vistas.add(net)
                for outra in ordem(na_net[net]):
                    if outra in out or outra not in peso:
                        continue
                    # O que um pino do MCU alimenta não é "o MCU": cada peça faz o seu grupo.
                    out[outra] = (rail, outra if ref == placa.mcu_ref else cabeca)
                    seguinte.append(outra)
        frente = ordem(seguinte)
    return out


def _nome(refs: list[str], p: dict[str, float]) -> str:
    """As peças que mais gastam no grupo: "K3", "K3 e Q4", "R1, D2 e mais 3"."""
    total = sum(p[r] for r in refs) or 1.0
    grandes = [r for r in refs if p[r] >= 0.02 * total] or refs[:1]
    if len(grandes) <= 2:
        return " e ".join(grandes)
    return f"{grandes[0]}, {grandes[1]} e mais {len(grandes) - 2}"


def calcular(amb, est, sol, maximo: tuple | None = None) -> dict:
    """O diagrama: nós (fontes, reguladores, passagens, cargas) e, para cada um, o rail de onde recebe
    (`de`) e o que alimenta (`para`). Potências em W. `maximo`: `tudo_ligado(amb)`, para mostrar as peças
    que agora estão desligadas e o que gastariam."""
    placa, en = amb.dc, amb.energia
    comps = placa.nl.components
    v = lambda net: est.tensoes.get(net, 0.0)  # noqa: E731
    p = _potencias(sol, est)
    p_max = _potencias(maximo[1], maximo[0]) if maximo else {}
    # Os rails a que alguma coisa dá tensão agora (os outros estão a 0 V).
    rails = {net for net in est.tensoes if not e_massa(net)}
    onde = _cabecas(placa, rails, {r: max(p.get(r, 0.0), p_max.get(r, 0.0)) for r in {**p, **p_max}},
                     _dao_corrente(placa, sol) | (_dao_corrente(placa, maximo[1]) if maximo else set()))
    valor = lambda ref: comps[ref].value if ref in comps else ""  # noqa: E731
    nos: list[dict] = []
    sai: dict[str, float] = {}  # rail -> W que já têm dono

    vistos = set()
    for f in sorted(en.fontes, key=lambda f: -f.tensao_vazio()):
        d = est.fontes.get(f.ref)
        if d is None or f.net in vistos:  # várias fontes no mesmo rail: dá a de tensão mais alta
            continue
        vistos.add(f.net)
        nos.append({"id": f"fonte:{f.ref}", "tipo": f.tipo, "nome": f.ref, "refs": [f.ref], "valor": valor(f.ref), "de": None, "para": f.net,
                    "v": v(f.net), "i_a": d["corrente_ma"] / 1e3, "p_w": v(f.net) * d["corrente_ma"] / 1e3, "i_max_a": f.corrente_max or None})
    for lig in est.ligacoes:
        if lig.tipo == "regulador":
            d = est.reguladores.get(lig.ref)
            if d is None:
                continue
            i, perda = d["corrente_ma"] / 1e3, d["potencia_w"]
        else:
            i = est.passagens.get(lig.chave, 0.0)
            perda = _perda(sol, est, lig)
        entra = v(lig.saida) * i + perda if lig.tipo == "regulador" else v(lig.entrada) * i
        sai[lig.entrada] = sai.get(lig.entrada, 0.0) + entra
        nos.append({"id": f"{lig.tipo}:{lig.chave}", "tipo": "regulador" if lig.tipo == "regulador" else "passagem", "peca": lig.tipo,
                    "nome": lig.ref, "refs": [lig.ref], "valor": valor(lig.ref), "de": lig.entrada, "para": lig.saida, "v": v(lig.saida),
                    "i_a": i, "p_w": entra, "perda_w": perda, "i_max_a": lig.i_max or None})
    entra_w = sum(n["p_w"] for n in nos if n["de"] is None)

    grupos: dict[tuple[str, str], list[str]] = {}
    for ref, chave in onde.items():
        grupos.setdefault(chave, []).append(ref)
    por_rail: dict[str, list[tuple[str, list[str], float]]] = {}
    for (rail, cabeca), refs in grupos.items():
        refs.sort(key=lambda r: (-p.get(r, 0.0), r))
        soma = sum(p.get(r, 0.0) for r in refs)
        maxima = sum(p_max.get(r, 0.0) for r in refs)
        if maxima >= P_DESLIGADA_W and soma < 0.1 * maxima:
            refs.sort(key=lambda r: (-p_max.get(r, 0.0), r))
            nos.append({"id": f"desligada:{cabeca}", "tipo": "desligada", "nome": _nome(refs[:1], p_max), "refs": refs, "valor": valor(refs[0]),
                        "de": rail, "para": None, "p_w": soma, "p_max_w": maxima})
            sai[rail] = sai.get(rail, 0.0) + soma
        elif soma >= P_VISIVEL_W:
            por_rail.setdefault(rail, []).append((cabeca, [r for r in refs if p.get(r, 0.0) > 0], soma))
    i_de = lambda ref: next((sol.componentes[ref][k] for k in ("i_a", "ic_a", "id_a") if sol.componentes.get(ref, {}).get(k) is not None), None)  # noqa: E731
    for rail, gs in por_rail.items():
        gs.sort(key=lambda g: (-g[2], g[0]))
        pequenos = [g for k, g in enumerate(gs) if g[1][0] != placa.mcu_ref and (g[2] < FRACAO_PEQUENA * entra_w or k >= GRUPOS_MAX)]
        if len(pequenos) < 2:
            pequenos = []
        for g in gs:
            sai[rail] = sai.get(rail, 0.0) + g[2]
            if g in pequenos:
                continue
            cabeca, refs, soma = g
            no = {"id": f"carga:{cabeca}", "tipo": "mcu" if refs[0] == placa.mcu_ref else "carga", "nome": _nome(refs, p), "refs": refs,
                  "valor": valor(refs[0]), "de": rail, "para": None, "p_w": soma, "i_a": abs(i_de(refs[0]) or 0.0) or None,
                  "partes": [{"ref": r, "p_w": p[r]} for r in refs[:4]]}
            nos.append(no)
        if pequenos:
            refs = sorted((r for g in pequenos for r in g[1]), key=lambda r: (-p[r], r))
            nos.append({"id": f"outras:{rail}", "tipo": "outras", "nome": f"Outras {len(refs)} peças", "refs": refs, "valor": "", "de": rail,
                        "para": None, "p_w": sum(g[2] for g in pequenos)})
    # O que sai de cada rail pela árvore e nenhuma peça explica.
    for rail, i in est.totais.items():
        falta = v(rail) * i - sai.get(rail, 0.0)
        if rail in rails and falta > max(0.02 * entra_w, 0.001):
            nos.append({"id": f"resto:{rail}", "tipo": "resto", "nome": "Outros consumos", "refs": [], "valor": "", "de": rail, "para": None, "p_w": falta})
    arred = lambda x: round(x, 5) if isinstance(x, float) else x  # noqa: E731
    limpo = lambda d: {k: ([limpo(y) for y in x] if k == "partes" else arred(x)) for k, x in d.items()}  # noqa: E731
    return {"entra_w": arred(entra_w), "convergiu": sol.convergiu, "brownout": est.brownout, "mcu": placa.mcu_ref or None, "avisos": list(est.avisos),
            "nos": [limpo(n) for n in nos],
            "rails": {net: {"v": arred(v(net)), "i_a": arred(est.totais.get(net, 0.0))} for net in sorted(rails)}}
