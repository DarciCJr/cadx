"""Converte o desenho ezdxf para JSON (para o visualizador) e aplica as edições.

Exibição: tudo vira geometria simples. Editáveis por propriedade (com handle próprio):
LINE, TEXT, MTEXT, CIRCLE, ARC, LWPOLYLINE do model space, no plano XY (extrusão +Z).
As demais (blocos, hachuras, cotas, splines…) vão achatadas em `POLY`; os filhos de um
bloco levam `grp` = handle do INSERT, para a tela selecionar o bloco inteiro.

Edição (apply_changes), sempre sobre o documento aberto, preservando o que não foi tocado:
- update: só os campos que de fato mudaram são regravados (MTEXT movido mantém a formatação,
  Z e o segundo ponto de textos alinhados são preservados);
- add / delete;
- ops: transformação (mover, girar, escalar, espelhar), cópia e exclusão de QUALQUER entidade
  do model space, aplicadas com `transform()` do ezdxf (blocos, hachuras e cotas ficam íntegros);
- layers: layers novos.
Tudo é validado antes de aplicar: entrada inválida não altera o documento.
"""
from __future__ import annotations

import logging
import math
import re
from collections import Counter
from typing import Any, Iterable

from ezdxf import colors
from ezdxf import path as ezpath
from ezdxf.document import Drawing
from ezdxf.entities import DXFGraphic
from ezdxf.math import Matrix44, Vec2, Vec3
from ezdxf.render import hatching

logging.getLogger("ezdxf").setLevel(logging.ERROR)  # avisos de cópia de entidades virtuais

EDITABLE = {"LINE", "TEXT", "MTEXT", "CIRCLE", "ARC", "LWPOLYLINE"}
ADDABLE = {"LINE", "TEXT", "MTEXT", "CIRCLE", "ARC", "LWPOLYLINE", "DIMENSION"}
MAX_DEPTH = 6  # profundidade de blocos aninhados
MAX_HATCH_LINES = 4000  # acima disso a hachura vira preenchimento translúcido
# entidades cujo conteúdo é um bloco (o CAD grava a geometria pronta)
VIRTUAL = {"INSERT", "DIMENSION", "ARC_DIMENSION", "LARGE_RADIAL_DIMENSION", "LEADER",
           "MLEADER", "MULTILEADER", "ACAD_TABLE", "ACAD_PROXY_ENTITY"}
FILLED = {"SOLID", "TRACE", "3DFACE"}
NOT_DRAWN = {"3DSOLID", "REGION", "BODY", "IMAGE", "XLINE", "RAY", "WIPEOUT", "OLE2FRAME",
             "OLEFRAME", "MESH", "SURFACE", "UNDERLAY", "PDFUNDERLAY", "DWFUNDERLAY",
             "DGNUNDERLAY", "ATTDEF", "VIEWPORT", "SEQEND", "VERTEX"}
SILENT = {"VIEWPORT", "ATTDEF", "SEQEND", "VERTEX"}  # não desenhados por natureza
LAYER_NAME = re.compile(r'^[^<>/\\":;?*|=`]{1,255}$')


class _Ctx:
    """Estado da conversão."""

    def __init__(self, doc: Drawing, layers: dict, tol: float):
        self.doc, self.layers, self.tol = doc, layers, tol
        self.nd = max(0, -math.floor(math.log10(tol))) + 1  # casas decimais da geometria de exibição
        self.not_drawn: Counter = Counter()
        self.failed: Counter = Counter()


def _rgb_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(rgb)


def _layer_info(doc: Drawing) -> dict[str, dict]:
    out = {}
    for layer in doc.layers:
        rgb = layer.rgb or colors.aci2rgb(abs(layer.color) or 7)
        out[layer.dxf.name] = {
            "name": layer.dxf.name,
            "color": _rgb_hex(rgb),
            "visible": layer.is_on() and not layer.is_frozen(),
            "linetype": layer.dxf.get("linetype", "Continuous"),
            "lw": layer.dxf.get("lineweight", -3),
        }
    return out


def _linetypes(doc: Drawing) -> dict[str, list[float]]:
    """Padrão simplificado (traço, espaço, …) de cada tipo de linha tracejado."""
    out = {}
    for lt in doc.linetypes:
        try:
            pat = [abs(float(v)) for v in lt.simplified_line_pattern()]
        except Exception:
            continue
        if len(pat) >= 2 and sum(pat) > 0:
            out[lt.dxf.name.upper()] = pat
    return out


def _color(e, layer: str, layers: dict, parent_color: str | None) -> str:
    rgb = getattr(e, "rgb", None)
    if rgb:  # true color
        return _rgb_hex(rgb)
    aci = e.dxf.get("color", 256)
    if aci == 0 and parent_color:  # BYBLOCK
        return parent_color
    if aci in (0, 256):  # BYLAYER
        lay = layers.get(layer)
        return lay["color"] if lay else "#ffffff"
    return _rgb_hex(colors.aci2rgb(aci))


def _linetype(e, layer: str, layers: dict, parent_lt: str | None) -> str | None:
    name = e.dxf.get("linetype", "BYLAYER").upper()
    if name == "BYBLOCK":
        name = (parent_lt or "CONTINUOUS").upper()
    elif name == "BYLAYER":
        lay = layers.get(layer)
        name = (lay["linetype"] if lay else "CONTINUOUS").upper()
    return None if name in ("CONTINUOUS", "BYLAYER", "BYBLOCK") else name


def _lineweight(e, layer: str, layers: dict, parent_lw: int | None) -> int:
    lw = e.dxf.get("lineweight", -1)
    if lw == -2:  # BYBLOCK
        lw = parent_lw if parent_lw is not None else -3
    if lw == -1:  # BYLAYER
        lay = layers.get(layer)
        lw = lay["lw"] if lay else -3
    return lw


def _r(v: float, nd: int = 6) -> float:
    return round(float(v), nd)


def _xy(v, nd: int = 6) -> list[float]:
    return [round(v[0], nd), round(v[1], nd)]


def _plane_xy(e) -> bool:
    """Entidade no plano XY do WCS (extrusão +Z): pode ser editada em 2D."""
    ex = e.dxf.get("extrusion", (0, 0, 1))
    return abs(ex[0]) < 1e-9 and abs(ex[1]) < 1e-9 and ex[2] > 0


# ---------------------------------------------------------------- textos

def _text_anchor(e) -> Vec3:
    """Ponto que a tela mostra/edita para TEXT/ATTRIB (em OCS): align_point se alinhado, senão insert."""
    halign, valign = e.dxf.get("halign", 0), e.dxf.get("valign", 0)
    if (halign or valign) and halign not in (3, 5) and e.dxf.hasattr("align_point"):
        return Vec3(e.dxf.align_point)
    return Vec3(e.dxf.insert)


def _text_dict(e, base: dict) -> dict:
    t = e.dxftype()
    ex = Vec3(e.dxf.get("extrusion", (0, 0, 1)))
    if t in ("TEXT", "ATTRIB", "ATTDEF"):
        content = e.dxf.text
        h = e.dxf.height
        ocs = e.ocs()
        ins = ocs.to_wcs(_text_anchor(e))
        rot = ocs.to_wcs(Vec3.from_deg_angle(e.dxf.get("rotation", 0.0))).angle_deg
        halign, valign = e.dxf.get("halign", 0), e.dxf.get("valign", 0)
        if halign in (3, 5):  # aligned/fit: mostrado a partir do insert, à esquerda
            halign, valign = 0, 0
        flag = e.dxf.get("text_generation_flag", 0)
        mx, my = bool(flag & 2) ^ (ex.z < 0), bool(flag & 4)
        base.update(halign=halign, valign=valign)
        wf = e.dxf.get("width", 1.0)
        if abs(wf - 1.0) > 1e-6:
            base["wf"] = wf
    else:  # MTEXT
        content = e.plain_text()
        h = e.dxf.get("char_height", 2.5)
        rot = e.get_rotation()
        ins = e.dxf.insert
        mx, my = ex.z < 0, False
        base["attach"] = e.dxf.get("attachment_point", 1)
        if e.dxf.get("width", 0) > 0:  # largura do quadro: a tela quebra as linhas como o CAD
            base["mw"] = e.dxf.width
    if mx:
        base["mx"] = True
    if my:
        base["my"] = True
    if mx or my or not _plane_xy(e):
        base["editable"] = False
    base.update(insert=_xy(ins), text=content, height=h, rotation=_r(rot, 9))
    return base


