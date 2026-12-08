"""Casos do template Araxá (8656-BS-000-E0-DI-0001-00, 08/12/2026), reproduzidos em DXF sintético.

- carimbo é bloco dinâmico: as versões A0/A2/A3/A4 ficam no bloco com a flag `invisible` e não aparecem;
- o layout plota por janela (plot_type 4): a folha é a janela, não a origem do papel;
- viewports travados (display locked): a tela recebe a trava;
- MTEXT com largura de quadro: a tela recebe a largura para quebrar as linhas;
- PDF do layout sai na folha inteira (janela), sem cortar o carimbo.
"""
import ezdxf
import pytest

from backend import drawing, plot


@pytest.fixture
def doc():
    d = ezdxf.new("R2018", setup=True)
    msp = d.modelspace()
    msp.add_line((5000, 0), (5600, 300))
    msp.add_mtext("NOTA LONGA " * 20, dxfattribs={"char_height": 5, "width": 160, "insert": (5100, 200)})

    blk = d.blocks.new("CARIMBO_DIN")
    blk.add_lwpolyline([(0, 0), (841, 0), (841, 594), (0, 594)], close=True)  # A1 visível
    a0 = blk.add_lwpolyline([(0, 0), (1189, 0), (1189, 841), (0, 841)], close=True)
    a0.dxf.invisible = 1  # estado de visibilidade escondido
    t = blk.add_text("CAPA A0", dxfattribs={"height": 20})
    t.dxf.invisible = 1

    ps = d.layouts.new("FL-01")
    ps.page_setup(size=(841, 594), margins=(0, 0, 0, 0), units="mm")
    dl = ps.dxf_layout.dxf
    dl.plot_type = 4  # janela
    dl.plot_window_x1, dl.plot_window_y1 = 0.86, 14.39
    dl.plot_window_x2, dl.plot_window_y2 = 841.86, 608.39
    ps.add_blockref("CARIMBO_DIN", (0.86, 14.39))
    vp = ps.add_viewport(center=(413, 422), size=(730, 352), view_center_point=(5300, 150), view_height=390)
    vp.dxf.flags = vp.dxf.flags | 0x4000  # display locked
    return d


def _layout(j, name="FL-01"):
    return next(L for L in j["layouts"] if L["name"] == name)


def test_invisiveis_do_bloco_dinamico_nao_aparecem(doc):
    L = _layout(drawing.to_json(doc))
    textos = [e for e in L["entities"] if e.get("text") == "CAPA A0"]
    assert textos == []
    larguras = [round(e["polys"][0][1][0] - e["polys"][0][0][0]) for e in L["entities"]
                if e["type"] == "POLY" and e.get("src") == "LWPOLYLINE"]
    assert 841 in larguras and 1189 not in larguras


def test_folha_e_a_janela_de_plotagem(doc):
    L = _layout(drawing.to_json(doc))
    assert L["sheet"] == pytest.approx([0.86, 14.39, 841.86, 608.39])


def test_viewport_travado_e_mtext_com_largura(doc):
    j = drawing.to_json(doc)
    vp = _layout(j)["viewports"][0]
    assert vp["locked"] is True
    mt = next(e for e in j["entities"] if e["type"] == "MTEXT")
    assert mt["mw"] == 160


def test_svg_do_layout_na_folha_da_janela(doc):
    svg, w, h = plot.svg_page(doc, "FL-01", mono=True)
    assert (round(w), round(h)) == (841, 594)
    assert "<svg" in svg
