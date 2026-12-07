"""Casos da validação independente (Validacao_CADX.pdf, 07/12/2026) + recursos de edição novos.

Cada teste cita o achado (#) da validação que cobre.
"""
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from backend import app as appmod, drawing, dwg_io

client = TestClient(appmod.app)
FIX = Path(__file__).parent / "fixtures"


def _open(path: Path) -> dict:
    r = client.post("/api/open", files={"file": (path.name, path.read_bytes())})
    assert r.status_code == 200, r.text
    return r.json()


def _save(d: dict, **changes):
    changes.setdefault("format", "dxf")
    return client.post(f"/api/save/{d['session']}", json=changes)


def _reopen(d: dict, r) -> ezdxf.document.Drawing:
    assert r.status_code == 200, r.text
    p = appmod.SESSIONS[d["session"]]["last"]
    return ezdxf.readfile(p)


@pytest.fixture
def casos(tmp_path) -> Path:
    doc = ezdxf.new("R2018", setup=True)
    doc.layers.add("A", color=2)
    msp = doc.modelspace()
    # carimbo: bloco com atributos (#1)
    blk = doc.blocks.new("CARIMBO")
    blk.add_lwpolyline([(0, 0), (100, 0), (100, 30), (0, 30)], close=True)
    blk.add_attdef("TITULO", (5, 20), dxfattribs={"height": 3})
    blk.add_attdef("REV", (5, 5), dxfattribs={"height": 3})
    ins = msp.add_blockref("CARIMBO", (200, 0))
    ins.add_auto_attribs({"TITULO": "PLANTA", "REV": "A"})
    msp.add_mtext(r"Diâmetro \S1/2; pol", dxfattribs={"insert": (0, 50), "char_height": 2})  # (#4)
    fit = msp.add_text("FIT", dxfattribs={"height": 2})  # (#5)
    fit.set_placement((0, 60), (20, 60), align=ezdxf.enums.TextEntityAlignment.FIT)
    msp.add_line((0, 0, 15), (10, 0, 15))  # Z=15 (#6)
    msp.add_text("MIRROR", dxfattribs={"insert": (10, 0), "height": 2, "extrusion": (0, 0, -1)})  # (#10)
    msp.add_text("CENTRO", dxfattribs={"height": 2}).set_placement((50, 80), align=ezdxf.enums.TextEntityAlignment.MIDDLE_CENTER)
    msp.add_point((5, 5))
    msp.add_circle((50, 50), 5)
    msp.add_lwpolyline([(0, 100, 1, 1, 0), (10, 100, 1, 1, 0.5), (10, 110, 0, 0, 0)], format="xyseb")
    h = msp.add_hatch(color=3)
    h.paths.add_polyline_path([(60, 0), (80, 0), (80, 20)], is_closed=True)
    dim = msp.add_linear_dim(base=(0, -10), p1=(0, 0), p2=(10, 0))
    dim.render()
    p = tmp_path / "casos.dxf"
    doc.saveas(p)
    return p


def _by(d, **kw):
    return [e for e in d["entities"] if all(e.get(k) == v for k, v in kw.items())]


def test_1_bloco_com_atributos_abre(casos):
    d = _open(casos)
    ins = next(e for e in d["entities"] if e.get("block") == "CARIMBO")
    texts = {e["text"] for e in d["entities"] if e.get("grp") == ins["handle"] and e["type"] == "TEXT"}
    assert {"PLANTA", "A"} <= texts


def test_2_tabela_abre():
    d = _open(FIX / "acad_table_simple.dxf")
    assert any(t["type"] == "ACAD_TABLE" for t in d["types"])
    assert len(d["entities"]) > 0


def test_3_cota_ponto_hachura_exibidos(casos):
    d = _open(casos)
    assert _by(d, type="POINT", handle=next(e["handle"] for e in d["entities"] if e["type"] == "POINT" and not e.get("grp")))
    hatch = _by(d, src="HATCH")
    assert hatch and hatch[0].get("fill")  # sólida = preenchida
    dim = next(t for t in d["types"] if t["type"] == "DIMENSION")
    assert dim["drawn"]
    dh = next(e.dxf.handle for e in ezdxf.readfile(casos).modelspace().query("DIMENSION"))
    assert any(e.get("grp") == dh for e in d["entities"])  # geometria da cota agrupada


def test_4_mtext_movido_mantem_formatacao(casos):
    d = _open(casos)
    mt = _by(d, type="MTEXT")[0]
    mt["insert"] = [5, 55]
    doc = _reopen(d, _save(d, update=[mt]))
    m = doc.modelspace().query("MTEXT")[0]
    assert m.text == r"Diâmetro \S1/2; pol" and tuple(m.dxf.insert)[:2] == (5, 55)


