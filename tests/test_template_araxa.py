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


# ---------------------------------------------------------------- duplicar layout

def test_duplicar_layout_copia_folha_carimbo_e_viewport(doc):
    st = drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-03"}]})
    assert st["sheets"] == 1 and st["skipped"] == []
    j = drawing.to_json(doc)
    a, b = _layout(j), _layout(j, "FL-03")
    assert b["sheet"] == pytest.approx(a["sheet"])
    assert len(b["entities"]) == len(a["entities"])
    assert [(v["locked"], v["scale"]) for v in b["viewports"]] == [(v["locked"], v["scale"]) for v in a["viewports"]]
    assert [L["name"] for L in j["layouts"]][-1] == "FL-03"  # entra no fim das abas
    assert doc.layouts.get("FL-03").dxf_layout.dxf.plot_type == 4


def test_duplicar_em_cadeia_no_mesmo_salvar(doc):
    drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-02"}, {"from": "FL-02", "name": "FL-03"}]})
    assert {"FL-01", "FL-02", "FL-03"} <= set(doc.layouts.names())


@pytest.mark.parametrize("op, msg", [
    ({"from": "FL-01", "name": "fl-01"}, "já existe"),          # repetido (sem diferenciar maiúsculas)
    ({"from": "FL-01", "name": "Model"}, "já existe"),
    ({"from": "FL-01", "name": "  "}, "vazio"),
    ({"from": "FL-01", "name": "A/B"}, "proibido"),
    ({"from": "Model", "name": "X"}, "origem"),                  # model não vira layout
    ({"from": "NAO-EXISTE", "name": "X"}, "origem"),
])
def test_duplicar_recusa_pedido_ruim_sem_mexer_no_documento(doc, op, msg):
    antes = sorted(doc.layouts.names())
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.apply_changes(doc, {"sheets": [op], "add": [{"type": "LINE", "start": [0, 0], "end": [1, 1]}]})
    assert sorted(doc.layouts.names()) == antes  # tudo ou nada
    assert len(doc.modelspace().query("LINE")) == 1


def test_duplicar_tem_limite_por_gravacao(doc):
    ops = [{"from": "FL-01", "name": f"N{i}"} for i in range(drawing.MAX_NEW_LAYOUTS + 1)]
    with pytest.raises(drawing.ChangeError, match="no máximo"):
        drawing.validate(doc, {"sheets": ops})


# ---------------------------------------------------------------- reenquadrar viewport (folha nova mostra outra região)

def _vp(j, name="FL-01"):
    return _layout(j, name)["viewports"][0]


def test_reenquadrar_viewport_grava_centro_escala_e_trava(doc):
    h = _vp(drawing.to_json(doc))["handle"]
    doc.layouts.get("FL-01").viewports()[1].dxf.flags = 0  # destravado
    drawing.apply_changes(doc, {"views": [{"layout": "FL-01", "h": h, "center": [7000, 500], "height": 200}]})
    v = _vp(drawing.to_json(doc))
    m = v["m"]  # model (7000,500) cai no centro do viewport, escala = altura do viewport / altura da vista
    assert [m[0] * 7000 + m[2] * 500 + m[4], m[1] * 7000 + m[3] * 500 + m[5]] == pytest.approx(v["center"])
    assert v["scale"] == pytest.approx(352 / 200)
    assert v["locked"] is True


def test_duplicar_e_reenquadrar_no_mesmo_salvar_mexe_so_na_copia(doc):
    h = _vp(drawing.to_json(doc))["handle"]  # a tela manda o handle do original para o layout novo
    st = drawing.apply_changes(doc, {
        "sheets": [{"from": "FL-01", "name": "FL-03"}, {"from": "FL-03", "name": "FL-04"}],
        "views": [{"layout": "FL-03", "h": h, "center": [7000, 500], "height": 200},
                  {"layout": "FL-04", "h": h, "center": [9000, 500], "height": 100}]})
    assert st["views"] == 2 and st["skipped"] == []
    j = drawing.to_json(doc)
    assert _vp(j)["scale"] == pytest.approx(352 / 390)  # original intacto
    assert _vp(j, "FL-03")["scale"] == pytest.approx(352 / 200)
    assert _vp(j, "FL-04")["scale"] == pytest.approx(352 / 100)


@pytest.mark.parametrize("bad, msg", [
    ({"layout": "FL-01", "h": "FFFF", "center": [0, 0], "height": 10}, "não está no layout"),
    ({"layout": "FL-01", "h": None, "center": [0, 0], "height": 10}, "formato"),
    ({"layout": "FL-01", "h": "@", "center": [0, "x"], "height": 10}, "centro"),
    ({"layout": "FL-01", "h": "@", "center": [0, 0], "height": 0}, "altura"),
])
def test_reenquadrar_recusa_pedido_ruim(doc, bad, msg):
    if bad["h"] == "@":
        bad = {**bad, "h": _vp(drawing.to_json(doc))["handle"]}
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.validate(doc, {"views": [bad]})


def test_viewport_girado_nao_e_reenquadrado(doc):
    vp = doc.layouts.get("FL-01").viewports()[1]
    vp.dxf.view_twist_angle = 30
    with pytest.raises(drawing.ChangeError, match="girado"):
        drawing.validate(doc, {"views": [{"layout": "FL-01", "h": vp.dxf.handle, "center": [0, 0], "height": 10}]})


def test_viewport_com_status_zero_de_layout_nao_aberto_aparece(doc):
    # AutoCAD grava status 0 / id 0 nos viewports dos layouts que não estavam abertos ao salvar
    for v in doc.layouts.get("FL-01").viewports():
        v.dxf.status, v.dxf.id = 0, 0
    L = _layout(drawing.to_json(doc))
    assert len(L["viewports"]) == 1 and L["viewports"][0]["locked"] is True
    off = doc.layouts.get("FL-01").add_viewport(center=(100, 100), size=(50, 50), view_center_point=(0, 0), view_height=50)
    for v in doc.layouts.get("FL-01").viewports():
        v.dxf.status, v.dxf.id = 0, 0
    off.dxf.flags = drawing.VP_OFF  # desligado de verdade continua fora
    assert len(_layout(drawing.to_json(doc))["viewports"]) == 1
