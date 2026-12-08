"""Painel Carimbo (atributos do papel), logo do cliente e importar model — DXF sintético no formato do modelo padrão."""
import ezdxf
import pytest

from backend import drawing


def _carimbo_def(d):
    b = d.blocks.new("CARIMBO")
    b.add_lwpolyline([(-190, 0), (0, 0), (0, 100), (-190, 100)], close=True)
    for i, tag in enumerate(("NOME_PROJETO", "TÍTULO", "N", "N_ARAXA")):
        b.add_attdef(tag, (-180, 90 - 10 * i), dxfattribs={"height": 2.5})
    b.add_attdef("OCULTO", (-180, 10), dxfattribs={"height": 2.5, "flags": 1})  # invisível: fora do painel
    r = d.blocks.new("REVISAO")
    for i, tag in enumerate(("REV", "DESCR")):
        r.add_attdef(tag, (10 * i, 0), dxfattribs={"height": 2})
    lg = d.blocks.new(drawing.LOGO_BLOCK)
    if "Defpoints" not in d.layers:
        d.layers.add("Defpoints")
    lg.add_lwpolyline([(0, 0), (64, 0), (64, 16), (0, 16)], close=True, dxfattribs={"layer": "Defpoints"})
    lg.add_text("LOGO DO CLIENTE", height=2.5, dxfattribs={"layer": "Defpoints"})


def _folha(d, name, n):
    ps = d.layouts.new(name)
    ps.page_setup(size=(841, 594), margins=(0, 0, 0, 0), units="mm")
    ps.add_blockref("CARIMBO", (841, 0)).add_auto_attribs(
        {"NOME_PROJETO": "NOME DO PROJETO", "TÍTULO": f"TÍTULO {n}", "N": f"{n:02d}", "N_ARAXA": "XXXX", "OCULTO": "x"})
    for k, y in enumerate((90, 80)):  # duas linhas da tabela de revisões; a de cima é a linha 0
        ps.add_blockref("REVISAO", (500, y)).add_auto_attribs({"REV": "0A" if k == 0 else "", "DESCR": ""})
    ps.add_blockref(drawing.LOGO_BLOCK, (716, 33))
    return ps


@pytest.fixture
def doc():
    d = ezdxf.new("R2018", setup=True)
    _carimbo_def(d)
    _folha(d, "01", 1)
    _folha(d, "02", 2)
    return d


def _L(j, name):
    return next(L for L in j["layouts"] if L["name"] == name)


def _f(L, tag, kind="carimbo", row=0):
    return next(f for f in L["fields"] if f["tag"] == tag and f["kind"] == kind and f["row"] == row)


def test_campos_visiveis_do_carimbo_e_revisoes(doc):
    L = _L(drawing.to_json(doc), "02")
    tags = [(f["kind"], f["row"], f["tag"]) for f in L["fields"]]
    assert ("carimbo", 0, "TÍTULO") in tags and ("carimbo", 0, "OCULTO") not in tags
    assert ("REVISAO", 0, "REV") in tags and ("REVISAO", 1, "REV") in tags
    assert _f(L, "REV", "REVISAO", 0)["value"] == "0A"  # linha de cima = 0
    assert _f(L, "N")["value"] == "02" and L["logo"] is True
    # o texto desenhado do atributo leva o tag (a tela troca o texto ao editar)
    assert any(e.get("tag") == "TÍTULO" and e["text"] == "TÍTULO 2" for e in L["entities"])


def test_editar_campo_em_uma_folha_e_em_todas(doc):
    j = drawing.to_json(doc)
    ops = [{"layout": n, "h": _f(_L(j, n), "NOME_PROJETO")["h"], "tag": "NOME_PROJETO", "value": "BESS NOVO"} for n in ("01", "02")]
    ops.append({"layout": "02", "h": _f(_L(j, "02"), "TÍTULO")["h"], "tag": "TÍTULO", "value": "UNIFILAR\nGERAL"})
    st = drawing.apply_changes(doc, {"attribs": ops})
    assert st["attribs"] == 3
    j = drawing.to_json(doc)
    assert [_f(_L(j, n), "NOME_PROJETO")["value"] for n in ("01", "02")] == ["BESS NOVO", "BESS NOVO"]
    assert _f(_L(j, "02"), "TÍTULO")["value"] == "UNIFILAR GERAL"  # atributo de 1 linha: quebra vira espaço
    assert _f(_L(j, "01"), "TÍTULO")["value"] == "TÍTULO 1"


def test_editar_campo_da_folha_duplicada_no_mesmo_salvar(doc):
    j = drawing.to_json(doc)
    h = _f(_L(j, "02"), "N")["h"]  # a tela manda o handle do original para a cópia
    drawing.apply_changes(doc, {"sheets": [{"from": "02", "name": "03"}],
                                "attribs": [{"layout": "03", "h": h, "tag": "N", "value": "03"}]})
    j = drawing.to_json(doc)
    assert _f(_L(j, "03"), "N")["value"] == "03" and _f(_L(j, "02"), "N")["value"] == "02"