# ---------------------------------------------------------------- geometria de exibição

def _flatten(e, ctx: _Ctx) -> list[list[list[float]]]:
    try:
        p = ezpath.make_path(e)
    except (TypeError, ValueError, AttributeError, NotImplementedError):
        return []
    polys = []
    for sub in p.sub_paths():
        pts = [_xy(v, ctx.nd) for v in sub.flattening(ctx.tol)]
        if len(pts) >= 2:
            polys.append(pts)
    return polys


def _snaps(e) -> dict:
    """Pontos de snap de entidades só-exibição: vértices, centros, quadrantes."""
    t = e.dxftype()
    try:
        if t == "LWPOLYLINE":
            return {"ends": [_xy(p) for p in e.vertices_in_wcs()]}
        if t == "POLYLINE" and e.is_2d_polyline:
            return {"ends": [_xy(v.dxf.location) for v in e.vertices]}
        if t == "CIRCLE":
            c, r = e.dxf.center, e.dxf.radius
            return {"centers": [_xy(c)], "ends": [[c.x + r, c.y], [c.x, c.y + r], [c.x - r, c.y], [c.x, c.y - r]]}
        if t == "ARC":
            return {"centers": [_xy(e.dxf.center)], "ends": [_xy(e.start_point), _xy(e.end_point)]}
        if t == "ELLIPSE":
            return {"centers": [_xy(e.dxf.center)]}
    except Exception:
        pass
    return {}


def _hatch(e, base: dict, ctx: _Ctx) -> list[dict]:
    boundary = _flatten(e, ctx)
    if e.dxf.get("solid_fill", 0):
        return [dict(base, type="POLY", src=e.dxftype(), polys=boundary, fill=True)] if boundary else []
    segs = []
    try:
        for a, b in hatching.hatch_entity(e):
            segs.append([_xy(a, ctx.nd), _xy(b, ctx.nd)])
            if len(segs) > MAX_HATCH_LINES:
                break
    except Exception:  # padrão denso/inválido: cai no preenchimento
        segs = [None] * (MAX_HATCH_LINES + 1)
    if len(segs) > MAX_HATCH_LINES:
        return [dict(base, type="POLY", src=e.dxftype(), polys=boundary, fill=True, tint=True)] if boundary else []
    if segs:
        return [dict(base, type="POLY", src=e.dxftype(), polys=segs, lt=None)]
    return []


def _editable_geom(e, base: dict) -> bool:
    """Preenche os campos editáveis de CIRCLE/ARC/LWPOLYLINE; False se não é editável em 2D."""
    t = e.dxftype()
    if not _plane_xy(e):
        return False
    if t == "CIRCLE":
        base.update(center=_xy(e.dxf.center), radius=e.dxf.radius)
    elif t == "ARC":
        base.update(center=_xy(e.dxf.center), radius=e.dxf.radius,
                    start_angle=e.dxf.start_angle, end_angle=e.dxf.end_angle)
    elif t == "LWPOLYLINE":
        base.update(points=[[_r(x), _r(y), _r(b, 9)] for x, y, b in e.get_points("xyb")], closed=e.closed)
    return True


def _walk(entities: Iterable[DXFGraphic], ctx: _Ctx, out: list, editable: bool,
          parent: dict | None, depth: int) -> None:
    for e in entities:
        try:
            _one(e, ctx, out, editable, parent, depth)
        except Exception:  # entidade problemática nunca derruba a abertura
            ctx.failed[e.dxftype()] += 1


def _one(e, ctx: _Ctx, out: list, editable: bool, parent: dict | None, depth: int) -> None:
    layers = ctx.layers
    t = e.dxftype()
    if t in NOT_DRAWN:
        if t not in SILENT:
            ctx.not_drawn[t] += 1
        return
    if e.dxf.get("invisible", 0):  # oculto (ex.: estado de visibilidade de bloco dinâmico): o CAD não mostra
        return
    layer = e.dxf.get("layer", "0")
    if parent and layer == "0":  # entidade de bloco no layer 0 herda o layer do INSERT
        layer = parent["layer"]
    color = _color(e, layer, layers, parent and parent["color"])
    handle = e.dxf.handle if depth == 0 else None
    base = {"type": t, "layer": layer, "color": color, "handle": handle,
            "editable": editable and t in EDITABLE}
    if parent:
        base["grp"] = parent["grp"]
    lt = _linetype(e, layer, layers, parent and parent.get("lt"))
    if lt:
        base["lt"] = lt
        lts = e.dxf.get("ltscale", 1.0)
        if lts != 1.0:
            base["lts"] = lts
    lw = _lineweight(e, layer, layers, parent and parent.get("lw"))
    if lw > 0:
        base["lw"] = lw
    if t == "LINE":
        base.update(start=_xy(e.dxf.start), end=_xy(e.dxf.end))
        out.append(base)
    elif t in ("TEXT", "MTEXT", "ATTRIB"):
        if t == "ATTRIB" and e.is_invisible:
            return
        if t == "ATTRIB":
            base.update(type="TEXT", editable=False, tag=e.dxf.tag)
        out.append(_text_dict(e, base))
    elif t == "POINT":
        base.update(p=_xy(e.dxf.location), editable=False)
        out.append(base)
    elif t in ("HATCH", "MPOLYGON"):
        out.extend(_hatch(e, dict(base, editable=False), ctx))
    elif t in VIRTUAL:
        if depth >= MAX_DEPTH:
            return
        me = {"layer": layer, "color": color, "lt": lt, "lw": lw,
              "grp": parent["grp"] if parent else e.dxf.handle}
        n0 = len(out)
        try:
            _walk(e.virtual_entities(), ctx, out, False, me, depth + 1)
        except Exception:  # bloco malformado não derruba a abertura
            ctx.failed[t] += 1
        if t == "INSERT":
            for a in e.attribs:
                _one(a, ctx, out, False, me, depth + 1)
            if depth == 0:  # ponto de inserção do bloco: snap e seleção
                out.append(dict(base, type="POINT", p=_xy(e.dxf.insert), editable=False, grp=e.dxf.handle,
                                hidden=True, block=e.dxf.name))
        elif depth == 0 and len(out) == n0:
            ctx.not_drawn[t] += 1
    else:
        if base["editable"] and _editable_geom(e, base):
            out.append(base)  # a tela calcula a geometria a partir dos parâmetros
            return
        polys = _flatten(e, ctx)
        if polys:
            base.update(type="POLY", src=t, polys=polys, editable=False)
            if t in FILLED:
                base["fill"] = True
            base.update(_snaps(e))
            out.append(base)
        else:
            ctx.not_drawn[t] += 1


# ---------------------------------------------------------------- layouts

