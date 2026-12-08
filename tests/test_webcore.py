"""Motor da versão web (backend/webcore.py): o mesmo código roda no Pyodide, dentro do navegador."""
import base64
import io
import json

import ezdxf
import pytest

from backend import drawing, webcore


def _reabrir(b64: str, tmp_path):
    f = tmp_path / "salvo.dxf"
    f.write_bytes(base64.b64decode(b64))
    return ezdxf.readfile(f)


def _dxf_bytes() -> bytes:
    doc = ezdxf.new("R2018", setup=True)
    msp = doc.modelspace()
    msp.add_line((0, 0), (10, 0))
    blk = doc.blocks.new("TAG")
    blk.add_attdef("NUM", (0, 0), dxfattribs={"height": 1})
    msp.add_blockref("TAG", (5, 5)).add_auto_attribs({"NUM": "B-01"})
    s = io.StringIO()
    doc.write(s)
    return s.getvalue().encode("utf-8")


def test_abrir_editar_salvar_plotar_extrair(tmp_path):
    d = json.loads(webcore.open_bytes("../obra<1>.dxf", _dxf_bytes()))
    assert d["filename"] == "obra_1_.dxf"  # nome saneado
    line = next(e for e in d["entities"] if e["type"] == "LINE")
    line["end"] = [20, 0]
    ins = next(e for e in d["entities"] if e.get("block") == "TAG")
    r = json.loads(webcore.save(json.dumps({"update": [line], "ops": [{"op": "xform", "h": ins["grp"], "m": [1, 0, 0, 1, 100, 0]}], "format": "dxf"})))
    assert r["file"].startswith("obra_1__") and r["file"].endswith(".dxf")
    assert r["stats"]["update"] == 1 and r["stats"]["ops"] == 1
    doc = _reabrir(r["b64"], tmp_path)
    assert doc.modelspace().query("LINE")[0].dxf.end.x == pytest.approx(20)
    blk = doc.modelspace().query("INSERT")[0]
    assert blk.dxf.insert.x == pytest.approx(105) and blk.attribs[0].dxf.text == "B-01"
    p = json.loads(webcore.plot_svg("Model"))
    assert "<svg" in p["svg"][:200] and (p["w"], p["h"]) == (420, 297)
    c = json.loads(webcore.extract("attribs"))
    assert c["csv"].startswith("﻿bloco;handle;layer;x;y;NUM") and "B-01" in c["csv"]
    webcore.close()


def test_edicao_invalida_nao_altera_nada(tmp_path):
    d = json.loads(webcore.open_bytes("a.dxf", _dxf_bytes()))
    line = next(e for e in d["entities"] if e["type"] == "LINE")
    line["end"] = [None, 0]
    with pytest.raises(drawing.ChangeError):
        webcore.save(json.dumps({"update": [line]}))
    r = json.loads(webcore.save(json.dumps({})))
    doc = _reabrir(r["b64"], tmp_path)
    assert doc.modelspace().query("LINE")[0].dxf.end.x == pytest.approx(10)
    webcore.close()


def test_extensao_recusada():
    with pytest.raises(ValueError):
        webcore.open_bytes("x.pdf", b"%PDF")


def test_importar_model_na_versao_web(tmp_path):
    webcore.open_bytes("modelo.dxf", _dxf_bytes())
    src = ezdxf.new("R2018")
    src.layers.add("UNIFILAR", color=3)
    src.modelspace().add_circle((50, 50), 5, dxfattribs={"layer": "UNIFILAR"})
    s = io.StringIO()
    src.write(s)
    r = json.loads(webcore.import_model("unifilar.dxf", s.getvalue().encode("utf-8")))
    assert r["imported"] == 1 and r["file"].startswith("modelo_")
    doc = _reabrir(r["b64"], tmp_path)
    assert len(doc.modelspace().query("CIRCLE")) == 1 and "UNIFILAR" in doc.layers
    assert len(doc.modelspace().query("LINE")) == 1  # o que já estava continua
