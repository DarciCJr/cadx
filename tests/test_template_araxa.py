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


# ---------------------------------------------------------------- excluir layout

def test_excluir_layout(doc):
    drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-02"}]})
    st = drawing.apply_changes(doc, {"deletes": ["FL-01"]})
    assert st["deletes"] == 1
    assert [L["name"] for L in drawing.to_json(doc)["layouts"] if L["name"].startswith("FL")] == ["FL-02"]


def test_excluir_e_reusar_o_nome_e_copiar_do_excluido_no_mesmo_salvar(doc):
    # FL-01 sai, mas antes serve de origem para a cópia que herda o nome FL-01
    drawing.apply_changes(doc, {"deletes": ["FL-01"], "sheets": [{"from": "FL-01", "name": "FL-01"}]})
    j = drawing.to_json(doc)
    L = _layout(j)
    assert L["viewports"] and L["viewports"][0]["locked"]
    assert not any(n.startswith("__cadx") for n in doc.layouts.names())


@pytest.mark.parametrize("dels, msg", [
    (["NAO-EXISTE"], "não existe"),
    (["Model"], "não existe"),
    (["FL-01", "FL-01"], "repetida"),
])
def test_excluir_recusa_pedido_ruim(doc, dels, msg):
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.validate(doc, {"deletes": dels})


def test_nao_exclui_o_ultimo_layout():
    d = ezdxf.new("R2018")
    only = [n for n in d.layouts.names() if n != "Model"]
    with pytest.raises(drawing.ChangeError, match="pelo menos um layout"):
        drawing.validate(d, {"deletes": only})


def test_pdf_de_todas_as_folhas(doc):
    pymupdf = pytest.importorskip("pymupdf")
    drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-02"}]})
    pdf = plot.pdf_all(doc)
    with pymupdf.open(stream=pdf, filetype="pdf") as f:
        n_folhas = len(plot.sheet_names(doc))
        assert f.page_count == n_folhas >= 2
        w, h = f[1].rect.width * 25.4 / 72, f[1].rect.height * 25.4 / 72
        assert (round(w), round(h)) == (841, 594)


def _novo_vp(layout="FL-01", **kw):
    v = {"layout": layout, "center": [700, 450], "width": 200, "height": 120, "view_center": [5300, 150], "view_height": 240}
    v.update(kw)
    return v


def test_viewport_novo_na_folha_existente_e_na_nova(doc):
    n0 = len(list(doc.paperspace("FL-01").viewports()))
    j0 = len(_layout(drawing.to_json(doc))["viewports"])
    st = drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-02"}],
                                     "viewports": [_novo_vp(), _novo_vp("FL-02", view_center=[5000, 0])]})
    assert st["viewports"] == 2
    for name, cx in (("FL-01", 5300), ("FL-02", 5000)):
        vps = list(doc.paperspace(name).viewports())
        assert len(vps) == n0 + 1
        v = vps[-1]
        assert v.dxf.flags & 0x4000 and abs(v.dxf.view_center_point.x - cx) < 1e-9 and abs(v.dxf.width - 200) < 1e-9
    j = drawing.to_json(doc)
    assert len(_layout(j)["viewports"]) == j0 + 1


@pytest.mark.parametrize("bad, msg", [
    (_novo_vp("NAO-EXISTE"), "não existe"),
    (_novo_vp(width=0), "width"),
    (_novo_vp(view_center=[1, "x"]), "view_center"),
    (_novo_vp(layer="LAYER-QUE-NAO-HA"), "layer"),
])
def test_viewport_novo_recusa_pedido_ruim(doc, bad, msg):
    n0 = len(list(doc.paperspace("FL-01").viewports()))
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.apply_changes(doc, {"viewports": [bad]})
    assert len(list(doc.paperspace("FL-01").viewports())) == n0