def _sheet(layout) -> list[float] | None:
    """Retângulo da folha em unidades do papel (a partir do page setup do layout)."""
    d = layout.dxf_layout.dxf
    try:
        f = 25.4 if d.get("plot_paper_units", 1) == 0 else 1.0
        w, h = d.paper_width / f, d.paper_height / f
        if d.get("plot_rotation", 0) in (1, 3):
            w, h = h, w
        if w <= 0 or h <= 0:
            raise ValueError
        if d.get("plot_type", 0) == 4:  # plota por janela: a folha é a janela (caso do template Araxá)
            x1, y1 = d.get("plot_window_x1", 0), d.get("plot_window_y1", 0)
            x2, y2 = d.get("plot_window_x2", 0), d.get("plot_window_y2", 0)
            if x2 - x1 > 1e-6 and y2 - y1 > 1e-6:
                cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
                if abs((x2 - x1) - w) < 0.02 * w and abs((y2 - y1) - h) < 0.02 * h:
                    return [x1, y1, x2, y2]
                return [cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2]
        sx = d.get("left_margin", 0) / f + d.get("plot_origin_x_offset", 0) / f
        sy = d.get("bottom_margin", 0) / f + d.get("plot_origin_y_offset", 0) / f
        return [-sx, -sy, w - sx, h - sy]
    except Exception:
        lmin, lmax = layout.get_paper_limits()
        if lmax.x > lmin.x and lmax.y > lmin.y:
            return [lmin.x, lmin.y, lmax.x, lmax.y]
    return None


def _viewport(vp) -> dict | None:
    d = vp.dxf
    if d.width <= 0 or d.height <= 0 or abs(d.get("view_height", 0)) < 1e-12:
        return None
    m = vp.get_transformation_matrix()  # model -> papel (vista de topo)
    return {
        "handle": d.handle,
        "center": _xy(d.center),
        "width": d.width,
        "height": d.height,
        "scale": vp.get_scale(),
        "twist": d.get("view_twist_angle", 0.0),
        "m": [m[0, 0], m[0, 1], m[1, 0], m[1, 1], m[3, 0], m[3, 1]],
        "frozen": list(vp.frozen_layers),
        "layer": d.get("layer", "0"),
        "top_view": vp.is_top_view,
        "locked": bool(d.get("flags", 0) & 0x4000),  # "display locked": zoom/pan não mexem na escala
    }


LOGO_BLOCK = "LOGO_CLIENTE"  # espaço do logo do cliente no modelo padrão (moldura no layer Defpoints)


def _attr_visible(a) -> bool:
    return not a.is_invisible and not a.dxf.get("invisible", 0)


def _attr_value(a) -> str:
    if a.has_embedded_mtext_entity:
        return a.virtual_mtext_entity().plain_text(split=False)
    return a.dxf.text


def _fields(layout) -> list[dict]:
    """Atributos visíveis dos blocos do papel (carimbo, linhas de revisão, rótulos), para o painel Carimbo.

    kind "carimbo" = o bloco com mais atributos visíveis; os demais pelo nome do bloco, com `row` contando
    de cima para baixo (linha 0 da tabela de revisões é a de cima). kind+row+tag casa o campo entre as folhas.
    """
    ins = [e for e in layout.query("INSERT") if e.attribs and not e.dxf.get("invisible", 0)]
    if not ins:
        return []
    main = max(ins, key=lambda e: sum(1 for a in e.attribs if _attr_visible(a)))
    ins.sort(key=lambda e: (e is not main, e.dxf.name, -e.dxf.insert.y, e.dxf.insert.x))
    rows: Counter = Counter()
    out = []
    for e in ins:
        vis = [a for a in e.attribs if _attr_visible(a)]
        if not vis:
            continue
        kind = "carimbo" if e is main else e.dxf.name
        row = rows[kind]
        rows[kind] += 1
        for a in vis:
            out.append({"h": e.dxf.handle, "kind": kind, "row": row, "tag": a.dxf.tag,
                        "value": _attr_value(a), "multi": a.has_embedded_mtext_entity})
    return out


def _has_logo(layout) -> bool:
    return any(e.dxf.name == LOGO_BLOCK for e in layout.query("INSERT"))


def _layouts(doc: Drawing, ctx: _Ctx) -> list[dict]:
    out = []
    for name in doc.layouts.names_in_taborder():
        if name.lower() == "model":
            continue
        try:
            layout = doc.layouts.get(name)
            main = layout.main_viewport()
            vps = []
            for vp in layout.viewports():
                if vp is main or not vp.is_visible:
                    continue
                v = _viewport(vp)
                if v:
                    v["color"] = _color(vp, v["layer"], ctx.layers, None)
                    vps.append(v)
            ents: list[dict] = []
            _walk(layout, ctx, ents, True, None, 0)  # papel da folha: títulos, notas, linhas editáveis como no Model
            out.append({"name": name, "sheet": _sheet(layout), "viewports": vps, "entities": ents,
                        "fields": _fields(layout), "logo": _has_logo(layout)})
        except Exception:
            ctx.failed["LAYOUT"] += 1
    return out


def _type_table(doc: Drawing, ctx: _Ctx) -> list[dict]:
    """Contagem de tipos de entidade no model space e dentro de blocos."""
    msp = Counter(e.dxftype() for e in doc.modelspace())
    blk = Counter()
    for b in doc.blocks:
        if b.is_any_layout:
            continue
        blk.update(e.dxftype() for e in b)
    rows = []
    for t in sorted(set(msp) | set(blk)):
        rows.append({"type": t, "model": msp.get(t, 0), "blocks": blk.get(t, 0),
                     "drawn": (t not in NOT_DRAWN or t in SILENT) and t not in ctx.failed,
                     "failed": ctx.failed.get(t, 0)})
    return rows


VP_OFF = 0x20000  # flag "viewport desligado" (o status só vale para o layout que estava aberto)


def fix_viewport_status(doc: Drawing) -> int:
    """Layout que não estava aberto ao salvar vem do AutoCAD com status 0 e id 0 em todos os viewports;
    o ezdxf (e a plotagem) leem isso como "desligado" e a folha sai sem desenho. Renumera: o 1º viewport
    (a própria folha) fica 1, os outros 2, 3…; desligado de verdade (flag VP_OFF) fica 0. Devolve os layouts acertados."""
    n = 0
    for name in doc.layouts.names():
        if name.lower() == "model":
            continue
        vps = doc.layouts.get(name).viewports()
        if not vps or any(v.dxf.get("status", 0) > 0 for v in vps):
            continue
        k = 0
        for v in vps:
            k += 1
            v.dxf.id = k
            v.dxf.status = 0 if (k > 1 and v.dxf.get("flags", 0) & VP_OFF) else k
        n += 1
    return n


def to_json(doc: Drawing) -> dict[str, Any]:
    fix_viewport_status(doc)
    msp = doc.modelspace()
    layers = _layer_info(doc)
    ext_min = doc.header.get("$EXTMIN", (0, 0, 0))
    ext_max = doc.header.get("$EXTMAX", (100, 100, 0))
    try:
        diag = math.dist(ext_min[:2], ext_max[:2]) if ext_max[0] > ext_min[0] else 100.0
    except Exception:
        diag = 100.0
    tol = max(diag / 20000.0, 1e-6)
    ctx = _Ctx(doc, layers, tol)
    ents: list[dict] = []
    _walk(msp, ctx, ents, True, None, 0)
    layouts = _layouts(doc, ctx)
    return {
        "version": doc.dxfversion,
        "acad_release": doc.acad_release,
        "units": doc.units,
        "current_layer": doc.header.get("$CLAYER", "0"),
        "ltscale": doc.header.get("$LTSCALE", 1.0),
        "psltscale": doc.header.get("$PSLTSCALE", 1),
        "linetypes": _linetypes(doc),
        "layers": list(layers.values()),
        "entities": ents,
        "layouts": layouts,
        "types": _type_table(doc, ctx),
        "blocks": sum(1 for b in doc.blocks if not b.is_any_layout),
        "failed": dict(ctx.failed),
        "aci": [_rgb_hex(colors.aci2rgb(i)) if i else "#000000" for i in range(256)],
    }