@pytest.mark.parametrize("op, msg", [
    ({"layout": "02", "h": "FFFF", "tag": "N", "value": "1"}, "não encontrado"),
    ({"layout": "02", "h": "@", "tag": "NAO_EXISTE", "value": "1"}, "não encontrado"),
    ({"layout": "02", "h": "@", "tag": "N", "value": "a\x07b"}, "controle"),
    ({"layout": "02", "h": "@", "tag": "N", "value": 5}, "formato"),
])
def test_campo_invalido_recusado(doc, op, msg):
    if op["h"] == "@":
        op = {**op, "h": _f(_L(drawing.to_json(doc), "02"), "N")["h"]}
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.validate(doc, {"attribs": [op]})


def _logo():
    # 4×2 px: metade vermelha, metade azul
    return {"w": 4, "h": 2, "rects": [[0xFF0000, 0, 0, 2, 2], [0x0000FF, 2, 0, 2, 2]]}


def test_logo_vira_hachura_dentro_da_moldura_em_todas_as_folhas(doc):
    st = drawing.apply_changes(doc, {"logo": _logo()})
    assert st["logo"] == 1
    blk = doc.blocks.get(drawing.LOGO_BLOCK)
    hs = blk.query("HATCH")
    assert len(hs) == 2 and not blk.query("TEXT")  # texto-guia sai, moldura (Defpoints) fica
    assert len(blk.query("LWPOLYLINE")) == 1
    from ezdxf import bbox
    b = bbox.extents(hs)
    assert 0 <= b.extmin.x and b.extmax.x <= 64 and 0 <= b.extmin.y and b.extmax.y <= 16
    assert b.size.x / b.size.y == pytest.approx(2)  # proporção da imagem mantida
    drawing.apply_changes(doc, {"logo": _logo()})  # trocar de novo: não acumula
    assert len(doc.blocks.get(drawing.LOGO_BLOCK).query("HATCH")) == 2


@pytest.mark.parametrize("logo, msg", [
    ({"w": 4, "h": 2, "rects": []}, "vazia"),
    ({"w": 4, "h": 2, "rects": [[0, 3, 0, 2, 1]]}, "fora"),
    ({"w": 0, "h": 2, "rects": [[0, 0, 0, 1, 1]]}, "tamanho"),
    ({"w": 4, "h": 2, "rects": [[0, 0, 0, 1]]}, "inválido"),
])
def test_logo_invalido_recusado(doc, logo, msg):
    with pytest.raises(drawing.ChangeError, match=msg):
        drawing.validate(doc, {"logo": logo})


def test_logo_sem_espaco_no_desenho():
    d = ezdxf.new("R2018")
    with pytest.raises(drawing.ChangeError, match="modelo padrão"):
        drawing.validate(d, {"logo": _logo()})


def test_importar_model_traz_entidades_blocos_e_layers(doc):
    src = ezdxf.new("R2018")
    src.layers.add("ELE-CABO", color=3)
    sb = src.blocks.new("DISJUNTOR")
    sb.add_circle((0, 0), 1)
    msp = src.modelspace()
    msp.add_line((0, 0), (100, 0), dxfattribs={"layer": "ELE-CABO"})
    msp.add_blockref("DISJUNTOR", (50, 0))
    antes = sorted(doc.layouts.names())
    n = drawing.import_model(doc, src)
    assert n == 2
    assert "ELE-CABO" in doc.layers and "DISJUNTOR" in doc.blocks
    assert {e.dxftype() for e in doc.modelspace()} == {"LINE", "INSERT"}
    assert sorted(doc.layouts.names()) == antes  # layouts do destino intactos (os da origem não vêm)


def test_pdf_nao_plota_layer_nao_plotavel_e_mantem_logo_colorido(doc):
    from types import SimpleNamespace
    from backend import plot

    doc.layers.add("AVISO").dxf.plot = 0
    rule = plot._plot_rules(doc, mono=True)
    ins = doc.layouts.get("01").query("INSERT")[0]
    for layer, in_logo, visible, black in [("AVISO", False, False, None), ("Defpoints", False, False, None),
                                           ("0", False, True, True), ("0", True, True, False)]:
        e = SimpleNamespace(source_block_reference=SimpleNamespace(dxf=SimpleNamespace(name=drawing.LOGO_BLOCK), source_block_reference=None) if in_logo else None)
        pr = SimpleNamespace(layer=layer, is_visible=True, color="#ff0000")
        rule(e, pr)
        assert pr.is_visible is visible
        if visible:
            assert (pr.color == "#000000") is black
