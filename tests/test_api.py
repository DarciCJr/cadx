"""Teste ponta a ponta: abre, edita linha/texto, cria, apaga, salva e confere reabrindo.

Rodar na pasta cadx:  python -m pytest tests -q
O caso DWG só roda se o ODA File Converter estiver instalado.
"""
import io
from pathlib import Path

import ezdxf
import pytest
from fastapi.testclient import TestClient

from backend import app as appmod, dwg_io

client = TestClient(appmod.app)


def _sample_dxf(tmp: Path) -> Path:
    doc = ezdxf.new("R2018")
    doc.layers.add("COTAS", color=1)
    msp = doc.modelspace()
    msp.add_line((0, 0), (10, 0))
    msp.add_line((0, 0), (0, 10))
    msp.add_text("ORIGINAL", dxfattribs={"insert": (1, 1), "height": 2.5})
    msp.add_mtext("LINHA 1\\PLINHA 2", dxfattribs={"insert": (1, 8), "char_height": 1})
    msp.add_circle((5, 5), 3)
    msp.add_ellipse((5, 5), major_axis=(4, 0), ratio=0.5)  # só exibição
    p = tmp / "amostra.dxf"
    doc.saveas(p)
    return p


def _open(path: Path) -> dict:
    r = client.post("/api/open", files={"file": (path.name, path.read_bytes())})
    assert r.status_code == 200, r.text
    return r.json()


def _roundtrip(tmp_path: Path, fmt: str):
    src = _sample_dxf(tmp_path)
    if fmt == "dwg":  # gera o DWG de entrada a partir do DXF
        doc = ezdxf.readfile(src)
        dwg = tmp_path / "amostra.dwg"
        dwg_io.save(doc, dwg)
        src = dwg
    d = _open(src)
    ents = d["entities"]
    lines = [e for e in ents if e["type"] == "LINE"]
    text = next(e for e in ents if e["type"] == "TEXT")
    mtext = next(e for e in ents if e["type"] == "MTEXT")
    assert len(lines) == 2 and text["text"] == "ORIGINAL"
    assert mtext["text"] == "LINHA 1\nLINHA 2"
    assert any(e["type"] == "CIRCLE" and e["editable"] and e["radius"] == 3 for e in ents)
    assert any(e["type"] == "POLY" and e["src"] == "ELLIPSE" for e in ents)

    lines[0]["end"] = [20, 5]
    lines[0]["layer"] = "COTAS"
    text["text"] = "EDITADO"
    text["insert"] = [3, 3]
    mtext["text"] = "A\nB\nC"
    changes = {
        "update": [lines[0], text, mtext],
        "delete": [lines[1]["handle"]],
        "add": [{"type": "LINE", "start": [0, 0], "end": [7, 7], "layer": "0"},
                {"type": "TEXT", "insert": [9, 9], "text": "NOVO", "height": 1.5, "layer": "COTAS"}],
        "format": fmt,
    }
    r = client.post(f"/api/save/{d['session']}", json=changes)
    assert r.status_code == 200, r.text
    j = r.json()
    st = j["stats"]
    assert (st["update"], st["delete"], st["add"], st["skipped"]) == (3, 1, 2, [])
    assert j["file"].startswith("amostra_") and j["file"].endswith("." + fmt)

    r = client.get(f"/api/download/{d['session']}")
    out = tmp_path / j["file"]
    out.write_bytes(r.content)
    doc = dwg_io.load(out)
    msp = doc.modelspace()
    got_lines = sorted((tuple(l.dxf.start)[:2], tuple(l.dxf.end)[:2], l.dxf.layer) for l in msp.query("LINE"))
    assert got_lines == [((0, 0), (7, 7), "0"), ((0, 0), (20, 5), "COTAS")]
    texts = {t.dxf.text: (tuple(t.dxf.insert)[:2], t.dxf.layer) for t in msp.query("TEXT")}
    assert texts == {"EDITADO": ((3, 3), "0"), "NOVO": ((9, 9), "COTAS")}
    assert msp.query("MTEXT")[0].plain_text() == "A\nB\nC"
    assert len(msp.query("CIRCLE")) == 1  # o que não foi editado é preservado
    return doc


def test_status():
    assert "dwg" in client.get("/api/status").json()