# ---------------------------------------------------------------- validação das edições

class ChangeError(ValueError):
    """Pedido de edição inválido: nada foi aplicado."""


def _num(v, what: str) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        raise ChangeError(f"{what}: número inválido ({v!r})")
    return float(v)


def _pt(v, what: str) -> tuple[float, float]:
    if not isinstance(v, (list, tuple)) or len(v) < 2:
        raise ChangeError(f"{what}: ponto inválido ({v!r})")
    return _num(v[0], what), _num(v[1], what)


def _check_fields(t: str, d: dict, what: str, partial: bool) -> None:
    """Confere tipos dos campos de LINE/TEXT/…; partial=True aceita campos ausentes (update)."""
    req = {"LINE": {"start": "pt", "end": "pt"},
           "TEXT": {"insert": "pt", "height": "pos", "text": "str"},
           "MTEXT": {"insert": "pt", "height": "pos", "text": "str"},
           "CIRCLE": {"center": "pt", "radius": "pos"},
           "ARC": {"center": "pt", "radius": "pos", "start_angle": "num", "end_angle": "num"},
           "LWPOLYLINE": {"points": "pts"},
           "DIMENSION": {"p1": "pt", "p2": "pt", "base": "pt"}}[t]
    for k, kind in req.items():
        if k not in d:
            if partial:
                continue
            raise ChangeError(f"{what}: falta o campo {k}")
        v = d[k]
        if kind == "pt":
            _pt(v, f"{what}.{k}")
        elif kind == "num":
            _num(v, f"{what}.{k}")
        elif kind == "pos":
            if _num(v, f"{what}.{k}") <= 0:
                raise ChangeError(f"{what}.{k}: deve ser maior que zero")
        elif kind == "str":
            if not isinstance(v, str) or not v.strip():
                raise ChangeError(f"{what}.{k}: texto vazio")
        elif kind == "pts":
            if not isinstance(v, list) or len(v) < 2:
                raise ChangeError(f"{what}.{k}: polilinha precisa de 2 vértices")
            for i, p in enumerate(v):
                _pt(p, f"{what}.{k}[{i}]")
                if len(p) > 2:
                    _num(p[2], f"{what}.{k}[{i}].bulge")
    for k in ("rotation", "radius"):
        if k in d and k not in req:
            _num(d[k], f"{what}.{k}")
    if "rotation" in d:
        _num(d["rotation"], f"{what}.rotation")
    for k in ("halign", "valign", "attach"):
        if d.get(k) is not None and (isinstance(d[k], bool) or not isinstance(d[k], int)):
            raise ChangeError(f"{what}.{k}: inteiro inválido ({d[k]!r})")


def _matrix(m, what: str) -> Matrix44:
    if not isinstance(m, (list, tuple)) or len(m) != 6:
        raise ChangeError(f"{what}: matriz deve ter 6 números")
    a, b, c, d, e, f = (_num(v, what) for v in m)
    if abs(a * d - b * c) < 1e-15:
        raise ChangeError(f"{what}: matriz degenerada")
    return Matrix44([a, b, 0, 0, c, d, 0, 0, 0, 0, 1, 0, e, f, 0, 1])


def _origin(name: str, sheets) -> str:
    """Layout novo da mesma gravação → layout original de onde é cópia (segue cópia de cópia)."""
    origin = {op["name"].strip().lower(): op["from"] for op in sheets if isinstance(op, dict) and isinstance(op.get("name"), str)}
    seen = set()
    while name.strip().lower() in origin and name.strip().lower() not in seen:
        seen.add(name.strip().lower())
        name = origin[name.strip().lower()]
    return name


def _in_space(doc: Drawing, layout, h) -> DXFGraphic | None:
    """Entidade `h` do Model (layout None) ou do papel do layout dado."""
    if layout is None:
        return _in_msp(doc, h)
    if not isinstance(h, str) or not isinstance(layout, str):
        return None
    try:
        L = doc.layouts.get(layout.strip())
    except Exception:
        return None
    e = doc.entitydb.get(h)
    if e is None or not e.is_alive or L.is_modelspace or e.dxf.get("owner") != L.layout_key:
        return None
    return e


def _space(doc: Drawing, layout):
    return doc.modelspace() if layout is None else doc.paperspace(layout.strip())


def _in_msp(doc: Drawing, h) -> DXFGraphic | None:
    if not isinstance(h, str):
        return None
    e = doc.entitydb.get(h)
    if e is None or not e.is_alive or e.dxf.get("owner") != doc.modelspace().layout_key:
        return None
    return e


# ---------------------------------------------------------------- layouts novos (duplicar)

LAYOUT_BAD = set('<>/\\":;?*|,=`')
MAX_NEW_LAYOUTS = 50  # por gravação: trava contra clique repetido / pedido malformado
_LAYOUT_SKIP = {"handle", "owner", "name", "block_record_handle", "taborder", "viewport_handle"}


def check_layout_name(name, taken: Iterable[str]) -> str:
    """Nome de layout aceito pelo AutoCAD e ainda não usado (sem diferenciar maiúsculas); devolve limpo."""
    if not isinstance(name, str) or not name.strip():
        raise ChangeError("nome do layout vazio")
    name = name.strip()
    if len(name) > 255:
        raise ChangeError("nome do layout com mais de 255 caracteres")
    bad = sorted(set(name) & LAYOUT_BAD)
    if bad:
        raise ChangeError(f"nome do layout com caractere proibido: {' '.join(bad)}")
    if name.lower() == "model" or name.lower() in {t.lower() for t in taken}:
        raise ChangeError(f"já existe um layout chamado {name!r}")
    return name


def _validate_sheets(doc: Drawing, sheets, dels=()) -> None:
    if not isinstance(sheets, list):
        raise ChangeError("sheets: formato inválido")
    if len(sheets) > MAX_NEW_LAYOUTS:
        raise ChangeError(f"no máximo {MAX_NEW_LAYOUTS} layouts novos por gravação")
    names = [n for n in doc.layouts.names() if n.lower() != "model"]  # origens possíveis (inclui as excluídas)
    taken = [n for n in names if n not in dels]  # nome de layout excluído pode ser reusado
    for i, op in enumerate(sheets):
        if not isinstance(op, dict):
            raise ChangeError(f"layout novo {i}: formato inválido")
        src = op.get("from")
        if not isinstance(src, str) or src.lower() == "model" or src not in names:
            raise ChangeError(f"layout novo {i}: layout de origem inexistente ({src!r})")
        new = check_layout_name(op.get("name"), taken)
        names.append(new)
        taken.append(new)


def _validate_deletes(doc: Drawing, dels, sheets) -> None:
    if not isinstance(dels, list) or not all(isinstance(n, str) for n in dels):
        raise ChangeError("exclusão de layout: formato inválido")
    names = [n for n in doc.layouts.names() if n.lower() != "model"]
    for n in dels:
        if n.lower() == "model" or n not in names:
            raise ChangeError(f"exclusão de layout: {n!r} não existe")
    if len(set(dels)) != len(dels):
        raise ChangeError("exclusão de layout repetida")
    if len(names) - len(dels) + len(sheets) < 1:
        raise ChangeError("o arquivo precisa ficar com pelo menos um layout")