def test_5_texto_fit_movido_mantem_largura(casos):
    d = _open(casos)
    t = _by(d, type="TEXT", text="FIT")[0]
    t["insert"] = [t["insert"][0] + 3, t["insert"][1] + 1]
    doc = _reopen(d, _save(d, update=[t]))
    e = next(x for x in doc.modelspace().query("TEXT") if x.dxf.text == "FIT")
    assert tuple(e.dxf.insert)[:2] == (3, 61) and tuple(e.dxf.align_point)[:2] == (23, 61)


def test_6_linha_mantem_z(casos):
    d = _open(casos)
    ln = _by(d, type="LINE")[0]
    ln["layer"] = "A"
    ln["end"] = [20, 0]
    doc = _reopen(d, _save(d, update=[ln]))
    e = doc.modelspace().query("LINE")[0]
    assert e.dxf.layer == "A" and e.dxf.start.z == 15 and tuple(e.dxf.end) == (20, 0, 15)


@pytest.mark.parametrize("bad", [None, "", "abc", float("nan")])
def test_7_numero_invalido_recusado_sem_alterar(casos, bad):
    d = _open(casos)
    ln = _by(d, type="LINE")[0]
    ok = {"type": "LINE", "start": [0, 0], "end": [1, 1], "layer": "0"}
    ln["end"] = [bad, 0]
    body = {"update": [ln], "add": [ok], "format": "dxf"}
    r = client.post(f"/api/save/{d['session']}", content=__import__("json").dumps(body, allow_nan=True),
                    headers={"Content-Type": "application/json"})
    assert r.status_code == 422, r.text
    msp = appmod.SESSIONS[d["session"]]["doc"].modelspace()
    assert len(msp.query("LINE")) == 1  # a linha boa do mesmo pedido não entrou


