"""Motor da versão web: as mesmas operações da API (app.py), sem servidor.

Roda dentro do navegador (Pyodide, num Web Worker). O arquivo do usuário fica no sistema de arquivos
em memória do Pyodide e nunca sai do computador dele. Também roda em CPython: é testado no pytest.

Funções recebem e devolvem texto JSON (fácil de passar entre Python e JavaScript).
DWG passa pelo dwg_io como na versão local; sem conversor DWG no navegador, a versão web trabalha com DXF.
"""
from __future__ import annotations

import base64
import json
import re
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from . import drawing, dwg_io

_S: dict = {}  # um desenho aberto por aba


def _stamp() -> str:
    return f"{datetime.now():%Y%m%d_%H%M}"


def _clean_name(name: str) -> str:
    return re.sub(r"[<>:\"/\|?*\x00-\x1f&']", "_", Path(name or "desenho.dxf").name).strip(" .") or "desenho.dxf"


def status() -> str:
    return json.dumps({"dwg": dwg_io.dwg_available(), "web": True})


def open_bytes(name: str, data: bytes) -> str:
    name = _clean_name(name)
    if Path(name).suffix.lower() not in (".dwg", ".dxf"):
        raise ValueError("Envie um arquivo .dwg ou .dxf")
    close()
    work = Path(tempfile.mkdtemp(prefix="cadx_"))
    src = work / name
    src.write_bytes(bytes(data))
    try:
        doc = dwg_io.load(src)
        out = drawing.to_json(doc)
    except Exception as exc:
        shutil.rmtree(work, ignore_errors=True)
        raise ValueError(f"Falha ao abrir {name}: {exc}") from exc
    _S.update(doc=doc, name=name, dir=work, state=src)
    out.update(session="web", filename=name)
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def save(changes_json: str) -> str:
    """Valida e aplica o diff; grava cópia <nome>_AAAAMMDD_HHMM; devolve o arquivo em base64."""
    doc = _S["doc"]
    changes = json.loads(changes_json)
    fmt = changes.pop("format", "dxf")
    for k in ("update", "delete", "add", "ops", "layers", "sheets", "views", "viewports", "vpdeletes", "attribs", "deletes"):
        changes.setdefault(k, [])
    drawing.validate(doc, changes)  # ChangeError: nada aplicado
    ext = ".dwg" if fmt == "dwg" and dwg_io.dwg_available() else ".dxf"
    out = _S["dir"] / f"{Path(_S['name']).stem}_{_stamp()}{ext}"
    try:
        stats = drawing.apply_changes(doc, changes)
        dwg_io.save(doc, out)
        data = drawing.to_json(doc)
    except Exception:
        try:  # transação: volta ao último estado bom
            _S["doc"] = dwg_io.load(_S["state"])
        except Exception:
            pass
        raise
    _S["state"] = out
    data.update(session="web", filename=_S["name"])
    return json.dumps({"file": out.name, "stats": stats, "drawing": data,
                       "b64": base64.b64encode(out.read_bytes()).decode("ascii")},
                      ensure_ascii=False, separators=(",", ":"))


def import_model(name: str, data: bytes, fmt: str = "dxf") -> str:
    """Copia o model de outro DXF para o desenho aberto; grava cópia <nome>_AAAAMMDD_HHMM (base64)."""
    name = _clean_name(name)
    if Path(name).suffix.lower() not in (".dwg", ".dxf"):
        raise ValueError("Envie um arquivo .dwg ou .dxf")
    tmp = _S["dir"] / f"_import{Path(name).suffix.lower()}"
    tmp.write_bytes(bytes(data))
    try:
        src = dwg_io.load(tmp)
    finally:
        tmp.unlink(missing_ok=True)
    ext = ".dwg" if fmt == "dwg" and dwg_io.dwg_available() else ".dxf"
    out = _S["dir"] / f"{Path(_S['name']).stem}_{_stamp()}{ext}"
    try:
        n = drawing.import_model(_S["doc"], src)
        dwg_io.save(_S["doc"], out)
        res = drawing.to_json(_S["doc"])
    except Exception:
        try:
            _S["doc"] = dwg_io.load(_S["state"])
        except Exception:
            pass
        raise
    _S["state"] = out
    res.update(session="web", filename=_S["name"])
    return json.dumps({"file": out.name, "imported": n, "source": name, "drawing": res,
                       "b64": base64.b64encode(out.read_bytes()).decode("ascii")},
                      ensure_ascii=False, separators=(",", ":"))


_FONTS_READY = False


def use_fonts(folder: str) -> None:
    """No navegador não há fontes do sistema: registra as fontes que acompanham o site (DejaVu Sans)."""
    global _FONTS_READY
    from ezdxf.fonts import fonts

    fonts.font_manager.clear()
    fonts.font_manager.build([folder], support_dirs=False)
    _FONTS_READY = True


def plot_svg(layout: str = "Model", mono: bool = True) -> str:
    from . import plot  # addon de desenho (precisa do Pillow): só carregado ao plotar

    svg, w, h = plot.svg_page(_S["doc"], layout, mono)
    return json.dumps({"svg": svg, "w": w, "h": h, "file": f"{Path(_S['name']).stem}_{layout}_{_stamp()}.pdf"})


def sheet_names() -> str:
    """Layouts na ordem das abas, para o PDF de todas as folhas (o navegador junta as páginas)."""
    names = [n for n in _S["doc"].layouts.names_in_taborder() if n.lower() != "model"]
    return json.dumps({"names": names, "file": f"{Path(_S['name']).stem}_FOLHAS_{_stamp()}.pdf"}, ensure_ascii=False)


def extract(kind: str) -> str:
    return json.dumps({"csv": drawing.extract_csv(_S["doc"], kind),
                       "file": f"{Path(_S['name']).stem}_{kind}_{_stamp()}.csv"}, ensure_ascii=False)


def close() -> None:
    if _S.get("dir"):
        shutil.rmtree(_S["dir"], ignore_errors=True)
    _S.clear()