def duplicate_layout(doc: Drawing, src: str, name: str) -> tuple[int, dict[str, str]]:
    """Cópia do layout `src` (folha, plotagem, carimbo, viewports) com o nome `name`, no fim das abas.

    Devolve (entidades do papel que não puderam ser copiadas — 0 no template Araxá, handle original → handle da cópia).
    """
    from ezdxf.entities import factory
    from ezdxf.lldxf.tags import Tags

    s = doc.layouts.get(src)
    new = doc.layouts.new(name)
    dst = new.dxf_layout.dxf
    for k, v in s.dxf_layout.dxf.all_existing_dxf_attribs().items():
        if k not in _LAYOUT_SKIP:
            dst.set(k, v)  # page setup: impressora, folha, janela, escala, estilo de plotagem
    failed, hmap = 0, {}
    for e in s:
        try:
            if e.dxftype() == "OLE2FRAME":  # logos colados (o ezdxf não copia: refaz com os mesmos dados)
                a = {k: v for k, v in e.dxf.all_existing_dxf_attribs().items() if k not in ("handle", "owner")}
                c = factory.new("OLE2FRAME", dxfattribs=a)
                c.acdb_ole2frame = Tags(e.acdb_ole2frame or [])
            else:
                c = e.copy()
            new.add_entity(c)
            hmap[e.dxf.handle] = c.dxf.handle
        except Exception:
            failed += 1
    return failed, hmap


def _origin(layout: str, sheets) -> str:
    """Layout criado na mesma gravação → layout de origem (a tela usa os handles do original)."""
    origin = {op["name"].strip().lower(): op["from"] for op in sheets}
    seen = set()
    while layout.strip().lower() in origin and layout not in seen:
        seen.add(layout)
        layout = origin[layout.strip().lower()]
    return layout


def _map_handle(layout: str, h: str, hmaps: dict) -> str:
    """Handle do original → handle na cópia (segue cópia de cópia)."""
    chain = []
    while layout.strip().lower() in hmaps:
        src, hm = hmaps[layout.strip().lower()]
        chain.append(hm)
        layout = src
    for hm in reversed(chain):
        h = hm.get(h, h)
    return h


def _insert_in(doc: Drawing, layout_name: str, h: str):
    try:
        L = doc.layouts.get(layout_name)
    except Exception:
        return None
    if L.is_modelspace:
        return None
    return next((e for e in L.query("INSERT") if e.dxf.handle == h), None)


MAX_ATTR = 5000


def _validate_attribs(doc: Drawing, attribs, sheets) -> None:
    if not isinstance(attribs, list):
        raise ChangeError("attribs: formato inválido")
    for i, d in enumerate(attribs):
        what = f"campo {i}"
        if not isinstance(d, dict) or not all(isinstance(d.get(k), str) for k in ("layout", "h", "tag", "value")):
            raise ChangeError(f"{what}: formato inválido")
        if len(d["value"]) > MAX_ATTR or any(ord(c) < 32 and c != "\n" for c in d["value"]):
            raise ChangeError(f"{what} ({d['tag']}): texto longo demais ou com caractere de controle")
        ins = _insert_in(doc, _origin(d["layout"], sheets), d["h"])
        if ins is None or not any(a.dxf.tag == d["tag"] for a in ins.attribs):
            raise ChangeError(f"{what}: atributo {d['tag']!r} não encontrado no layout {d['layout']!r}")


def set_attrib(a, value: str) -> None:
    """Troca o valor de um ATTRIB, inclusive o de várias linhas (MTEXT embutido)."""
    if a.has_embedded_mtext_entity:
        mt = a.virtual_mtext_entity()
        mt.text = value.replace("\n", "\\P")
        a.embed_mtext(mt)
        a.dxf.text = value.replace("\n", " ")
    else:
        a.dxf.text = value.replace("\n", " ")


MAX_LOGO_RECTS = 60000


def _logo_frame(doc: Drawing, block: str = LOGO_BLOCK):
    """Moldura (LWPOLYLINE no Defpoints) do bloco do logo: define a área do logo."""
    if block not in doc.blocks:
        return None, None
    blk = doc.blocks.get(block)
    fr = next((e for e in blk if e.dxftype() == "LWPOLYLINE" and e.dxf.layer.lower() == "defpoints"), None)
    return blk, fr


def _validate_logo(doc: Drawing, logo) -> None:
    if logo is None:
        return
    blk, fr = _logo_frame(doc)
    if fr is None:
        raise ChangeError("este desenho não tem o espaço do logo (bloco LOGO_CLIENTE): use o modelo padrão")
    if not isinstance(logo, dict):
        raise ChangeError("logo: formato inválido")
    w, h, rects = logo.get("w"), logo.get("h"), logo.get("rects")
    if not (isinstance(w, int) and isinstance(h, int) and 0 < w <= 2000 and 0 < h <= 2000):
        raise ChangeError("logo: tamanho inválido")
    if not isinstance(rects, list) or not 0 < len(rects) <= MAX_LOGO_RECTS:
        raise ChangeError("logo: imagem vazia ou detalhada demais")
    for r in rects:
        if not (isinstance(r, list) and len(r) == 5 and all(isinstance(v, int) and not isinstance(v, bool) for v in r)):
            raise ChangeError("logo: retângulo inválido")
        c, x, y, rw, rh = r
        if not (0 <= c <= 0xFFFFFF and 0 <= x and 0 <= y and rw > 0 and rh > 0 and x + rw <= w and y + rh <= h):
            raise ChangeError("logo: retângulo fora da imagem")


def set_logo(doc: Drawing, logo: dict, block: str = LOGO_BLOCK) -> int:
    """Redefine o bloco LOGO_CLIENTE: a imagem vira hachuras sólidas (uma por cor), centrada na moldura.

    Fica dentro do arquivo (sem imagem externa) e troca em todas as folhas de uma vez.
    """
    from ezdxf import colors as zcolors

    blk, fr = _logo_frame(doc, block)
    pts = [Vec2(p[:2]) for p in fr.get_points()]
    x0, y0 = min(p.x for p in pts), min(p.y for p in pts)
    fw, fh = max(p.x for p in pts) - x0, max(p.y for p in pts) - y0
    for e in [e for e in blk if e is not fr]:
        blk.delete_entity(e)
    w, h = logo["w"], logo["h"]
    k = 0.92 * min(fw / w, fh / h)  # pequena folga dentro da moldura
    ox, oy = x0 + (fw - k * w) / 2, y0 + (fh - k * h) / 2
    by_color: dict[int, list] = {}
    for c, x, y, rw, rh in logo["rects"]:
        by_color.setdefault(c, []).append((x, y, rw, rh))
    n = 0
    for c, rs in by_color.items():
        for i in range(0, len(rs), 3000):  # hachura com milhares de contornos: divide em partes
            hatch = blk.add_hatch(dxfattribs={"layer": "0"})
            hatch.set_solid_fill(color=7, rgb=zcolors.int2rgb(c))
            for x, y, rw, rh in rs[i:i + 3000]:
                ax, ay = ox + k * x, oy + k * (h - y - rh)  # imagem: y para baixo
                hatch.paths.add_polyline_path([(ax, ay), (ax + k * rw, ay), (ax + k * rw, ay + k * rh), (ax, ay + k * rh)],
                                              is_closed=True)
            n += 1
    return n


def import_model(doc: Drawing, src: Drawing) -> int:
    """Copia o model de `src` para `doc` (com blocos, layers, estilos). Nomes que já existem ficam os do destino."""
    from ezdxf import xref

    before = len(doc.modelspace())
    xref.load_modelspace(src, doc)
    return len(doc.modelspace()) - before


def _vp_in(doc: Drawing, layout_name: str, h: str):
    try:
        L = doc.layouts.get(layout_name)
    except Exception:
        return None
    if L.is_modelspace:
        return None
    return next((v for v in L.viewports() if v.dxf.handle == h), None)