def test_8_falha_de_gravacao_nao_duplica(casos, monkeypatch):
    d = _open(casos)
    real = dwg_io.save
    calls = {"n": 0}

    def flaky(doc, path, version=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise OSError("disco cheio")
        return real(doc, path, version)

    monkeypatch.setattr(dwg_io, "save", flaky)
    add = [{"type": "LINE", "start": [0, 0], "end": [9, 9], "layer": "0"}]
    assert _save(d, add=add).status_code == 500
    doc = _reopen(d, _save(d, add=add))
    assert len(doc.modelspace().query("LINE")) == 2  # a original + 1 nova (não 2 novas)


def test_9_10_texto_alinhado_e_espelhado(casos):
    d = _open(casos)
    c = _by(d, text="CENTRO")[0]
    assert (c["halign"], c["valign"]) == (1, 2) and c["insert"] == [50, 80]
    m = _by(d, text="MIRROR")[0]
    assert m["insert"][0] == -10 and m.get("mx") and not m["editable"]


def test_11_tipo_e_espessura_de_linha(tmp_path):
    doc = ezdxf.new(setup=True)
    doc.layers.add("GROSSA", lineweight=50, linetype="DASHED")
    doc.modelspace().add_line((0, 0), (1, 0), dxfattribs={"layer": "GROSSA"})
    p = tmp_path / "lw.dxf"
    doc.saveas(p)
    e = _open(p)["entities"][0]
    assert e["lw"] == 50 and e["lt"] == "DASHED"


def test_13_sessao_liberada(casos):
    d = _open(casos)
    sdir = appmod.SESSIONS[d["session"]]["dir"]
    assert client.delete(f"/api/session/{d['session']}").status_code == 200
    assert d["session"] not in appmod.SESSIONS and not sdir.exists()
    appmod.SESSIONS.clear()


def test_14_apagar_fora_do_model_e_ignorado(casos):
    d = _open(casos)
    doc = appmod.SESSIONS[d["session"]]["doc"]
    in_block = next(iter(doc.blocks.get("CARIMBO"))).dxf.handle
    layer_h = doc.layers.get("A").dxf.handle
    r = _save(d, delete=[in_block, layer_h, "ZZZZ"])
    assert r.status_code == 200 and len(r.json()["stats"]["skipped"]) == 3


def test_nome_de_arquivo_nao_e_html(tmp_path):
    p = tmp_path / "x.dxf"
    ezdxf.new().saveas(p)
    r = client.post("/api/open", files={"file": ("<img src=x onerror=alert(1)>.dxf", p.read_bytes())})
    assert r.status_code == 200, r.text  # nome saneado; a tela o insere como texto (esc)
    assert "<" not in r.json()["filename"]


# ---------------------------------------------------------------- recursos de edição

def test_ops_mover_copiar_espelhar_apagar_qualquer_entidade(casos):
    d = _open(casos)
    ins = next(e for e in d["entities"] if e.get("block") == "CARIMBO")["handle"]
    hatch = _by(d, src="HATCH")[0]["handle"]
    pt = next(e for e in d["entities"] if e["type"] == "POINT" and not e.get("grp"))["handle"]
    ops = [
        {"op": "xform", "h": ins, "m": [1, 0, 0, 1, 10, 5]},           # mover bloco
        {"op": "copy", "h": hatch, "m": [1, 0, 0, 1, 0, 100], "id": "new-c1"},
        {"op": "xform", "h": "new-c1", "m": [-1, 0, 0, 1, 0, 0]},       # espelhar a cópia em X
        {"op": "del", "h": pt},
        {"op": "layer", "h": hatch, "layer": "A"},
    ]
    r = _save(d, ops=ops)
    doc = _reopen(d, r)
    assert r.json()["stats"]["ops"] == 5
    assert doc.modelspace().query("HATCH")[0].dxf.layer == "A"
    msp = doc.modelspace()
    i = msp.query("INSERT")[0]
    assert tuple(i.dxf.insert)[:2] == (210, 5)
    assert {a.dxf.tag: a.dxf.text for a in i.attribs} == {"TITULO": "PLANTA", "REV": "A"}
    assert len(msp.query("HATCH")) == 2 and len(msp.query("POINT")) == 0


def test_op_invalida_recusa_tudo(casos):
    d = _open(casos)
    r = _save(d, add=[{"type": "LINE", "start": [0, 0], "end": [1, 1], "layer": "0"}],
              ops=[{"op": "xform", "h": "FFFFF", "m": [1, 0, 0, 1, 0, 0]}])
    assert r.status_code == 422
    assert len(appmod.SESSIONS[d["session"]]["doc"].modelspace().query("LINE")) == 1


def test_criar_e_editar_circulo_arco_polilinha_cota_layer(casos):
    d = _open(casos)
    circ = _by(d, type="CIRCLE")[0]
    circ["radius"] = 8
    pl = _by(d, type="LWPOLYLINE")[0]
    assert pl["points"][1] == [10, 100, 0.5]
    pl["points"][2] = [20, 110, 0]
    add = [
        {"type": "ARC", "center": [0, 0], "radius": 3, "start_angle": 0, "end_angle": 90, "layer": "NOVO"},
        {"type": "LWPOLYLINE", "points": [[0, 0], [5, 0], [5, 5]], "closed": True, "layer": "NOVO"},
        {"type": "DIMENSION", "p1": [0, 0], "p2": [30, 0], "base": [0, -20], "layer": "NOVO"},
        {"type": "CIRCLE", "center": [1, 1], "radius": 1, "layer": "0"},
    ]
    r = _save(d, update=[circ, pl], add=add, layers=[{"name": "NOVO", "color": 4}])
    doc = _reopen(d, r)
    msp = doc.modelspace()
    assert doc.layers.get("NOVO").color == 4
    assert sorted(c.dxf.radius for c in msp.query("CIRCLE")) == [1, 8]
    old = next(p for p in msp.query("LWPOLYLINE") if not p.closed)
    assert old.get_points("xyseb")[0][2:4] == (1, 1)  # largura preservada
    assert old.get_points("xy")[2] == (20, 110)
    assert len(msp.query("ARC")) == 1 and len(msp.query("DIMENSION")) == 2
    assert abs(msp.query('DIMENSION[layer=="NOVO"]')[0].get_measurement() - 30) < 1e-9


def test_plot_pdf_e_extracao_csv(casos):
    d = _open(casos)
    r = client.get(f"/api/plot/{d['session']}?layout=Model")
    assert r.status_code == 200 and r.content[:4] == b"%PDF"
    assert client.get(f"/api/plot/{d['session']}?layout=NaoExiste").status_code == 404
    r = client.get(f"/api/extract/{d['session']}?kind=attribs")
    lines = r.content.decode("utf-8-sig").splitlines()
    assert lines[0] == "bloco;handle;layer;x;y;TITULO;REV" and lines[1].endswith(";PLANTA;A")
    for kind in ("blocks", "texts", "layers"):
        assert client.get(f"/api/extract/{d['session']}?kind={kind}").status_code == 200
