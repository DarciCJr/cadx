"""Gera o DIAGRAMA UNIFILAR de uma usina BESS (subestações unitárias em circuitos de MT) no template Araxá.

Uso:
    python tools/gerar_unifilar.py <dados.json> <modelo.dxf|dwg> <saida.dxf>

O desenho sai inteiro dos dados (fonte única de verdade): mudou um comprimento, uma SU ou um BESS, corrige o JSON
e gera de novo. Potências por trecho, totais, MWh e contagens são CALCULADOS aqui, nunca digitados.

Folhas (o modelo dá a capa e a folha-tipo com carimbo; cada folha é uma cópia da folha-tipo):
  01 capa
  02 diagrama geral  — uma coluna por circuito, de cima para baixo como a energia caminha: SE → linha aérea →
                       SU1 → SU3; potência acumulada em cada trecho; BESS agrupados; quantidades gerais e legenda na lateral
  03 SU típica       — faixas de tensão (MT 34,5 kV · BT 0,69 kV · CC) com o equipamento de cada uma; a conversão
                       CA/CC (PCS) fica sobre a divisa das faixas; ficha técnica e variantes de SU ao lado
  04 circuitos       — trecho-tipo A…E e a tabela de cabos de todos os circuitos, com barras de comprimento

Cores por nível de tensão (layers ARX-UNI-*), espessuras diferentes por nível: no PDF monocromático a hierarquia
continua legível pela espessura e pelo tipo de linha.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ezdxf import bbox  # noqa: E402
from ezdxf.enums import TextEntityAlignment as TA  # noqa: E402
from ezdxf.math import Vec3  # noqa: E402

from backend import drawing, dwg_io  # noqa: E402
from tools.gerar_documento_teste import _norm, _texto  # noqa: E402

W, H = 730.0, 352.0  # área útil do viewport da folha-tipo (mm de papel, escala 1:1)
PASSO = 1000.0       # cada folha ocupa um quadro do model, lado a lado

LAYERS = {  # nome: (cor ACI, espessura em centésimos de mm, tipo de linha)
    "ARX-UNI-MT": (1, 50, "Continuous"),
    "ARX-UNI-AEREA": (6, 50, "DASHED"),
    "ARX-UNI-BT": (5, 35, "Continuous"),
    "ARX-UNI-AUX": (3, 25, "Continuous"),
    "ARX-UNI-CC": (30, 25, "Continuous"),
    "ARX-UNI-EQUIP": (7, 25, "Continuous"),
    "ARX-UNI-INVOLUCRO": (8, 18, "DASHED"),
    "ARX-UNI-FUTURO": (8, 25, "HIDDEN2"),
    "ARX-UNI-FAIXA": (8, 13, "Continuous"),
    "ARX-UNI-TEXTO": (7, 18, "Continuous"),
    "ARX-UNI-TAG": (7, 35, "Continuous"),
    "ARX-UNI-TABELA": (7, 18, "Continuous"),
    "ARX-UNI-DESTAQUE": (8, 13, "Continuous"),
}


def br(v: float, nd: int = 1) -> str:
    """Número no formato brasileiro: 2666.3 → 2.666,3."""
    s = f"{v:,.{nd}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


class Pena:
    """Desenha no model, num quadro deslocado (folha k)."""

    def __init__(self, doc, k: int):
        self.doc, self.msp, self.ox = doc, doc.modelspace(), k * PASSO
        self._ext = {}

    def p(self, x, y):
        return (self.ox + x, y)

    def ln(self, pts, layer, **kw):
        a = {"layer": layer, **kw}
        return self.msp.add_lwpolyline([self.p(*q) for q in pts], dxfattribs=a)

    def rect(self, x0, y0, x1, y1, layer, **kw):
        return self.ln([(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)], layer, **kw)

    def solid(self, x0, y0, x1, y1, color=8):
        h = self.msp.add_hatch(color=color, dxfattribs={"layer": "ARX-UNI-DESTAQUE"})
        h.paths.add_polyline_path([self.p(x0, y0), self.p(x1, y0), self.p(x1, y1), self.p(x0, y1)], is_closed=True)
        return h

    def dot(self, x, y, r=0.7, layer="ARX-UNI-EQUIP"):
        h = self.msp.add_hatch(dxfattribs={"layer": layer, "color": 256})
        h.paths.add_edge_path().add_arc(self.p(x, y), r, 0, 360)
        self.msp.add_circle(self.p(x, y), r, dxfattribs={"layer": layer})

    def circ(self, x, y, r, layer="ARX-UNI-EQUIP"):
        return self.msp.add_circle(self.p(x, y), r, dxfattribs={"layer": layer})

    def tx(self, s, x, y, h=2.0, align=TA.MIDDLE_LEFT, layer="ARX-UNI-TEXTO", bold=False, rot=0.0):
        t = self.msp.add_text(s, height=h, rotation=rot,
                              dxfattribs={"layer": layer, "style": "Arial-Negrito" if bold else "Arial"})
        t.set_placement(self.p(x, y), align=align)
        return t

    def seta(self, x, y, dx, dy, layer, s=2.0):
        """Ponta de seta em (x, y) apontando para (dx, dy) unitário."""
        nx, ny = -dy, dx
        self.ln([(x - dx * s + nx * s * 0.45, y - dy * s + ny * s * 0.45), (x, y),
                 (x - dx * s - nx * s * 0.45, y - dy * s - ny * s * 0.45)], layer)

    def bloco(self, name, x, y, s=1.0, rot=0.0, anchor="base", layer="ARX-UNI-EQUIP"):
        """Insere um bloco da biblioteca. anchor: 'base' (ponto de inserção do bloco), 'top' (meio do topo),
        'center'. Devolve a caixa (x0, y0, x1, y1) do símbolo, em coordenadas da folha."""
        key = (name, s, rot)
        if key not in self._ext:
            tmp = self.msp.add_blockref(name, (0, 0), dxfattribs={"xscale": s, "yscale": s, "rotation": rot})
            e = bbox.extents(tmp.virtual_entities())
            self.msp.delete_entity(tmp)
            self._ext[key] = (e.extmin.x, e.extmin.y, e.extmax.x, e.extmax.y)
        x0, y0, x1, y1 = self._ext[key]
        if anchor == "top":
            dx, dy = x - (x0 + x1) / 2, y - y1
        elif anchor == "center":
            dx, dy = x - (x0 + x1) / 2, y - (y0 + y1) / 2
        else:
            dx, dy = x, y
        self.msp.add_blockref(name, self.p(dx, dy), dxfattribs={"xscale": s, "yscale": s, "rotation": rot,
                                                                 "layer": layer})
        return (x0 + dx, y0 + dy, x1 + dx, y1 + dy)

    def faixa(self, y0, y1, titulo, sub="", x0=0.0, x1=None):
        """Faixa horizontal (zona do desenho) com aba de título vertical à esquerda."""
        x1 = W if x1 is None else x1
        self.rect(x0, y0, x1, y1, "ARX-UNI-FAIXA")
        self.ln([(x0 + 16, y0), (x0 + 16, y1)], "ARX-UNI-FAIXA")
        self.tx(titulo, x0 + 6.5, (y0 + y1) / 2, 3.0, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True, 90)
        if sub:
            self.tx(sub, x0 + 11.5, (y0 + y1) / 2, 2.0, TA.MIDDLE_CENTER, rot=90)

    def tabela(self, x0, y_top, cols, rows, rh=7.0, h=2.2, head_h=None, head=True):
        """cols: [(titulo, largura, alinhamento 'l'|'c'|'r')]; rows: listas de textos. Devolve y de baixo."""
        head_h = head_h or rh * 1.6
        xs = [x0]
        for _, w, _ in cols:
            xs.append(xs[-1] + w)
        y = y_top
        if head:
            self.rect(x0, y - head_h, xs[-1], y, "ARX-UNI-TABELA")
            for i, (t, w, _) in enumerate(cols):
                lines = t.split("\n")
                for j, ln_ in enumerate(lines):
                    yy = y - head_h / 2 + (len(lines) - 1) * h * 0.65 - j * h * 1.3
                    self.tx(ln_, xs[i] + w / 2, yy, h * 0.9, TA.MIDDLE_CENTER, bold=True)
            y -= head_h
        for r in rows:
            bold = isinstance(r, tuple)
            for i, (_, w, al) in enumerate(cols):
                v = r[i]
                if v is None:
                    continue
                if al == "l":
                    self.tx(v, xs[i] + 1.5, y - rh / 2, h, TA.MIDDLE_LEFT, bold=bold)
                elif al == "r":
                    self.tx(v, xs[i] + w - 1.5, y - rh / 2, h, TA.MIDDLE_RIGHT, bold=bold)
                else:
                    self.tx(v, xs[i] + w / 2, y - rh / 2, h, TA.MIDDLE_CENTER, bold=bold)
            y -= rh
            self.ln([(x0, y), (xs[-1], y)], "ARX-UNI-TABELA")
        for x in xs:
            self.ln([(x, y), (x, y_top)], "ARX-UNI-TABELA")
        return y, xs


# ---------------------------------------------------------------- dados derivados

class Usina:
    def __init__(self, d: dict):
        self.d = d
        su = d["su"]
        self.p_tr = su["trafo"]["potencia_mw"]
        self.p_pcs = su["containers"] * su["container"]["pcs"] * su["pcs"]["potencia_mw"]
        self.mwh_su = su["containers"] * su["container"]["energia_mwh"]
        self.fut = set(d.get("futuras", {}).get("su", []))
        self.circ = []  # um por circuito, na ordem BESS1-C1, BESS1-C2, …
        for b in d["bess"]:
            for c, cd in enumerate(b["circuitos"], 1):
                n_su = 1 + len(d["trechos_su"])
                sus = [(c - 1) * n_su + i for i in range(1, n_su + 1)]  # da SE para a ponta
                self.circ.append({"bess": b["n"], "c": c, "tag": f"BESS{b['n']}-C{c}", "sus": sus,
                                  "aerea_m": b["aerea_m"], **cd})
        self.n_bess = len(d["bess"])
        self.sus = [(c["bess"], s) for c in self.circ for s in c["sus"]]
        self.n_su = len(self.sus)
        self.n_fut = sum(1 for _, s in self.sus if s in self.fut)

    def trecho_mw(self, a_jusante: int) -> tuple[float, float]:
        return a_jusante * self.p_tr, a_jusante * self.p_pcs

    def futura(self, s: int) -> bool:
        return s in self.fut


# ---------------------------------------------------------------- folha 02: diagrama geral

def folha_geral(pn: Pena, u: Usina) -> None:
    d = u.d
    X0, X1 = 22.0, 642.0
    largura_bess = (X1 - X0) / u.n_bess
    Y_BUS, Y_PR1, Y_PR2, Y_SU = 318.0, 290.0, 248.0, 226.0
    SU_W, SU_H, GAP = 30.0, 24.0, 16.0

    pn.faixa(296, H, "SE", "34,5 kV", x1=X1 + 4)
    pn.faixa(244, 296, "LINHA", "AÉREA", x1=X1 + 4)
    pn.faixa(92, 244, "CAMPO BESS", "SUBESTAÇÕES UNITÁRIAS", x1=X1 + 4)

    # barramento da SE
    pn.ln([(X0 + 2, Y_BUS), (X1 - 2, Y_BUS)], "ARX-UNI-MT", const_width=1.2)
    pn.tx(d["se"]["nome"] + "  —  BARRAMENTO 34,5 kV", X0 + 2, Y_BUS + 22, 3.2, layer="ARX-UNI-TAG", bold=True)
    pn.tx(f"{len(u.circ)} circuitos × {br(d['se']['injecao_por_circuito_mw'])} MW = "
          f"{br(len(u.circ) * d['se']['injecao_por_circuito_mw'])} MW injetados", X0 + 2, Y_BUS + 16.5, 2.2)
    pn.ln([((X0 + X1) / 2, Y_BUS), ((X0 + X1) / 2, Y_BUS + 12)], "ARX-UNI-MT")
    pn.seta((X0 + X1) / 2, Y_BUS + 12, 0, 1, "ARX-UNI-MT", 2.5)
    pn.tx("PARA TRANSFORMAÇÃO 34,5/230 kV (FORA DO ESCOPO)", (X0 + X1) / 2 + 3, Y_BUS + 9, 1.8)

    tronco = d["secao_tronco"]
    for i, c in enumerate(u.circ):
        b = c["bess"] - 1
        cx = X0 + largura_bess * b + largura_bess * (0.30 if c["c"] == 1 else 0.70)
        n_su = len(c["sus"])
        ptr, ppcs = u.trecho_mw(n_su)
        # vão da SE: disjuntor
        pn.dot(cx, Y_BUS, 0.9, "ARX-UNI-MT")
        pn.ln([(cx, Y_BUS), (cx, 313)], "ARX-UNI-MT")
        bx = pn.bloco("DISJUNTOR DE MEDIA TENSAO", cx, 313, 0.9)
        pn.tx(c["tag"], cx + 5.5, 311, 2.2, layer="ARX-UNI-TAG", bold=True)
        pn.tx(f"{br(d['se']['injecao_por_circuito_mw'])} MW", cx + 5.5, 307.5, 1.8)
        # SE → PR (subterrâneo)
        pn.ln([(cx, bx[1]), (cx, Y_PR1 + 1.9)], "ARX-UNI-MT")
        pn.tx(f"{tronco}", cx + 1.8, 301, 1.5)
        pn.tx(f"{br(c['pr_se_m'])} m", cx + 1.8, 298.5, 1.5)
        pn.bloco("MUFLA", cx, Y_PR1 + 1.9, 1.0)
        pn.tx("PR", cx - 1.8, Y_PR1 + 0.5, 1.6, TA.MIDDLE_RIGHT)
        # linha aérea
        pn.ln([(cx, Y_PR1), (cx, Y_PR2)], "ARX-UNI-AEREA", linetype="DASHED", ltscale=0.12)
        pn.tx(d["linha_aerea"]["cabo"].split(" - ")[0], cx + 1.8, 276, 1.5)
        pn.tx(d["linha_aerea"]["cabo"].split(" - ")[-1], cx + 1.8, 273.5, 1.5)
        pn.tx(f"{br(c['aerea_m'])} m", cx + 1.8, 271, 1.5)
        pn.bloco("MUFLA", cx, Y_PR2, 1.0, 180)
        pn.tx("PR", cx - 1.8, Y_PR2 + 0.5, 1.6, TA.MIDDLE_RIGHT)
        # SUs em cadeia
        y_top = Y_SU
        y_prev = Y_PR2 - 1.9
        comp = [(tronco, c["su1_pr_m"])] + [(t["secao"], t["m"]) for t in reversed(d["trechos_su"])]
        for k, s in enumerate(c["sus"]):
            a_jus = n_su - k
            ptr, ppcs = u.trecho_mw(a_jus)
            fut = u.futura(s)
            ly = "ARX-UNI-FUTURO" if fut else "ARX-UNI-MT"
            pn.ln([(cx, y_prev), (cx, y_top)], ly)
            ym = (y_prev + y_top) / 2
            pn.tx(f"{comp[k][0]} · {br(comp[k][1])} m", cx + 1.8, ym + 1.6, 1.5)
            pn.tx(f"TR {br(ptr)} / PCS {br(ppcs)} MW", cx + 1.8, ym - 1.4, 1.5, layer="ARX-UNI-TAG")
            # caixa da SU
            x0, x1 = cx - SU_W / 2, cx + SU_W / 2
            pn.rect(x0, y_top - SU_H, x1, y_top, "ARX-UNI-FUTURO" if fut else "ARX-UNI-EQUIP")
            tag = f"BESS{c['bess']}-SU{s}"
            pn.solid(x0, y_top - 5, x1, y_top, 9 if not fut else 254)
            pn.tx(tag, cx, y_top - 2.5, 2.0, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True)
            pn.bloco("TRANSFORMADOR ELEVADOR", x0 + 6, y_top - 7, 0.62, anchor="top")
            su = d["su"]
            pn.tx(f"{br(u.p_tr, 2)} MW", x0 + 11, y_top - 9.5, 1.7, bold=True)
            pn.tx(f"{su['containers']}× {su['container']['modelo']}", x0 + 11, y_top - 13, 1.5)
            pn.tx(f"{br(u.mwh_su, 2)} MWh", x0 + 11, y_top - 16.2, 1.5)
            if fut:
                anos = list(u.d["futuras"].get("containers_por_ano", {}))
                pn.tx(f"{u.d['futuras']['descr']} ANO {anos[0]}" if anos else u.d["futuras"]["descr"],
                      cx, y_top - 19.8, 1.4, TA.MIDDLE_CENTER, bold=True)
                if anos:
                    pn.tx("+1 cont. anos " + ", ".join(anos), cx, y_top - 22.3, 1.3, TA.MIDDLE_CENTER)
            else:
                pn.tx(f"PCS {br(u.p_pcs, 2)} MW", cx, y_top - 21, 1.5, TA.MIDDLE_CENTER)
            y_prev = y_top - SU_H
            y_top = y_prev - GAP

    # agrupamento por BESS
    yb = Y_SU - 3 * SU_H - 2 * GAP - 6
    for b in d["bess"]:
        i = b["n"] - 1
        xa, xb = X0 + largura_bess * i + 4, X0 + largura_bess * (i + 1) - 4
        pn.ln([(xa, yb + 3), (xa, yb), (xb, yb), (xb, yb + 3)], "ARX-UNI-TAG")
        sus = [s for c in u.circ if c["bess"] == b["n"] for s in c["sus"]]
        ini = [s for s in sus if not u.futura(s)]
        pn.tx(f"BESS {b['n']}", (xa + xb) / 2, yb - 4, 3.2, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True)
        pn.tx(f"{len(ini)} + {len(sus) - len(ini)} SU · {br(len(ini) * u.mwh_su)} → {br(len(sus) * u.mwh_su)} MWh",
              (xa + xb) / 2, yb - 8.5, 1.7, TA.MIDDLE_CENTER)

    # números da usina
    ini = u.n_su - u.n_fut
    su = d["su"]
    tiles = [
        (f"{br(len(u.circ) * d['se']['injecao_por_circuito_mw'], 0)} MW", "Potência na SE",
         f"{len(u.circ)} circuitos × {br(d['se']['injecao_por_circuito_mw'])} MW"),
        (f"{br(ini * u.mwh_su, 0)} MWh", "Capacidade instalada inicial", f"final {br(u.n_su * u.mwh_su, 0)} MWh"),
        (f"{u.n_su} SU", "Subestações unitárias", f"{ini} iniciais + {u.n_fut} futuras"),
        (f"{u.n_su * su['containers']}", "Containers de baterias", f"{ini * su['containers']} iniciais · {su['container']['modelo']}"),
        (f"{u.n_su * su['containers'] * su['container']['pcs']}", "Conversores (PCS)",
         f"{ini * su['containers'] * su['container']['pcs']} iniciais · {su['pcs']['modelo']}"),
        (f"{br(u.n_su * u.p_tr, 1)} MW", "Potência em transformadores", f"{u.n_su} × {br(u.p_tr, 2)} MW"),
    ]
    # coluna lateral discreta: quantidades gerais em cima, legenda embaixo
    x, xr = X1 + 8, W - 2
    y = H - 4
    pn.tx("QUANTIDADES GERAIS", x, y - 3, 2.6, layer="ARX-UNI-TAG", bold=True)
    y -= 7
    pn.ln([(x, y), (xr, y)], "ARX-UNI-TABELA")
    for big, cap, sub in tiles:
        pn.tx(cap, x, y - 3, 1.7)
        pn.tx(big, xr, y - 3.2, 2.8, TA.MIDDLE_RIGHT, "ARX-UNI-TAG", True)
        pn.tx(sub, x, y - 7.2, 1.5)
        y -= 10
        pn.ln([(x, y), (xr, y)], "ARX-UNI-TABELA")

    legenda(pn, x, y - 6, u)


def legenda(pn: Pena, x: float, y: float, u: Usina) -> None:
    pn.tx("LEGENDA DESTE DIAGRAMA", x, y - 3, 2.6, layer="ARX-UNI-TAG", bold=True)
    y -= 10
    itens = [
        ("ARX-UNI-MT", "MT 34,5 kV – subterrâneo", {}),
        ("ARX-UNI-AEREA", "MT 34,5 kV – linha aérea", {"linetype": "DASHED", "ltscale": 0.12}),
        ("ARX-UNI-BT", "BT 0,69 kV – lado CA dos PCS", {}),
        ("ARX-UNI-AUX", "0,40 kV – serviços auxiliares", {}),
        ("ARX-UNI-CC", "CC – baterias", {}),
        ("ARX-UNI-FUTURO", "SU / trecho futuro", {"linetype": "HIDDEN2", "ltscale": 0.25}),
        ("ARX-UNI-INVOLUCRO", "invólucro (MVS, QGBT, container)", {"linetype": "DASHED", "ltscale": 0.12}),
    ]
    for ly, t, kw in itens:
        pn.ln([(x, y), (x + 12, y)], ly, **kw)
        pn.tx(t, x + 15, y, 1.9)
        y -= 6
    y -= 2
    pn.bloco("DISJUNTOR DE MEDIA TENSAO", x + 6, y + 2, 0.9)
    pn.tx("disjuntor de MT", x + 15, y - 1, 1.9)
    y -= 10
    pn.bloco("MUFLA", x + 6, y + 1.9, 1.0)
    pn.tx("PR – transição aérea/subterrânea", x + 15, y + 1, 1.9)
    y -= 8
    pn.tx("COMO LER", x, y, 2.2, layer="ARX-UNI-TAG", bold=True)
    for ln_ in ["Cada coluna é um circuito de 34,5 kV.", "De cima para baixo a energia vai",
                "da SE até a SU da ponta.", "Em cada trecho: cabo · comprimento",
                "e a potência acumulada a jusante", "(TR = transformadores, PCS =",
                "conversores).", "SU tracejada = futura",
                "(augmentation: entra com 1 container", "e completa os 4 ao longo dos anos)."]:
        y -= 4
        pn.tx(ln_, x, y, 1.8)


# ---------------------------------------------------------------- folha 03: SU típica

def folha_su(pn: Pena, u: Usina) -> None:
    d, su = u.d, u.d["su"]
    XR = 556.0  # fim da área do diagrama; à direita, ficha técnica
    Y_MT, Y_BT = 262.0, 132.0
    pn.faixa(Y_MT, H, "MT", "34,5 kV", x1=XR)
    pn.faixa(Y_BT, Y_MT, "BT", "0,69 kV CA", x1=XR)
    pn.faixa(18, Y_BT, "CC", "BATERIAS", x1=XR)

    # --- MVS
    pn.rect(40, 266, 470, 350, "ARX-UNI-INVOLUCRO", linetype="DASHED", ltscale=0.12)
    pn.tx(f"MEDIUM VOLTAGE STATION – {su['trafo']['modelo']}", 43, 346.5, 2.2, bold=True)
    Y_BUS = 338.0
    cubs = [("C", "ENTRADA", 60, 150, "DA SU ANTERIOR OU SE", False),
            ("C", "SAÍDA *", 160, 250, "PARA A PRÓXIMA SU", True),
            ("V", "PROTEÇÃO DO TRAFO", 260, 380, "", False)]
    pn.ln([(75, Y_BUS), (365, Y_BUS)], "ARX-UNI-MT", const_width=0.8)
    pn.tx("BARRAMENTO 34,5 kV", 368, Y_BUS, 1.8)
    vx = 300.0
    for letra, nome, x0, x1, destino, opcional in cubs:
        ly = "ARX-UNI-FUTURO" if opcional else "ARX-UNI-INVOLUCRO"
        pn.rect(x0, 270, x1, 332, ly, linetype="HIDDEN2" if opcional else "DASHED", ltscale=0.12 if not opcional else 0.25)
        pn.tx(letra, x0 + 2.5, 274, 5.0, TA.BOTTOM_LEFT, "ARX-UNI-TAG", True)
        pn.tx(nome, x0 + 9, 274.5, 2.0, TA.BOTTOM_LEFT)
        cx = (x0 + x1) / 2 if letra == "C" else vx
        pn.dot(cx, Y_BUS, 0.9, "ARX-UNI-MT")
        pn.ln([(cx, Y_BUS), (cx, 326)], "ARX-UNI-MT")
        sb = pn.bloco("CHAVE SECCIONADORA COM LAMINA DE TERRA", cx, 326, 1.0)
        if letra == "C":
            pn.ln([(cx, sb[1]), (cx, 290)], "ARX-UNI-MT")
            pn.dot(cx, 303, 0.6, "ARX-UNI-MT")
            pn.ln([(cx, 303), (cx - 4, 303)], "ARX-UNI-MT")
            pn.bloco("SENSOR CAPACITIVO DE TENSÃO", cx - 4, 303, 1.0)
            pn.bloco("MUFLA", cx, 290, 1.0)
            pn.tx(destino, cx + 2, 285, 1.8)
            pn.tx(d["secao_tronco"] + " (ver folha 04)", cx + 2, 281.5, 1.6)
        else:
            pn.ln([(cx, sb[1]), (cx, 310)], "ARX-UNI-MT")
            dj = pn.bloco("DISJUNTOR DE MEDIA TENSAO", cx, 310, 1.2)
            pn.ln([(cx, dj[1]), (cx, 296)], "ARX-UNI-MT")
            pn.dot(cx, 296, 0.6, "ARX-UNI-MT")
            pn.ln([(cx, 296), (cx - 4, 296)], "ARX-UNI-MT")
            pn.bloco("SENSOR CAPACITIVO DE TENSÃO", cx - 4, 296, 1.0)
            pr = pn.bloco("PROTEÇÕES", 350, 326, 1.0)
            pn.ln([(pr[0], 316), (cx + 6, 306)], "ARX-UNI-EQUIP", linetype="DASHED", ltscale=0.06)
            pn.tx(f"RELÉ {su['protecao']}", 343, pr[1] - 3, 1.7)
            pn.ln([(cx, 296), (cx, 262)], "ARX-UNI-MT")
    pn.tx("* cubículo de saída só nas SU de passagem (ver variantes ao lado)", 160, 267.8, 1.7)

    # --- transformador (na divisa MT/BT)
    tr = pn.bloco("TRANSFORMADOR ELEVADOR", vx, 262, 1.6)
    pn.tx(f"TRANSFORMADOR {br(su['trafo']['potencia_mw'], 2)} MW", vx + 14, 258, 2.2, bold=True)
    pn.tx(su["trafo"]["relacao"] + " – 3 enrolamentos", vx + 14, 254.5, 1.9)
    lv = [vx - 5.3, vx + 5.3]

    # --- BT: QGBT com 2 meias-barras
    cont_x = [100.0, 208.0, 392.0, 500.0]
    bus = [(70, 230, 150), (360, 530, 450)]
    Y_BB, Y_LIG = 205.0, 230.0
    pn.rect(62, 168, 538, 220, "ARX-UNI-INVOLUCRO", linetype="DASHED", ltscale=0.12)
    pn.tx("QGBT 0,69 kV", 65, 216.5, 2.2, bold=True)
    for (bx0, bx1, bc), xl in zip(bus, lv):
        pn.ln([(xl, tr[1]), (xl, Y_LIG), (bc, Y_LIG), (bc, 220)], "ARX-UNI-BT")
        dj = pn.bloco("DISJ. BT", bc, 216, 1.2)
        pn.ln([(bc, dj[1]), (bc, Y_BB)], "ARX-UNI-BT")
        pn.ln([(bx0, Y_BB), (bx1, Y_BB)], "ARX-UNI-BT", const_width=0.8)
    # serviço auxiliar
    xa = lv[1]
    pn.dot(xa + 0.0, Y_LIG, 0.6, "ARX-UNI-BT")
    pn.ln([(bus[1][2], Y_LIG), (470, Y_LIG)], "ARX-UNI-BT")
    da = pn.bloco("DISJ. TRAFO AUX.", 470, Y_LIG, 1.0)
    pn.ln([(da[2], Y_LIG), (480, Y_LIG)], "ARX-UNI-BT")
    ta = pn.bloco("TRANSFORMADOR SERV. AUX.", 480, Y_LIG, 1.0)
    pn.ln([(ta[2], Y_LIG), (520, Y_LIG)], "ARX-UNI-AUX")
    pn.seta(520, Y_LIG, 1, 0, "ARX-UNI-AUX", 2.0)
    pn.tx("SERV. AUX. – CONJ. BESS", 482, Y_LIG + 9, 1.8, bold=True)
    pn.tx(f"{br(su['aux']['potencia_mw'], 2)} MW · {su['aux']['relacao']}", 482, Y_LIG + 5.5, 1.7)
    pn.ln([(522, Y_LIG - 2.5), (522, Y_LIG + 2.5)], "ARX-UNI-AUX")
    pn.tx("0,40 kV", 523.5, Y_LIG, 1.7)

    # --- containers (o PCS fica na divisa BT/CC: é onde CA vira CC)
    cont = su["container"]
    for n, cx in enumerate(cont_x, 1):
        bc = bus[0][2] if cx < 300 else bus[1][2]
        pn.dot(cx, Y_BB, 0.7, "ARX-UNI-BT")
        pn.ln([(cx, Y_BB), (cx, 198)], "ARX-UNI-BT")
        dj = pn.bloco("DISJ. BT", cx, 198, 1.0)
        pn.ln([(cx, dj[1]), (cx, 158)], "ARX-UNI-BT")
        x0, x1 = cx - 50, cx + 50
        pn.rect(x0, 22, x1, 160, "ARX-UNI-INVOLUCRO", linetype="DASHED", ltscale=0.12)
        pn.tx(f"CONTAINER {n} – {cont['modelo']}", x0 + 2, 156.5, 1.9, bold=True)
        pn.tx(f"{br(cont['energia_mwh'], 3)} MWh", x1 - 2, 156.5, 1.9, TA.MIDDLE_RIGHT)
        pn.ln([(cx - 37.5, 150), (cx + 37.5, 150)], "ARX-UNI-BT", const_width=0.5)
        pn.dot(cx, 150, 0.6, "ARX-UNI-BT")
        pn.ln([(cx, 158), (cx, 150)], "ARX-UNI-BT")
        for j in range(cont["pcs"]):
            px = cx - 37.5 + j * 25
            pn.ln([(px, 150), (px, 143)], "ARX-UNI-BT")
            iv = pn.bloco("inversor", px, 143, 0.5, anchor="top")
            pn.tx(f"PCS {j + 1}", px, iv[1] - 2, 1.5, TA.MIDDLE_CENTER, bold=True)
            pn.ln([(px, iv[1] - 4), (px, 112)], "ARX-UNI-CC")
            fu = pn.bloco("FUSÍVEL CC_EXTRAÍVEL", px, 112, 0.6, 90, anchor="top")
            pn.ln([(px, fu[1]), (px, 100), (px - 5, 100), (px - 5, 96)], "ARX-UNI-CC")
            pn.ln([(px, 100), (px + 5, 100), (px + 5, 96)], "ARX-UNI-CC")
            for k, rx in enumerate((px - 5, px + 5)):
                r = pn.bloco("RACK_BATERIAS", rx, 96, 0.5, 90, anchor="top")
                pn.tx(f"RACK {2 * j + k + 1}", rx, r[1] - 2.5, 1.3, TA.MIDDLE_CENTER)
        pn.tx(f"{cont['pcs']} × PCS {su['pcs']['modelo']} – {br(su['pcs']['potencia_mw'], 2)} MW", x0 + 2, 36, 1.8)
        pn.tx(f"{cont['racks']} racks de baterias", x0 + 2, 31.5, 1.8)
        pn.tx(f"{br(cont['pcs'] * su['pcs']['potencia_mw'], 2)} MW · {br(cont['energia_mwh'], 3)} MWh", x0 + 2, 26, 2.0, bold=True)

    # --- ficha técnica e variantes
    x = XR + 8
    pn.tx("SU TÍPICA – FICHA TÉCNICA", x, H - 6, 3.0, layer="ARX-UNI-TAG", bold=True)
    c = su["containers"]
    rows = [
        ["Transformador (MVS)", "1", f"{br(su['trafo']['potencia_mw'], 2)} MW · {su['trafo']['relacao']}"],
        ["Cubículo de linha (C)", "1 ou 2", "ver variantes"],
        ["Cubículo do trafo (V)", "1", f"disjuntor + relé {su['protecao']}"],
        ["Trafo serv. aux.", "1", f"{br(su['aux']['potencia_mw'], 2)} MW · {su['aux']['relacao']}"],
        ["Container de baterias", f"{c}", f"{su['container']['modelo']} · {br(su['container']['energia_mwh'], 3)} MWh"],
        ["PCS", f"{c * su['container']['pcs']}", f"{su['pcs']['modelo']} · {br(su['pcs']['potencia_mw'], 2)} MW"],
        ["Racks de baterias", f"{c * su['container']['racks']}", f"{su['container']['racks']} por container"],
        ("TOTAL DA SU", "", f"TR {br(u.p_tr, 2)} MW · PCS {br(u.p_pcs, 2)} MW"),
        ("", "", f"{br(u.mwh_su, 3)} MWh"),
    ]
    y, _ = pn.tabela(x, H - 11, [("EQUIPAMENTO", 46, "l"), ("QTD.", 14, "c"), ("CARACTERÍSTICA", 100, "l")], rows, 7.5, 1.9)
    y -= 10
    pn.tx("VARIANTES DE SU (MT)", x, y, 3.0, layer="ARX-UNI-TAG", bold=True)
    n_su = 1 + len(u.d["trechos_su"])
    passagem = ", ".join(f"SU{i}" for i in range(1, 2 * n_su + 1) if i % n_su)
    ponta = ", ".join(f"SU{i}" for i in range(1, 2 * n_su + 1) if not i % n_su)
    for titulo, cubs_, quem in [("DE PASSAGEM", "C + C + V", passagem), ("DE PONTA DE LINHA", "C + V", ponta)]:
        y -= 8
        pn.rect(x, y - 30, x + 160, y, "ARX-UNI-TABELA")
        pn.tx(f"SU {titulo}: {cubs_}", x + 3, y - 4, 2.2, bold=True)
        pn.tx(f"{quem} de cada BESS", x + 3, y - 8.5, 1.9)
        # mini-esquema
        letras = cubs_.split(" + ")
        yy = y - 22
        pn.ln([(x + 8, yy + 6), (x + 8 + 22 * (len(letras) - 1) + 12, yy + 6)], "ARX-UNI-MT")
        for k, L in enumerate(letras):
            xx = x + 8 + 22 * k
            pn.rect(xx, yy - 4, xx + 12, yy + 4, "ARX-UNI-INVOLUCRO", linetype="DASHED", ltscale=0.06)
            pn.tx(L, xx + 6, yy, 3.0, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True)
            pn.ln([(xx + 6, yy + 4), (xx + 6, yy + 6)], "ARX-UNI-MT")
        pn.tx("C = linha (entrada/saída) · V = trafo", x + 8 + 22 * len(letras) + 4, yy, 1.7)
        y -= 30
    y -= 8
    for ln_ in ["Faixas = níveis de tensão. O transformador fica na divisa MT/BT",
                "e os PCS na divisa BT/CC: o diagrama mostra onde a tensão muda.",
                "Variantes conforme 8656-BS-000-E0-DI-0001-00, folha 02."]:
        pn.tx(ln_, x, y, 1.8)
        y -= 4.5


# ---------------------------------------------------------------- folha 04: circuitos e cabos

def folha_circuitos(pn: Pena, u: Usina) -> None:
    d = u.d
    tronco = d["secao_tronco"]
    t_su = list(reversed(d["trechos_su"]))  # da SE para a ponta: SU1→SU2, SU2→SU3
    trechos = [("A", "SE → PR", tronco, "ARX-UNI-MT"), ("B", "LINHA AÉREA", d["linha_aerea"]["cabo"], "ARX-UNI-AEREA"),
               ("C", "PR → SU1", tronco, "ARX-UNI-MT")]
    for i, t in enumerate(t_su):
        trechos.append((chr(ord("D") + i), f"SU{i + 1} → SU{i + 2}", t["secao"], "ARX-UNI-MT"))

    # trecho-tipo
    pn.tx("CIRCUITO-TIPO DE 34,5 kV – TRECHOS", 24, H - 8, 3.0, layer="ARX-UNI-TAG", bold=True)
    y = H - 34
    nos = ["SE"] + ["PR", "PR"] + [f"SU{i + 1}" for i in range(len(t_su) + 1)]
    xs = [40 + i * (650 / (len(nos) - 1)) for i in range(len(nos))]
    for i, (L, nome, cabo, ly) in enumerate(trechos):
        kw = {"linetype": "DASHED", "ltscale": 0.12} if ly == "ARX-UNI-AEREA" else {}
        pn.ln([(xs[i], y), (xs[i + 1], y)], ly, **kw)
        xm = (xs[i] + xs[i + 1]) / 2
        pn.circ(xm, y + 8, 3.2, "ARX-UNI-TAG")
        pn.tx(L, xm, y + 8, 3.0, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True)
        pn.tx(nome, xm, y - 4, 2.0, TA.MIDDLE_CENTER, bold=True)
        pn.tx(cabo, xm, y - 8, 1.8, TA.MIDDLE_CENTER)
        a_jus = len(t_su) + 1 - max(0, i - 2)
        ptr, ppcs = u.trecho_mw(a_jus)
        pn.tx(f"TR {br(ptr)} MW · PCS {br(ppcs)} MW", xm, y - 12, 1.8, TA.MIDDLE_CENTER)
    for i, n in enumerate(nos):
        if n.startswith("SU"):
            pn.rect(xs[i] - 7, y - 5, xs[i] + 7, y + 5, "ARX-UNI-EQUIP")
            pn.tx(n, xs[i], y, 2.2, TA.MIDDLE_CENTER, "ARX-UNI-TAG", True)
        elif n == "SE":
            pn.ln([(xs[i], y - 8), (xs[i], y + 8)], "ARX-UNI-MT", const_width=1.2)
            pn.tx("SE", xs[i] - 3, y, 2.6, TA.MIDDLE_RIGHT, "ARX-UNI-TAG", True)
        else:
            pn.bloco("MUFLA", xs[i], y + 1.9 if i == 1 else y - 1.9, 1.0, 0 if i == 1 else 180)
            pn.tx("PR", xs[i], y + 5, 2.0, TA.MIDDLE_CENTER)

    # tabela
    cols = [("CIRCUITO", 30, "c"), ("SU\n(da SE p/ ponta)", 38, "c")]
    for L, nome, cabo, _ in trechos:
        cols.append((f"{L}  {nome}\n{cabo} (m)", 62 if L == "B" else 52, "r"))
    cols += [("SUBTERRÂNEO\nTOTAL (m)", 34, "r"), ("", 70, "l"), ("POTÊNCIA\nTR / PCS (MW)", 40, "c"),
             ("INJEÇÃO\nNA SE (MW)", 30, "c")]
    rows, subt = [], []
    for c in u.circ:
        mt = [c["pr_se_m"], c["aerea_m"], c["su1_pr_m"]] + [t["m"] for t in t_su]
        sub = mt[0] + sum(mt[2:])
        subt.append(sub)
        n_su = len(c["sus"])
        ptr, ppcs = u.trecho_mw(n_su)
        sus = " · ".join(f"SU{s}" + ("*" if u.futura(s) else "") for s in c["sus"])
        rows.append([c["tag"], sus] + [br(v) for v in mt] + [br(sub), None, f"{br(ptr)} / {br(ppcs)}",
                                                              br(d["se"]["injecao_por_circuito_mw"])])
    tot = [sum(c["pr_se_m"] for c in u.circ), sum(c["aerea_m"] for c in u.circ), sum(c["su1_pr_m"] for c in u.circ)]
    tot += [t["m"] * len(u.circ) for t in t_su]
    rows.append(tuple(["TOTAL", f"{u.n_su} SU"] + [br(v) for v in tot] + [br(sum(subt)), None,
                       f"{br(u.n_su * u.p_tr)} / {br(u.n_su * u.p_pcs)}",
                       br(len(u.circ) * d["se"]["injecao_por_circuito_mw"])]))
    k = (W - 26) / sum(c[1] for c in cols)
    cols = [(t, w * k, a) for t, w, a in cols]
    y_top = H - 62
    yb, xs_ = pn.tabela(24, y_top, cols, rows, 12.4, 2.4, head_h=14)
    # barras: subterrâneo total de cada circuito, na escala do maior
    ib = len(cols) - 3
    bx0, bw = xs_[ib] + 3, cols[ib][1] - 6
    mx = max(subt)
    for k, v in enumerate(subt):
        yy = y_top - 14 - 12.4 * k - 6.2
        pn.solid(bx0, yy - 2.2, bx0 + bw * v / mx, yy + 2.2, 8)
    pn.tx("comprimento relativo", xs_[ib] + cols[ib][1] / 2, y_top - 7, 1.8, TA.MIDDLE_CENTER)
    pn.tx("* SU futura (" + d["futuras"]["descr"].lower() + ": " + ", ".join(
        f"ano {a}: +{n} container" for a, n in d["futuras"].get("containers_por_ano", {}).items()) + ").  Comprimentos: 8656-BS-000-E0-DI-0001-00, folhas 02 a 08."
          "  Potências calculadas: nº de SU a jusante × potência por SU.", 24, yb - 5, 2.0)


# ---------------------------------------------------------------- montagem no template

SIMBOLOS = ["DISJUNTOR DE MEDIA TENSAO", "MUFLA", "TRANSFORMADOR ELEVADOR", "CHAVE SECCIONADORA COM LAMINA DE TERRA",
            "SENSOR CAPACITIVO DE TENSÃO", "PROTEÇÕES", "DISJ. BT", "DISJ. TRAFO AUX.", "TRANSFORMADOR SERV. AUX.",
            "inversor", "FUSÍVEL CC_EXTRAÍVEL", "RACK_BATERIAS"]


def _preparar(doc) -> list[str]:
    """Layers, estilos de texto e símbolos. Símbolo que o modelo não tem vira um quadrado com o nome (aparece no
    desenho para ser trocado); devolve a lista desses."""
    for n, (cor, lw, lt) in LAYERS.items():
        if n not in doc.layers:
            doc.layers.add(n, color=cor, linetype=lt if lt in doc.linetypes else "Continuous", lineweight=lw)
    for st, font in (("Arial", "arial.ttf"), ("Arial-Negrito", "arialbd.ttf")):
        if st not in doc.styles:
            doc.styles.add(st, font=font)
    faltam = []
    for n in SIMBOLOS:
        if n not in doc.blocks:
            b = doc.blocks.new(n)
            b.add_lwpolyline([(-3, 0), (3, 0), (3, -6), (-3, -6)], close=True)
            b.add_text(n[:6], height=1.0, dxfattribs={"insert": (-2.8, -3.5)})
            faltam.append(n)
    return faltam

def _campos(ps, vals: dict, rev: dict | None, vista: tuple[str, str] | None):
    ins = [e for e in ps.query("INSERT") if e.attribs]
    car = max(ins, key=lambda e: len(e.attribs))
    for a in car.attribs:
        v = vals.get(_norm(a.dxf.tag))
        if v is not None:
            _texto(a, v)
    revs = sorted((e for e in ins if e.dxf.name.upper().startswith("REVIS")), key=lambda e: -e.dxf.insert.y)
    for k, r in enumerate(revs):
        for a in r.attribs:
            t = _norm(a.dxf.tag)
            _texto(a, (rev or {}).get(t, "") if k == 0 else "")
    if vista:
        for e in ins:
            if e is car or e in revs:
                continue
            for a in e.attribs:
                t = _norm(a.dxf.tag)
                if t in ("SUBTITB", "SUBTIT"):
                    _texto(a, vista[0])
                elif t == "SUBTIT2":
                    _texto(a, vista[1])
                elif t == "ESCB":
                    _texto(a, "ESC.: S/ ESC.")


FOLHAS = [("DIAGRAMA GERAL", "SE, LINHA AÉREA E SUBESTAÇÕES UNITÁRIAS", folha_geral),
          ("SUBESTAÇÃO UNITÁRIA TÍPICA", "MT · BT · CC E FICHA TÉCNICA", folha_su),
          ("CIRCUITOS DE 34,5 kV", "TRECHOS, CABOS E COMPRIMENTOS", folha_circuitos)]


def gerar(dados: dict, modelo: Path) -> "ezdxf.document.Drawing":  # noqa: F821
    u = Usina(dados)
    dwg_io.setup()
    doc = dwg_io.load(modelo)
    drawing.fix_viewport_status(doc)
    faltam = _preparar(doc)
    if faltam:
        print("símbolos que o modelo não tem (ficam como quadrado):", ", ".join(faltam))
    names = [n for n in doc.layouts.names_in_taborder() if n.lower() != "model"]
    com_vp = [n for n in names if any(v is not doc.paperspace(n).main_viewport() for v in doc.paperspace(n).viewports())]
    if not com_vp or len(names) < 2:
        raise SystemExit("O modelo precisa de uma capa e de uma folha com viewport (ex.: MODELO_ARAXA_A1).")
    tipo = com_vp[0]
    capa = next(n for n in names if n != tipo)
    for n in names:
        if n not in (capa, tipo):
            doc.layouts.delete(n)  # o arquivo gerado é novo; o modelo não muda
    if capa == "02":
        doc.layouts.rename(capa, "__capa")
        capa = "__capa"
    total = 1 + len(FOLHAS)
    p = dados["projeto"]
    rev = {"REV": p["revisao"]["rev"], "DATA": p["data"], "DESCR": p["revisao"]["descr"],
           "ELAB": p["revisao"].get("elab", ""), "VER": p["revisao"].get("ver", ""), "APR": p["revisao"].get("apr", "")}
    base = {"NOME_PROJETO": p["nome"], "ENDERECO": p["endereco"], "ENDEREO": p["endereco"], "NIVEL_PROJ": p["nivel"],
            "TITULO": p["titulo"], "TTULO": p["titulo"], "ESC": "S/ ESC.", "XX/XX/XXXX": p["data"],
            "N_ARAXA": p["numero_araxa"], "FL": f"/{total:02d}",
            "REFERENCIA_A1": "\n".join(p.get("referencias", [])), "REFERNCIA_A1": "\n".join(p.get("referencias", []))}

    # folhas de desenho: cópias da folha-tipo
    nomes = []
    for i, (tit, sub, fn) in enumerate(FOLHAS, 2):
        nome = f"{i:02d}"
        if i == 2:
            if tipo != nome:
                doc.layouts.rename(tipo, nome)
        else:
            drawing.duplicate_layout(doc, "02", nome)
        nomes.append(nome)
    for i, ((tit, sub, fn), nome) in enumerate(zip(FOLHAS, nomes), 2):
        pn = Pena(doc, i - 2)
        fn(pn, u)
        ps = doc.paperspace(nome)
        vp = max((v for v in ps.viewports() if v is not ps.main_viewport()), key=lambda v: v.dxf.width * v.dxf.height)
        drawing.set_viewport_view(vp, ((i - 2) * PASSO + W / 2, H / 2), vp.dxf.height)
        _campos(ps, {**base, "SUBTITULO": tit, "SUBTTULO": tit, "N": f"{i:02d}"}, rev,
                (tit, sub))
    # capa
    ps = doc.paperspace(capa)
    _campos(ps, {**base, "N": "01", "NIVEL_PROJ_CAPA_A1": p["nivel"], "NOME_PROJ_CAPA_A1": p["nome"],
                 "TITULO_DOC_CAPA_A1": p["titulo"], "SUBTITULO_DOC_CAPA_A1": "SE, CIRCUITOS DE 34,5 kV E SUBESTAÇÕES UNITÁRIAS",
                 "SUBTITULO": "CAPA", "SUBTTULO": "CAPA"}, rev, None)
    if capa != "01":
        doc.layouts.rename(capa, "01")
    return doc


def main(dados: Path, modelo: Path, saida: Path) -> None:
    if saida.resolve() in (dados.resolve(), modelo.resolve()):
        raise SystemExit("A saída não pode ser um dos arquivos de entrada.")
    doc = gerar(json.loads(dados.read_text(encoding="utf-8")), modelo)
    saida.parent.mkdir(parents=True, exist_ok=True)
    doc.saveas(saida)
    print("gravado:", saida)
    if dwg_io.dwg_available():
        dwg = saida.with_suffix(".dwg")
        dwg_io.save(doc, dwg)
        print("gravado:", dwg)


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