def _validate_views(doc: Drawing, views, sheets) -> None:
    """Reenquadramento de viewport (centro no model + altura da vista). Layout novo: handle do original."""
    if not isinstance(views, list):
        raise ChangeError("views: formato inválido")
    origin = {op["name"].strip().lower(): op["from"] for op in sheets}
    for i, v in enumerate(views):
        what = f"viewport {i}"
        if not isinstance(v, dict) or not isinstance(v.get("layout"), str) or not isinstance(v.get("h"), str):
            raise ChangeError(f"{what}: formato inválido")
        lay = v["layout"]
        while lay.strip().lower() in origin:  # layout criado nesta gravação: o viewport é do original
            lay = origin[lay.strip().lower()]
        vp = _vp_in(doc, lay, v["h"])
        if vp is None:
            raise ChangeError(f"{what}: viewport {v['h']!r} não está no layout {v['layout']!r}")
        if abs(vp.dxf.get("view_twist_angle", 0.0)) > 1e-9 or not vp.is_top_view:
            raise ChangeError(f"{what}: viewport girado ou em 3D: o enquadramento não é gravado pelo CADX")
        c, hgt = v.get("center"), v.get("height")
        if not (isinstance(c, list) and len(c) == 2 and all(_finite(x) for x in c)):
            raise ChangeError(f"{what}: centro inválido")
        if not (_finite(hgt) and 1e-9 < hgt < 1e12):
            raise ChangeError(f"{what}: altura da vista inválida")


MAX_NEW_VIEWPORTS = 50


def _validate_new_viewports(doc: Drawing, vps, sheets, dels) -> None:
    """Viewport novo desenhado na folha: retângulo no papel + vista de topo (centro no model, altura)."""
    if not isinstance(vps, list):
        raise ChangeError("viewports: formato inválido")
    if len(vps) > MAX_NEW_VIEWPORTS:
        raise ChangeError(f"viewports: no máximo {MAX_NEW_VIEWPORTS} novos por gravação")
    names = {n.lower() for n in doc.layouts.names() if n.lower() != "model"} - {d.lower() for d in dels}
    names |= {op["name"].strip().lower() for op in sheets}
    for i, v in enumerate(vps):
        what = f"viewport novo {i}"
        if not isinstance(v, dict) or not isinstance(v.get("layout"), str):
            raise ChangeError(f"{what}: formato inválido")
        if v["layout"].strip().lower() not in names:
            raise ChangeError(f"{what}: layout {v['layout']!r} não existe")
        for k in ("center", "view_center"):
            c = v.get(k)
            if not (isinstance(c, list) and len(c) == 2 and all(_finite(x) for x in c)):
                raise ChangeError(f"{what}: {k} inválido")
        for k in ("width", "height", "view_height"):
            if not (_finite(v.get(k)) and 1e-6 < v[k] < 1e12):
                raise ChangeError(f"{what}: {k} inválido")
        if v.get("layer") is not None and not (isinstance(v["layer"], str) and v["layer"] in doc.layers):
            raise ChangeError(f"{what}: layer {v.get('layer')!r} não existe")


def _validate_vp_deletes(doc: Drawing, dels, sheets) -> None:
    """Viewports apagados da folha: [{"layout", "h"}]. Layout novo da mesma gravação: handle do original."""
    if not isinstance(dels, list):
        raise ChangeError("vpdeletes: formato inválido")
    origin = {op["name"].strip().lower(): op["from"] for op in sheets}
    for i, v in enumerate(dels):
        if not isinstance(v, dict) or not isinstance(v.get("layout"), str) or not isinstance(v.get("h"), str):
            raise ChangeError(f"viewport apagado {i}: formato inválido")
        lay = v["layout"]
        while lay.strip().lower() in origin:
            lay = origin[lay.strip().lower()]
        vp = _vp_in(doc, lay, v["h"])
        if vp is None:
            raise ChangeError(f"viewport apagado {i}: viewport {v['h']!r} não está no layout {v['layout']!r}")
        if vp is doc.layouts.get(lay).main_viewport():
            raise ChangeError(f"viewport apagado {i}: é a janela do próprio papel, não pode ser apagada")


def add_viewport(layout, v: dict):
    """Cria o viewport (travado, como os do template)."""
    vp = layout.add_viewport(center=tuple(v["center"]), size=(v["width"], v["height"]),
                             view_center_point=tuple(v["view_center"]), view_height=v["view_height"])
    if v.get("layer"):
        vp.dxf.layer = v["layer"]
    vp.dxf.flags = vp.dxf.get("flags", 0) | 0x4000
    return vp


def _finite(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def set_viewport_view(vp, center, height) -> None:
    """Centro (WCS, vista de topo) e altura da vista; o viewport fica travado, como no template."""
    t = vp.dxf.get("view_target_point", Vec3())
    vp.dxf.view_center_point = Vec3(float(center[0]) - t.x, float(center[1]) - t.y, 0)
    vp.dxf.view_height = float(height)
    vp.dxf.flags = vp.dxf.get("flags", 0) | 0x4000


def validate(doc: Drawing, changes: dict) -> None:
    """Confere o pedido inteiro antes de aplicar qualquer coisa; levanta ChangeError."""
    _validate_deletes(doc, changes.get("deletes") or [], changes.get("sheets") or [])
    _validate_sheets(doc, changes.get("sheets") or [], changes.get("deletes") or [])
    _validate_views(doc, changes.get("views") or [], changes.get("sheets") or [])
    _validate_new_viewports(doc, changes.get("viewports") or [], changes.get("sheets") or [], changes.get("deletes") or [])
    _validate_vp_deletes(doc, changes.get("vpdeletes") or [], changes.get("sheets") or [])
    _validate_attribs(doc, changes.get("attribs") or [], changes.get("sheets") or [])
    _validate_logo(doc, changes.get("logo"))
    layer_names = {l.dxf.name for l in doc.layers}
    for i, ly in enumerate(changes.get("layers") or []):
        name = ly.get("name") if isinstance(ly, dict) else None
        if not isinstance(name, str) or not LAYER_NAME.match(name):
            raise ChangeError(f"layer novo {i}: nome inválido ({name!r})")
        c = ly.get("color", 7)
        if isinstance(c, bool) or not isinstance(c, int) or not 1 <= c <= 255:
            raise ChangeError(f"layer {name}: cor ACI deve ser 1–255")
        layer_names.add(name)
    sheets, dels = changes.get("sheets") or [], changes.get("deletes") or []
    names = {n.lower() for n in doc.layouts.names() if n.lower() != "model"}
    names |= {op["name"].strip().lower() for op in sheets if isinstance(op, dict) and isinstance(op.get("name"), str)}
    names -= {n.strip().lower() for n in dels if isinstance(n, str)}

    def lay(d, what):
        """layout do item (None = Model); a folha tem de existir nesta gravação."""
        L = d.get("layout") if isinstance(d, dict) else None
        if L is None:
            return None
        if not isinstance(L, str) or L.strip().lower() not in names:
            raise ChangeError(f"{what}: layout inexistente {L!r}")
        return _origin(L, sheets)

    for i, d in enumerate(changes.get("update") or []):
        what = f"update {i}"
        if not isinstance(d, dict):
            raise ChangeError(f"{what}: formato inválido")
        e = _in_space(doc, lay(d, what), d.get("handle"))
        if e is None or e.dxftype() not in EDITABLE:
            continue  # não editável ou fora do model space: ignorado (relatado em skipped)
        _check_fields(e.dxftype(), d, f"{what} ({d.get('handle')})", partial=True)
        if "layer" in d and d["layer"] not in layer_names:
            raise ChangeError(f"{what}: layer inexistente {d['layer']!r}")
    for i, d in enumerate(changes.get("add") or []):
        what = f"add {i}"
        if not isinstance(d, dict) or d.get("type") not in ADDABLE:
            raise ChangeError(f"{what}: tipo não suportado ({d.get('type') if isinstance(d, dict) else d!r})")
        lay(d, what)
        _check_fields(d["type"], d, what, partial=False)
        if d.get("layer", "0") not in layer_names:
            raise ChangeError(f"{what}: layer inexistente {d.get('layer')!r}")
    for h in changes.get("delete") or []:
        if isinstance(h, dict):
            lay(h, "delete")
            h = h.get("h")
        if not isinstance(h, str):
            raise ChangeError(f"delete: handle inválido ({h!r})")
    ids = set()
    for i, op in enumerate(changes.get("ops") or []):
        what = f"op {i}"
        if not isinstance(op, dict) or op.get("op") not in ("xform", "copy", "del", "layer"):
            raise ChangeError(f"{what}: operação inválida")
        h, L = op.get("h"), lay(op, what)
        if not (isinstance(h, str) and (h in ids or _in_space(doc, L, h) is not None)):
            raise ChangeError(f"{what}: entidade {h!r} não está {'no model space' if L is None else 'no layout ' + repr(op['layout'])}")
        if op["op"] in ("xform", "copy"):
            _matrix(op.get("m"), what)
        if op["op"] == "layer" and op.get("layer") not in layer_names:
            raise ChangeError(f"{what}: layer inexistente {op.get('layer')!r}")
        if op["op"] == "copy":
            nid = op.get("id")
            if not isinstance(nid, str) or not nid.startswith("new-") or nid in ids:
                raise ChangeError(f"{what}: id da cópia inválido ({nid!r})")
            ids.add(nid)


# ---------------------------------------------------------------- aplicação

def _close(a, b, tol=1e-9) -> bool:
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)), abs(float(b)))


