"""Leitura da placa física (.kicad_pcb) para a vista 3D.

Extrai o contorno da placa, os furos, os componentes (posição, lado, caixa do
corpo, altura e modelo 3D), os pads, as pistas, as vias, as zonas de cobre e a
serigrafia. O resultado é um dicionário simples que a interface desenha.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from . import sexpr as sx


class PcbError(RuntimeError):
    pass


def _f(v) -> float:
    return float(v)


def _xy(node) -> tuple[float, float]:
    return _f(node[1]), _f(node[2])


def _rot(x: float, y: float, deg: float) -> tuple[float, float]:
    """Rotação no sentido do KiCad (anti-horário visto de cima, Y para baixo)."""
    if not deg:
        return x, y
    a = math.radians(deg)
    c, s = math.cos(a), math.sin(a)
    return x * c + y * s, -x * s + y * c


def _arc_points(start, mid, end, n=16):
    """Pontos de um arco definido por início, meio e fim."""
    (x1, y1), (x2, y2), (x3, y3) = start, mid, end
    d = 2 * (x1 * (y2 - y3) + x2 * (y3 - y1) + x3 * (y1 - y2))
    if abs(d) < 1e-12:
        return [start, end]
    ux = ((x1**2 + y1**2) * (y2 - y3) + (x2**2 + y2**2) * (y3 - y1) + (x3**2 + y3**2) * (y1 - y2)) / d
    uy = ((x1**2 + y1**2) * (x3 - x2) + (x2**2 + y2**2) * (x1 - x3) + (x3**2 + y3**2) * (x2 - x1)) / d
    r = math.hypot(x1 - ux, y1 - uy)
    a1 = math.atan2(y1 - uy, x1 - ux)
    a2 = math.atan2(y2 - uy, x2 - ux)
    a3 = math.atan2(y3 - uy, x3 - ux)

    def norm(a):
        return a % (2 * math.pi)

    # sentido que passa pelo ponto do meio
    ccw = norm(a2 - a1) < norm(a3 - a1)
    sweep = norm(a3 - a1) if ccw else -norm(a1 - a3)
    steps = max(4, int(abs(sweep) / (2 * math.pi) * 64), n if abs(sweep) > 1 else 4)
    return [(ux + r * math.cos(a1 + sweep * i / steps), uy + r * math.sin(a1 + sweep * i / steps)) for i in range(steps + 1)]


def _circle_points(cx, cy, r, n=48):
    return [(cx + r * math.cos(2 * math.pi * i / n), cy + r * math.sin(2 * math.pi * i / n)) for i in range(n + 1)]


def _shape_polylines(node, kind: str) -> list[list[tuple[float, float]]]:
    """Converte gr_*/fp_* numa ou mais polilinhas (coordenadas locais)."""
    k = kind[3:]
    if k == "line":
        return [[_xy(sx.child(node, "start")), _xy(sx.child(node, "end"))]]
    if k == "rect":
        (x1, y1), (x2, y2) = _xy(sx.child(node, "start")), _xy(sx.child(node, "end"))
        return [[(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]]
    if k == "circle":
        c = _xy(sx.child(node, "center"))
        e = _xy(sx.child(node, "end"))
        return [_circle_points(c[0], c[1], math.hypot(e[0] - c[0], e[1] - c[1]))]
    if k == "arc":
        mid = sx.child(node, "mid")
        if mid is not None:
            return [_arc_points(_xy(sx.child(node, "start")), _xy(mid), _xy(sx.child(node, "end")))]
        # formato antigo (KiCad 5): start = centro, end = ponto inicial, angle
        c = _xy(sx.child(node, "start"))
        p = _xy(sx.child(node, "end"))
        ang = math.radians(_f(sx.value(node, "angle", "0")))
        r = math.hypot(p[0] - c[0], p[1] - c[1])
        a0 = math.atan2(p[1] - c[1], p[0] - c[0])
        n = max(4, int(abs(ang) / (2 * math.pi) * 64))
        return [[(c[0] + r * math.cos(a0 + ang * i / n), c[1] + r * math.sin(a0 + ang * i / n)) for i in range(n + 1)]]
    if k in ("curve", "bezier"):
        # curva de Bézier cúbica (KiCad 6+: 4 pontos em pts); 32 segmentos chegam para cantos de placa
        pts = sx.child(node, "pts")
        cp = [_xy(p) for p in sx.children(pts, "xy")] if pts else []
        if len(cp) != 4:
            return [cp] if len(cp) >= 2 else []
        (x0, y0), (x1, y1), (x2, y2), (x3, y3) = cp
        n = 32
        out = []
        for i in range(n + 1):
            t = i / n
            u = 1 - t
            a, b, c, d = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
            out.append((a * x0 + b * x1 + c * x2 + d * x3, a * y0 + b * y1 + c * y2 + d * y3))
        out[0], out[-1] = cp[0], cp[3]  # pontas exatas, para encadear com as linhas vizinhas
        return [out]
    if k in ("poly", "polygon"):
        pts = sx.child(node, "pts")
        out = [_xy(p) for p in sx.children(pts, "xy")] if pts else []
        if out:
            out.append(out[0])
        return [out]
    return []


def _layer(node) -> str:
    return sx.value(node, "layer", "") or ""


def _net_name(node, nets: dict[str, str] | None = None) -> str:
    """A net de um pad, pista, via ou zona: `(net 3 "GND")` nos pads até ao KiCad 9, `(net 3)` no
    resto (o nome está em `nets`, a lista do topo) e `(net "GND")` desde o KiCad 10."""
    n = sx.child(node, "net")
    if n is None:
        return ""
    if len(n) > 2:
        return n[2]
    v = n[1] if len(n) > 1 else ""
    if re.fullmatch(r"\d+", v or ""):
        return (nets or {}).get(v, "")
    return v


def _chain_loops(segments: list[list[tuple[float, float]]], tol=0.01) -> list[list[tuple[float, float]]]:
    """Junta segmentos soltos do Edge.Cuts em contornos fechados."""
    segs = [s for s in segments if len(s) >= 2]
    loops = []
    closed = [s for s in segs if math.dist(s[0], s[-1]) < tol and len(s) > 2]
    open_ = [s for s in segs if not (math.dist(s[0], s[-1]) < tol and len(s) > 2)]
    loops += closed
    while open_:
        cur = list(open_.pop(0))
        changed = True
        while changed and math.dist(cur[0], cur[-1]) >= tol:
            changed = False
            for i, s in enumerate(open_):
                if math.dist(cur[-1], s[0]) < tol:
                    cur += s[1:]
                elif math.dist(cur[-1], s[-1]) < tol:
                    cur += list(reversed(s))[1:]
                elif math.dist(cur[0], s[-1]) < tol:
                    cur = s[:-1] + cur
                elif math.dist(cur[0], s[0]) < tol:
                    cur = list(reversed(s))[:-1] + cur
                else:
                    continue
                open_.pop(i)
                changed = True
                break
        if len(cur) > 2:
            loops.append(cur)
    return loops


def _area(poly) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]))) / 2


# Alturas típicas (mm) quando não há modelo 3D. A ordem conta: o primeiro padrão ganha.
HEIGHTS = [
    (r"ESP32|WROOM|WROVER|RF_Module", 3.2, "modulo"),
    (r"Relay|RAS-|REL", 15.5, "rele"),
    (r"PinHeader|Pin_Header|PinSocket", 8.5, "header"),
    (r"TB\d|Terminal|DG30|klema|CONN.*5\.0|Screw", 10.0, "terminal"),
    (r"PWR.?J|PJ-|Jack|BarrelJack", 11.0, "jack"),
    (r"RJ45|Magjack|LAN", 13.5, "rj45"),
    (r"USB", 3.0, "usb"),
    (r"SD|MicroSD|MICRO_SD", 1.9, "sd"),
    (r"BAT|JST|PH-|DW02", 4.5, "jst"),
    # LED de 5 mm (LED_D5.0mm, LED-5mm). Os "5mm" dos pads (LED_0603_…_Pad1.05x0.95mm) não contam.
    (r"LED[^\d.]*(?<!W)5(?:\.0)?mm", 8.6, "led5"),
    (r"LED", 0.8, "led"),
    (r"SOT|SOD|DO-|SMA|SMB", 1.1, "smd"),
    (r"QFN|QFP|SO-?\d|SOIC|MSOP|TSSOP|SSOP", 1.2, "ic"),
    (r"_0402|0402", 0.35, "passivo"),
    (r"_0603|0603", 0.5, "passivo"),
    (r"_0805|0805", 0.6, "passivo"),
    (r"_1206|1206", 0.65, "passivo"),
    (r"Button|SW|T1107|TACT|Switch", 3.5, "botao"),
    (r"Crystal|XTAL|QSG|HC-?49", 1.0, "cristal"),
    (r"IR|GP1U", 5.0, "ir"),
    (r"^Connector", 6.5, "generico"),
    (r"Fiducial|MountingHole|Hole|TestPoint|SJ_|Jumper|LOGO|Logo", 0.0, "nenhum"),
]


# Bibliotecas de footprints do KiCad: altura mediana (mm) dos modelos 3D oficiais de cada uma (até 12
# modelos, medidos em dez 2026; nos cristais, a dos SMD) e o tipo. Ganham aos HEIGHTS, que só veem bocados
# do nome e nestas se enganam ("BarrelJack" tem "REL", "Flange" tem "LAN"). Os chips (0402...) continuam pelos HEIGHTS.
KICAD = {
    "Battery": (7.5, "jst"), "Buzzer_Beeper": (7.0, "generico"), "Capacitor_THT": (10.0, "generico"), "Connector": (12.5, "generico"),
    "Connector_AMASS": (16.5, "generico"), "Connector_Audio": (5.5, "jack"), "Connector_BarrelJack": (9.0, "jack"),
    "Connector_Coaxial": (8.0, "generico"), "Connector_DIN": (10.5, "generico"), "Connector_Dsub": (12.5, "generico"),
    "Connector_FFC-FPC": (2.0, "generico"), "Connector_IDC": (9.0, "generico"), "Connector_JST": (5.5, "jst"), "Connector_Molex": (6.5, "generico"),
    "Connector_Phoenix_GMSTB": (10.5, "terminal"), "Connector_Phoenix_MC": (8.5, "terminal"), "Connector_Phoenix_MC_HighVoltage": (9.0, "terminal"),
    "Connector_Phoenix_MSTB": (10.5, "terminal"), "Connector_Phoenix_SPT": (13.5, "terminal"), "Connector_Pin": (6.5, "generico"),
    "Connector_PinHeader_1.00mm": (3.5, "header"), "Connector_PinHeader_1.27mm": (4.0, "header"), "Connector_PinHeader_2.00mm": (6.0, "header"),
    "Connector_PinSocket_1.00mm": (2.2, "header"), "Connector_PinSocket_1.27mm": (4.5, "header"), "Connector_PinSocket_2.00mm": (4.2, "header"),
    "Connector_Stocko": (14.0, "generico"), "Connector_TE-Connectivity": (5.5, "generico"), "Connector_Video": (6.0, "generico"),
    "Connector_Wuerth": (5.0, "generico"), "Converter_ACDC": (19.0, "generico"), "Converter_DCDC": (10.0, "generico"), "Crystal": (1.0, "cristal"),
    "Diode_THT": (7.0, "generico"), "Display": (8.0, "generico"), "Display_7Segment": (6.5, "generico"), "Fuse": (11.5, "generico"),
    "Inductor_SMD": (3.0, "smd"), "Inductor_THT": (19.0, "generico"), "LED_SMD": (1.5, "led"), "LED_THT": (10.0, "led"), "Module": (5.0, "generico"),
    "OptoDevice": (4.0, "generico"), "Package_CSP": (0.7, "ic"), "Package_DFN_QFN": (0.8, "ic"), "Package_DIP": (3.7, "ic"),
    "Package_DirectFET": (0.7, "smd"), "Package_LGA": (0.8, "ic"), "Package_SIP": (22.5, "generico"), "Package_SON": (0.8, "ic"),
    "Package_TO_SOT_THT": (10.5, "smd"), "Potentiometer_SMD": (2.5, "generico"), "Potentiometer_THT": (7.5, "generico"), "Relay_SMD": (8.0, "rele"),
    "Resistor_THT": (6.0, "generico"), "Sensor_Current": (20.0, "generico"), "Transformer_SMD": (8.5, "generico"), "Transformer_THT": (34.0, "generico"),
}

# As medidas que o nome do footprint traz -> a altura. São as contas dos modelos oficiais do KiCad, exceto a
# do eletrolítico em pé (~1,6 vezes o diâmetro, no mínimo 11 mm): os deles são mais baixos do que os que se vendem.
_N = r"(\d+(?:\.\d+)?)"
NO_NOME = [(re.compile(padrao), conta) for padrao, conta in [
    (rf"^LED_D{_N}mm.*_Horizontal.*_Z{_N}mm", lambda d, z: z + 0.6 * d),
    (rf"^(?!LED|Resonator).*_H{_N}mm", lambda h: h),  # nestes dois, o H é a profundidade
    (rf"^(?:CP?_Elec|Buzzer)_{_N}x{_N}", lambda _, h: h),
    (rf"^L_{_N}x{_N}_H{_N}(?:_|$)", lambda w, d, h: h),
    (rf"^CP?_Radial_D{_N}mm", lambda d: max(11.0, 1.6 * d)),
    (rf"^(?:C|RV)_Disc_D{_N}mm", lambda d: d),
    (rf"^C_Rect_L{_N}mm", lambda c: max(10.0, 0.65 * c)),
    (rf"_Axial.*_L{_N}mm.*_Vertical", lambda c: c + 3.0),
    (rf"_Axial.*_[DW]{_N}mm", lambda d: d),
    (rf"^Pin(?:Header|Socket)_.*_P{_N}mm_.*Horizontal", lambda p: p),
    (r"^TO-(?:92|126|218|220|247|264|3P).*_Horizontal", lambda: 4.5),
    (r"^TO-92L", lambda: 10.5), (r"^TO-92", lambda: 7.5), (r"^TO-126", lambda: 14.0), (r"^TO-(?:218|3P)", lambda: 22.5),
    (r"^TO-220", lambda: 21.5), (r"^TO-247", lambda: 25.5), (r"^TO-251", lambda: 9.0), (r"^TO-252", lambda: 2.3), (r"^TO-262", lambda: 13.5),
    (r"^TO-263", lambda: 4.4), (r"^TO-264", lambda: 28.5), (r"^D_SM[ABC](?:_|$)", lambda: 2.2), (r"^USB3?_A_", lambda: 7.7),
    (r"^Crystal_HC49-4H", lambda: 4.1), (r"^Crystal_HC(?:18|49)-U.*_Vertical", lambda: 13.1),
]]


def altura_do_nome(lib: str) -> float | None:
    """A altura (mm) que se tira do nome do footprint (`L_12x12mm_H8mm`, `RV_Disc_D12mm...`, `TO-220-3_Vertical`), ou None."""
    nome = lib.split(":")[-1]
    m, conta = next(((m, conta) for padrao, conta in NO_NOME if (m := padrao.search(nome))), (None, None))
    return round(conta(*map(float, m.groups())), 1) or None if m else None


def classify(lib: str, ref: str) -> tuple[float, str]:
    """A altura suposta (mm) e o tipo de uma peça, pelo nome do footprint. 0 e "nenhum": não é uma peça (um furo, um logótipo)."""
    text = f"{lib} {ref}"
    h, kind = next(((h, kind) for pat, h, kind in HEIGHTS if re.search(pat, text, re.I)), (1.5, "generico"))
    if kind != "led5" and "Metric" not in lib:
        h, kind = KICAD.get(lib.split(":")[0], (h, kind))
    return (altura_do_nome(lib) or h) if h else 0.0, kind


def parse_pcb(path: str | Path) -> dict:
    root = sx.ler(path)
    if sx.head(root) != "kicad_pcb":
        raise PcbError("não parece uma placa KiCad (falta '(kicad_pcb')")
    general = sx.child(root, "general")
    thickness = _f(sx.value(general, "thickness", "1.6")) if general else 1.6

    edge_segments: list = []
    silk: dict[str, list] = {"F": [], "B": []}
    holes: list[dict] = []
    footprints: list[dict] = []

    for kind in ("gr_line", "gr_rect", "gr_circle", "gr_arc", "gr_poly", "gr_curve"):
        for g in sx.children(root, kind):
            lay = _layer(g)
            polys = _shape_polylines(g, kind)
            if lay == "Edge.Cuts":
                edge_segments += polys
            elif lay in ("F.SilkS", "B.SilkS"):
                silk[lay[0]] += polys

    fp_nodes = sx.children(root, "footprint") + sx.children(root, "module")
    for fp in fp_nodes:
        at = sx.child(fp, "at")
        fx, fy = _xy(at)
        frot = _f(at[3]) if len(at) > 3 else 0.0
        side = "B" if _layer(fp).startswith("B.") else "F"
        props = sx.properties(fp)
        ref = props.get("Reference", "")
        value = props.get("Value", "")
        for t in sx.children(fp, "fp_text"):
            if len(t) > 2 and t[1] == "reference":
                ref = t[2]
            elif len(t) > 2 and t[1] == "value":
                value = t[2]
        lib = fp[1] if len(fp) > 1 and isinstance(fp[1], str) else ""

        def to_abs(x, y):
            rx, ry = _rot(x, y, frot)
            return round(fx + rx, 4), round(fy + ry, 4)

        fab: list = []
        crt: list = []
        circulos: dict[str, float] = {"fab": 0.0, "courtyard": 0.0}  # o diâmetro do maior círculo de cada camada
        for kind in ("fp_line", "fp_rect", "fp_circle", "fp_arc", "fp_poly", "fp_curve"):
            for g in sx.children(fp, kind):
                lay = _layer(g)
                polys = _shape_polylines(g, kind)
                if kind == "fp_circle" and lay.endswith((".Fab", ".CrtYd")):
                    onde = "fab" if lay.endswith(".Fab") else "courtyard"
                    circulos[onde] = max([circulos[onde], *(max(x for x, _ in p) - min(x for x, _ in p) for p in polys)])
                if lay.endswith(".Fab"):
                    fab += polys
                elif lay.endswith(".CrtYd"):
                    crt += polys
                elif lay.endswith(".SilkS"):
                    silk[lay[0]] += [[to_abs(*p) for p in poly] for poly in polys]
                elif lay == "Edge.Cuts":
                    edge_segments += [[to_abs(*p) for p in poly] for poly in polys]

        pads = []
        for p in sx.children(fp, "pad"):
            pat = sx.child(p, "at")
            px, py = _xy(pat)
            prot = _f(pat[3]) if len(pat) > 3 else 0.0
            size = sx.child(p, "size")
            w, h = (_f(size[1]), _f(size[2])) if size else (0.0, 0.0)
            drill_node = sx.child(p, "drill")
            drill = None
            if drill_node is not None:
                nums = [v for v in drill_node[1:] if isinstance(v, str) and re.fullmatch(r"-?[\d.]+", v)]
                if nums:
                    drill = [_f(nums[0]), _f(nums[1]) if len(nums) > 1 else _f(nums[0])]
            layers = sx.child(p, "layers")
            layer_names = [v for v in (layers[1:] if layers else []) if isinstance(v, str)]
            ax, ay = to_abs(px, py)
            pad = {
                "n": p[1] if len(p) > 1 else "",
                "tipo": p[2] if len(p) > 2 else "",
                "forma": p[3] if len(p) > 3 else "rect",
                "x": ax,
                "y": ay,
                "w": w,
                "h": h,
                "rot": prot,  # no ficheiro já inclui a rotação do componente
                "furo": drill,
                "camadas": layer_names,
                "net": _net_name(p),
            }
            pads.append(pad)
            if drill and pad["tipo"] in ("thru_hole", "np_thru_hole"):
                holes.append({"x": ax, "y": ay, "w": drill[0], "h": drill[1], "rot": prot})

        body_src = fab or crt
        pts = [pt for poly in body_src for pt in poly]
        if not pts:
            pts = [(pd["x"] - fx, pd["y"] - fy) for pd in pads]  # aproximação
            pts = [_rot(x, y, -frot) for x, y in pts]
        if pts:
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            bbox = [min(xs), min(ys), max(xs), max(ys)]
        else:
            bbox = [-0.5, -0.5, 0.5, 0.5]

        caixa_de = "fab" if fab else "courtyard" if crt else "pads"
        lados = sorted((bbox[2] - bbox[0], bbox[3] - bbox[1]))
        redondo = lados[1] <= 1.15 * lados[0] and circulos.get(caixa_de, 0.0) >= 0.9 * lados[0] > 0
        height, kind = classify(lib, ref)
        models = []
        for m in sx.children(fp, "model"):
            if sx.has_flag(m, "hide"):
                continue
            off = sx.child(m, "offset")
            xyz = sx.child(off, "xyz") if off else None
            sc = sx.child(sx.child(m, "scale") or [], "xyz") if sx.child(m, "scale") else None
            rt = sx.child(sx.child(m, "rotate") or [], "xyz") if sx.child(m, "rotate") else None
            models.append(
                {
                    "ficheiro": m[1],
                    "offset": [_f(v) for v in xyz[1:4]] if xyz else [0, 0, 0],
                    "escala": [_f(v) for v in sc[1:4]] if sc else [1, 1, 1],
                    "rotacao": [_f(v) for v in rt[1:4]] if rt else [0, 0, 0],
                }
            )
        footprints.append(
            {
                "ref": ref,
                "valor": value,
                "lib": lib,
                "x": fx,
                "y": fy,
                "rot": frot,
                "lado": side,
                "caixa": [round(v, 4) for v in bbox],
                "caixa_de": caixa_de,
                "redondo": redondo,  # o corpo é um círculo
                "altura": height,
                "altura_estado": "suposta",  # "confirmada" quando o modelos3d.toml a traz (modelos3d.aplicar)
                "tipo": kind,
                "pads": pads,
                "modelos": models,
                "dnp": sx.has_flag(fp, "dnp") or sx.has_flag(sx.child(fp, "attr") or [], "dnp"),
            }
        )

    tracks = []
    for s in sx.children(root, "segment"):
        (x1, y1), (x2, y2) = _xy(sx.child(s, "start")), _xy(sx.child(s, "end"))
        tracks.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": _f(sx.value(s, "width", "0.2")), "camada": _layer(s)})
    for s in sx.children(root, "arc"):
        pts = _arc_points(_xy(sx.child(s, "start")), _xy(sx.child(s, "mid")), _xy(sx.child(s, "end")), 8)
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            tracks.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": _f(sx.value(s, "width", "0.2")), "camada": _layer(s)})

    vias = []
    for v in sx.children(root, "via"):
        x, y = _xy(sx.child(v, "at"))
        vias.append({"x": x, "y": y, "d": _f(sx.value(v, "size", "0.8")), "furo": _f(sx.value(v, "drill", "0.4"))})

    zones = []
    for z in sx.children(root, "zone"):
        for fpoly in sx.children(z, "filled_polygon"):
            lay = _layer(fpoly) or _layer(z)
            pts = sx.child(fpoly, "pts")
            poly = [_xy(p) for p in sx.children(pts, "xy")] if pts else []
            if lay in ("F.Cu", "B.Cu") and len(poly) > 2:
                zones.append({"camada": lay, "pontos": [[round(x, 3), round(y, 3)] for x, y in poly]})

    loops = _chain_loops(edge_segments)
    if loops:
        loops.sort(key=_area, reverse=True)
        outline, cutouts = loops[0], loops[1:]
    else:
        # sem Edge.Cuts: retângulo à volta de tudo
        xs = [f["x"] for f in footprints] or [0]
        ys = [f["y"] for f in footprints] or [0]
        x1, y1, x2, y2 = min(xs) - 5, min(ys) - 5, max(xs) + 5, max(ys) + 5
        outline, cutouts = [(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)], []

    # Lista única dos modelos 3D; cada modelo do componente aponta para ela por "id".
    unicos: list[str] = []
    for fp in footprints:
        for m in fp["modelos"]:
            if m["ficheiro"] not in unicos:
                unicos.append(m["ficheiro"])
            m["id"] = unicos.index(m["ficheiro"])

    xs, ys = [p[0] for p in outline], [p[1] for p in outline]
    return {
        "modelos3d": unicos,
        "fonte": str(path),
        "espessura": thickness,
        "limites": [min(xs), min(ys), max(xs), max(ys)],
        "contorno": [[round(x, 4), round(y, 4)] for x, y in outline],
        "recortes": [[[round(x, 4), round(y, 4)] for x, y in c] for c in cutouts],
        "furos": holes,
        "componentes": footprints,
        "pistas": tracks,
        "vias": vias,
        "zonas": zones,
        "serigrafia": {k: [[[round(x, 3), round(y, 3)] for x, y in p] for p in v] for k, v in silk.items()},
    }