def test_apagar_viewport_na_folha_e_na_copia(doc):
    j = drawing.to_json(doc)
    h = _layout(j)["viewports"][0]["handle"]
    st = drawing.apply_changes(doc, {"sheets": [{"from": "FL-01", "name": "FL-02"}],
                                     "vpdeletes": [{"layout": "FL-01", "h": h}, {"layout": "FL-02", "h": h}]})
    assert st["vpdeletes"] == 2
    j = drawing.to_json(doc)
    assert _layout(j)["viewports"] == [] and _layout(j, "FL-02")["viewports"] == []


def test_apagar_viewport_recusa_pedido_ruim(doc):
    main = doc.paperspace("FL-01").main_viewport().dxf.handle
    for bad, msg in (({"layout": "FL-01", "h": "FFFF"}, "não está"), ({"layout": "FL-01", "h": main}, "próprio papel")):
        with pytest.raises(drawing.ChangeError, match=msg):
            drawing.apply_changes(doc, {"vpdeletes": [bad]})
    assert len(_layout(drawing.to_json(doc))["viewports"]) == 1


def test_papel_da_folha_editavel(doc):
    """Títulos e notas criados no papel da folha: editar, apagar, mover e inserir (também na folha nova)."""
    ps = doc.paperspace("FL-01")
    tit = ps.add_text("TITULO VELHO", dxfattribs={"height": 5, "insert": (100, 100)})
    lin = ps.add_line((0, 0), (50, 0))
    ins = next(iter(ps.query("INSERT")))
    j = drawing.to_json(doc)
    ents = {e.get("handle"): e for e in _layout(j)["entities"]}
    assert ents[tit.dxf.handle]["editable"] and ents[lin.dxf.handle]["editable"]
    upd = dict(ents[tit.dxf.handle], text="PLANTA GERAL", layout="FL-01")
    st = drawing.apply_changes(doc, {
        "sheets": [{"from": "FL-01", "name": "FL-02"}],
        "update": [upd],
        "delete": [{"layout": "FL-01", "h": lin.dxf.handle}, {"layout": "FL-02", "h": lin.dxf.handle}],
        "add": [{"type": "TEXT", "text": "NOTA 1", "insert": [700, 300], "height": 3, "layout": "FL-02"}],
        "ops": [{"op": "xform", "h": ins.dxf.handle, "m": [1, 0, 0, 1, 10, 0], "layout": "FL-01"}],
    })
    assert st["update"] == 1 and st["delete"] == 2 and st["add"] == 1 and st["ops"] == 1, st
    assert tit.dxf.text == "PLANTA GERAL" and not lin.is_alive and abs(ins.dxf.insert.x - 10.86) < 1e-9
    fl2 = doc.paperspace("FL-02")
    assert [t.dxf.text for t in fl2.query("TEXT")] == ["TITULO VELHO", "NOTA 1"]  # cópia do original + nota nova
    assert not list(fl2.query("LINE")) and not any(e.dxf.text == "NOTA 1" for e in ps.query("TEXT"))
    assert len(doc.modelspace().query("TEXT")) == 0  # nada vazou para o Model


def test_papel_recusa_layout_ou_handle_errado(doc):
    lin = doc.paperspace("FL-01").add_line((0, 0), (50, 0))
    with pytest.raises(drawing.ChangeError, match="layout inexistente"):
        drawing.apply_changes(doc, {"add": [{"type": "LINE", "start": [0, 0], "end": [1, 1], "layout": "FL-99"}]})
    with pytest.raises(drawing.ChangeError, match="não está no layout"):  # handle do papel tratado como de outra folha
        drawing.apply_changes(doc, {"ops": [{"op": "del", "h": lin.dxf.handle, "layout": "Layout1"}]})
    with pytest.raises(drawing.ChangeError, match="model space"):  # sem layout = Model
        drawing.apply_changes(doc, {"ops": [{"op": "del", "h": lin.dxf.handle}]})
    assert lin.is_alive