def _moved(old: Vec3, new) -> Vec3 | None:
    """Novo ponto mantendo o Z antigo; None se XY não mudou."""
    if _close(old.x, new[0]) and _close(old.y, new[1]):
        return None
    return Vec3(float(new[0]), float(new[1]), old.z)


def _apply_props(e: DXFGraphic, d: dict) -> None:
    t = e.dxftype()
    dx = e.dxf
    if "layer" in d and d["layer"] != dx.layer:
        dx.layer = d["layer"]
    if t == "LINE":
        for k in ("start", "end"):
            if k in d and (p := _moved(Vec3(dx.get(k)), d[k])) is not None:
                setattr(dx, k, p)
    elif t == "TEXT":
        if "text" in d and d["text"] != dx.text:
            dx.text = d["text"]
        if "height" in d and not _close(d["height"], dx.height):
            dx.height = float(d["height"])
        if "rotation" in d and not _close(d["rotation"], dx.get("rotation", 0.0)):
            dx.rotation = float(d["rotation"])
        if "insert" in d:
            anchor = _text_anchor(e)
            if _moved(anchor, d["insert"]) is not None:  # desloca os dois pontos juntos (qualquer alinhamento)
                delta = Vec3(d["insert"][0] - anchor.x, d["insert"][1] - anchor.y, 0)
                dx.insert = Vec3(dx.insert) + delta
                if dx.hasattr("align_point"):
                    dx.align_point = Vec3(dx.align_point) + delta
    elif t == "MTEXT":
        if "text" in d and d["text"] != e.plain_text():  # só regrava o conteúdo se o texto mudou
            e.text = d["text"].replace("\n", "\\P")
        if "height" in d and not _close(d["height"], dx.get("char_height", 2.5)):
            dx.char_height = float(d["height"])
        if "rotation" in d and not _close(d["rotation"], e.get_rotation()):
            e.set_rotation(float(d["rotation"]))
        if "insert" in d and (p := _moved(Vec3(dx.insert), d["insert"])) is not None:
            dx.insert = p
    elif t in ("CIRCLE", "ARC"):
        if "center" in d and (p := _moved(Vec3(dx.center), d["center"])) is not None:
            dx.center = p
        if "radius" in d and not _close(d["radius"], dx.radius):
            dx.radius = float(d["radius"])
        if t == "ARC":
            for k in ("start_angle", "end_angle"):
                if k in d and not _close(d[k], dx.get(k)):
                    setattr(dx, k, float(d[k]))
    elif t == "LWPOLYLINE":
        if "points" in d:
            old = e.get_points("xyseb")
            new = d["points"]
            same = len(old) == len(new) and all(
                _close(o[0], n[0]) and _close(o[1], n[1]) and _close(o[4], n[2] if len(n) > 2 else 0)
                for o, n in zip(old, new))
            if not same:  # mantém larguras dos vértices quando a contagem não muda
                pts = []
                for i, n in enumerate(new):
                    s, w = (old[i][2], old[i][3]) if len(old) == len(new) else (0, 0)
                    pts.append((n[0], n[1], s, w, n[2] if len(n) > 2 else 0))
                e.set_points(pts, format="xyseb")
        if "closed" in d and bool(d["closed"]) != e.closed:
            e.closed = bool(d["closed"])


def _add(doc: Drawing, d: dict, msp=None):
    msp = doc.modelspace() if msp is None else msp
    t = d["type"]
    attribs = {"layer": d.get("layer", "0")}
    if t == "LINE":
        return msp.add_line(d["start"], d["end"], dxfattribs=attribs)
    if t == "TEXT":
        ins = Vec3(*d["insert"][:2], 0)
        attribs.update(height=float(d["height"]), rotation=float(d.get("rotation", 0)), insert=ins)
        halign, valign = int(d.get("halign") or 0), int(d.get("valign") or 0)
        if halign in (1, 2, 4) or valign in (1, 2, 3):  # cópia de texto alinhado: mesmo ponto de alinhamento
            attribs.update(halign=halign if halign in (1, 2, 4) else 0,
                           valign=valign if valign in (1, 2, 3) else 0, align_point=ins)
        return msp.add_text(d["text"], dxfattribs=attribs)
    if t == "MTEXT":
        attach = int(d.get("attach") or 1)
        attribs.update(char_height=float(d["height"]), insert=Vec3(*d["insert"][:2], 0),
                       attachment_point=attach if 1 <= attach <= 9 else 1)
        m = msp.add_mtext(d["text"].replace("\n", "\\P"), dxfattribs=attribs)
        if d.get("rotation"):
            m.set_rotation(float(d["rotation"]))
        return m
    if t == "CIRCLE":
        return msp.add_circle(d["center"][:2], float(d["radius"]), dxfattribs=attribs)
    if t == "ARC":
        return msp.add_arc(d["center"][:2], float(d["radius"]), float(d["start_angle"]), float(d["end_angle"]),
                           dxfattribs=attribs)
    if t == "LWPOLYLINE":
        pts = [(p[0], p[1], p[2] if len(p) > 2 else 0) for p in d["points"]]
        return msp.add_lwpolyline(pts, format="xyb", close=bool(d.get("closed")), dxfattribs=attribs)
    if t == "DIMENSION":
        p1, p2, base = d["p1"][:2], d["p2"][:2], d["base"][:2]
        if d.get("kind") == "aligned":
            v = Vec3(*p2, 0) - Vec3(*p1, 0)
            n = Vec3(-v.y, v.x, 0).normalize() if v.magnitude > 0 else Vec3(0, 1, 0)
            dist = (Vec3(*base, 0) - Vec3(*p1, 0)).dot(n)
            dim = msp.add_aligned_dim(p1=p1, p2=p2, distance=dist, dxfattribs=attribs)
        else:
            angle = float(d.get("angle", 0))
            dim = msp.add_linear_dim(base=base, p1=p1, p2=p2, angle=angle, dxfattribs=attribs)
        dim.render()
        return dim.dimension
    raise ChangeError(f"tipo não suportado: {t}")