def test_roundtrip_dxf(tmp_path):
    _roundtrip(tmp_path, "dxf")


@pytest.mark.skipif(not dwg_io.dwg_available(), reason="ODA File Converter não instalado")
def test_roundtrip_dwg(tmp_path):
    doc = _roundtrip(tmp_path, "dwg")
    assert doc.dxfversion == "AC1032"  # mantém a versão de origem (2018)


def _sheet_dxf(tmp: Path) -> Path:
    """Desenho com layout (folha A3), viewport 1:50, cota, hachura e layer desligado."""
    doc = ezdxf.new("R2018", setup=True)
    doc.layers.add("OCULTO").off()
    doc.layers.add("MOBILIA")
    doc.layers.add("TRACO", linetype="DASHED")
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (10000, 0), (10000, 5000), (0, 5000)], close=True)
    msp.add_line((0, 0), (5, 5), dxfattribs={"layer": "OCULTO"})
    msp.add_line((0, 2500), (10000, 2500), dxfattribs={"layer": "TRACO"})
    msp.add_circle((2000, 2000), 300, dxfattribs={"layer": "MOBILIA"})
    msp.add_text("TAG V-7", dxfattribs={"insert": (500, 500), "height": 200, "halign": 1,
                                        "align_point": (500, 500)})
    h = msp.add_hatch()
    h.set_pattern_fill("ANSI31", scale=20)
    h.paths.add_polyline_path([(100, 100), (900, 100), (900, 900), (100, 900)], is_closed=True)
    dim = msp.add_linear_dim(base=(0, -500), p1=(0, 0), p2=(10000, 0))
    dim.render()
    psp = doc.layouts.get("Layout1")
    psp.page_setup(size=(420, 297), margins=(10, 10, 10, 10), units="mm")
    vp = psp.add_viewport(center=(200, 140), size=(220, 120), view_center_point=(5000, 2500),
                          view_height=6000)
    vp.frozen_layers = ["MOBILIA"]
    psp.add_text("A-101", dxfattribs={"insert": (350, 20), "height": 5})
    p = tmp / "folha.dxf"
    doc.saveas(p)
    return p


def test_layout_viewport_e_exibicao(tmp_path):
    d = _open(_sheet_dxf(tmp_path))
    lay = {l["name"]: l for l in d["layers"]}
    assert lay["OCULTO"]["visible"] is False  # começa oculto, mas é enviado
    assert any(e.get("layer") == "OCULTO" for e in d["entities"])
    ents = d["entities"]
    assert any(e["type"] == "LINE" and e.get("lt") == "DASHED" for e in ents)
    assert "DASHED" in d["linetypes"]
    hatch = [e for e in ents if e.get("src") == "HATCH"]
    assert hatch and len(hatch[0]["polys"]) > 10  # linhas do padrão ANSI31, não só o contorno
    assert any(e["type"] in ("POLY", "TEXT", "MTEXT") and not e["editable"] for e in ents)  # cota (bloco)
    circ = next(e for e in ents if e["type"] == "CIRCLE")
    assert circ["center"] == [2000, 2000] and circ["radius"] == 300
    txt = next(e for e in ents if e["type"] == "TEXT" and e["text"] == "TAG V-7")
    assert txt["halign"] == 1 and txt["insert"] == [500, 500]

    (sheet,) = d["layouts"]
    assert sheet["name"] == "Layout1"
    assert sheet["sheet"] and abs((sheet["sheet"][2] - sheet["sheet"][0]) - 420) < 1e-6
    (vp,) = sheet["viewports"]
    assert vp["frozen"] == ["MOBILIA"]
    assert abs(vp["scale"] - 120 / 6000) < 1e-9
    a, b, c, dd, e, f = vp["m"]  # centro da vista no model cai no centro do viewport
    assert abs(a * 5000 + c * 2500 + e - 200) < 1e-6 and abs(b * 5000 + dd * 2500 + f - 140) < 1e-6
    assert any(x["type"] == "TEXT" and x["text"] == "A-101" for x in sheet["entities"])
    assert any(t["type"] == "DIMENSION" for t in d["types"])


def test_rejeita_extensao():
    r = client.post("/api/open", files={"file": ("x.txt", io.BytesIO(b"oi"))})
    assert r.status_code == 400