def apply_changes(doc: Drawing, changes: dict) -> dict:
    """changes = {"sheets": [{"from", "name"}], "layers": [...], "update": [...], "delete": [handle],
    "add": [...], "ops": [...], "views": [{"layout", "h", "center", "height"}]}.
    sheets = layouts novos, sempre cópia de um existente (mantém o padrão); views = reenquadrar viewport.

    Valida tudo antes; ChangeError = nada aplicado.
    """
    validate(doc, changes)
    msp = doc.modelspace()
    stats = {"update": 0, "delete": 0, "add": 0, "ops": 0, "layers": 0, "sheets": 0, "skipped": []}
    stats["views"] = 0
    doomed = {}
    for i, n in enumerate(changes.get("deletes") or []):  # libera o nome; o layout ainda pode ser origem de cópia
        tmp = f"__cadx_excluir_{i}"
        doc.layouts.rename(n, tmp)
        doomed[n] = tmp
    hmaps: dict[str, tuple[str, dict]] = {}  # layout novo -> (origem, handles originais -> da cópia)
    for op in changes.get("sheets") or []:
        name = op["name"].strip()
        bad, hmap = duplicate_layout(doc, doomed.get(op["from"], op["from"]), name)
        hmaps[name.lower()] = (op["from"], hmap)
        stats["sheets"] += 1
        if bad:
            stats["skipped"].append(f"layout {name}: {bad} objeto(s) do papel não copiado(s)")
    for v in changes.get("views") or []:
        vp = _vp_in(doc, v["layout"].strip(), _map_handle(v["layout"], v["h"], hmaps))
        if vp is None:
            stats["skipped"].append(f"viewport {v['h']} em {v['layout']}")
            continue
        set_viewport_view(vp, v["center"], v["height"])
        stats["views"] += 1
    stats["viewports"] = 0
    for v in changes.get("viewports") or []:
        add_viewport(doc.paperspace(v["layout"].strip()), v)
        stats["viewports"] += 1
    stats["vpdeletes"] = 0
    for v in changes.get("vpdeletes") or []:
        vp = _vp_in(doc, v["layout"].strip(), _map_handle(v["layout"], v["h"], hmaps))
        if vp is None:
            stats["skipped"].append(f"viewport {v['h']} em {v['layout']}")
            continue
        doc.paperspace(v["layout"].strip()).delete_entity(vp)
        stats["vpdeletes"] += 1
    stats["attribs"] = 0
    for d in changes.get("attribs") or []:
        ins = _insert_in(doc, d["layout"].strip(), _map_handle(d["layout"], d["h"], hmaps))
        a = ins and next((a for a in ins.attribs if a.dxf.tag == d["tag"]), None)
        if a is None:
            stats["skipped"].append(f"campo {d['tag']} em {d['layout']}")
            continue
        set_attrib(a, d["value"])
        stats["attribs"] += 1
    if changes.get("logo"):
        set_logo(doc, changes["logo"])
        stats["logo"] = 1
    for tmp in doomed.values():
        doc.layouts.delete(tmp)
    stats["deletes"] = len(doomed)
    for ly in changes.get("layers") or []:
        if ly["name"] not in doc.layers:
            doc.layers.add(ly["name"], color=ly.get("color", 7))
            stats["layers"] += 1
    def find(d, h):  # entidade no Model ou no papel (layout novo: handle do original → da cópia)
        L = d.get("layout") if isinstance(d, dict) else None
        return _in_space(doc, L, h if L is None else _map_handle(L, h, hmaps))

    for d in changes.get("update") or []:
        e = find(d, d.get("handle"))
        if e is None or e.dxftype() not in EDITABLE:
            stats["skipped"].append(d.get("handle"))
            continue
        _apply_props(e, d)
        stats["update"] += 1
    for h in changes.get("delete") or []:
        d = h if isinstance(h, dict) else {}
        h = d.get("h", h)
        e = find(d, h)
        if e is None:
            stats["skipped"].append(h)
            continue
        _space(doc, d.get("layout")).delete_entity(e)
        stats["delete"] += 1
    for d in changes.get("add") or []:
        _add(doc, d, _space(doc, d.get("layout")))
        stats["add"] += 1
    made: dict[str, DXFGraphic] = {}
    for op in changes.get("ops") or []:
        e = made.get(op["h"]) or find(op, op["h"])
        if e is None or not e.is_alive:
            stats["skipped"].append(op["h"])
            continue
        sp = _space(doc, op.get("layout"))
        try:
            if op["op"] == "del":
                sp.delete_entity(e)
            elif op["op"] == "layer":
                e.dxf.layer = op["layer"]
            elif op["op"] == "xform":
                e.transform(_matrix(op["m"], "op"))
            else:  # copy
                c = e.copy()
                sp.add_entity(c)
                c.transform(_matrix(op["m"], "op"))
                made[op["id"]] = c
            stats["ops"] += 1
        except Exception as exc:  # tipo que não aceita a transformação (ex.: escala não uniforme)
            stats["skipped"].append(f"{op['h']}:{e.dxftype()}:{exc.__class__.__name__}")
    return stats


# ---------------------------------------------------------------- extração (CSV)

def extract_rows(doc: Drawing, kind: str) -> tuple[list[str], list[list]]:
    """Tabelas para CSV: attribs (uma linha por bloco, uma coluna por tag), blocks, texts, layers."""
    msp = doc.modelspace()
    if kind == "attribs":
        rows, tags = [], []
        for ins in msp.query("INSERT"):
            vals = {a.dxf.tag: a.dxf.text for a in ins.attribs}
            if not vals:
                continue
            for t in vals:
                if t not in tags:
                    tags.append(t)
            rows.append((ins, vals))
        head = ["bloco", "handle", "layer", "x", "y"] + tags
        return head, [[i.dxf.name, i.dxf.handle, i.dxf.layer, _r(i.dxf.insert.x, 4), _r(i.dxf.insert.y, 4)]
                      + [v.get(t, "") for t in tags] for i, v in rows]
    if kind == "blocks":
        c = Counter((i.dxf.name, i.dxf.layer) for i in msp.query("INSERT"))
        return ["bloco", "layer", "quantidade"], [[n, l, q] for (n, l), q in sorted(c.items())]
    if kind == "texts":
        out = []
        for e in msp.query("TEXT MTEXT"):
            txt = e.dxf.text if e.dxftype() == "TEXT" else e.plain_text()
            p = e.dxf.insert
            out.append([e.dxftype(), e.dxf.handle, e.dxf.layer, _r(p.x, 4), _r(p.y, 4), txt])
        return ["tipo", "handle", "layer", "x", "y", "texto"], out
    if kind == "layers":
        cnt = Counter(e.dxf.layer for e in msp)
        return ["layer", "cor_aci", "ligado", "congelado", "tipo_linha", "entidades_model"], [
            [l.dxf.name, l.color, l.is_on(), l.is_frozen(), l.dxf.get("linetype", ""), cnt.get(l.dxf.name, 0)]
            for l in doc.layers]
    raise ChangeError(f"extração desconhecida: {kind}")


def extract_csv(doc: Drawing, kind: str) -> str:
    """CSV com ; e BOM (abre direto no Excel em pt-BR)."""
    import csv
    import io

    head, rows = extract_rows(doc, kind)
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(head)
    w.writerows(rows)
    return "﻿" + buf.getvalue()
