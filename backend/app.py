"""Servidor local do CADX: abre DWG/DXF, recebe edições e grava DWG/DXF.

Rodar:  python -m uvicorn backend.app:app --port 8765   (na pasta cadx)
"""
from __future__ import annotations

import re
import shutil
import tempfile
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import drawing, dwg_io, plot

ROOT = Path(__file__).resolve().parent.parent
WORK = Path(tempfile.gettempdir()) / "cadx_sessions"
WORK.mkdir(exist_ok=True)
SESSION_TTL = 4 * 3600   # sessão parada há mais de 4 h é liberada
MAX_SESSIONS = 12        # acima disso, libera as mais antigas

ODAFC = dwg_io.setup()
app = FastAPI(title="CADX")
app.add_middleware(GZipMiddleware, minimum_size=2048)

# sessão = desenho aberto em memória (protótipo local: 1 processo, sem persistência)
SESSIONS: dict[str, dict] = {}
LOCK = threading.Lock()


def _drop(sid: str) -> None:
    s = SESSIONS.pop(sid, None)
    if s:
        shutil.rmtree(s["dir"], ignore_errors=True)


def _cleanup() -> None:
    now = time.time()
    with LOCK:
        for sid in [k for k, s in SESSIONS.items() if now - s["used"] > SESSION_TTL]:
            _drop(sid)
        for sid in sorted(SESSIONS, key=lambda k: SESSIONS[k]["used"])[:max(0, len(SESSIONS) - MAX_SESSIONS)]:
            _drop(sid)
        # pastas órfãs (servidor reiniciado) com mais de 1 dia
        for d in WORK.iterdir():
            if d.is_dir() and d.name not in SESSIONS and now - d.stat().st_mtime > 86400:
                shutil.rmtree(d, ignore_errors=True)


def _session(sid: str) -> dict:
    s = SESSIONS.get(sid)
    if not s:
        raise HTTPException(404, "Sessão expirada: abra o arquivo novamente.")
    s["used"] = time.time()
    return s


@app.get("/api/status")
def status():
    return {"dwg": dwg_io.dwg_available(), "odafc": ODAFC, "sessions": len(SESSIONS)}


@app.post("/api/open")
async def open_file(file: UploadFile):
    _cleanup()
    # nome saneado: só o nome (sem pasta) e sem caracteres proibidos no Windows / perigosos em HTML
    name = re.sub(r"[<>:\"/\\|?*\x00-\x1f&']", "_", Path(file.filename or "desenho.dwg").name).strip(" .") or "desenho.dwg"
    if Path(name).suffix.lower() not in (".dwg", ".dxf"):
        raise HTTPException(400, "Envie um arquivo .dwg ou .dxf")
    sid = uuid.uuid4().hex[:12]
    sdir = WORK / sid
    sdir.mkdir()
    src = sdir / name
    with src.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        doc = dwg_io.load(src)
        data = drawing.to_json(doc)
    except Exception as exc:
        shutil.rmtree(sdir, ignore_errors=True)
        raise HTTPException(422, f"Falha ao abrir {name}: {exc}")
    # state = último estado bom em disco (para restaurar se uma gravação falhar)
    SESSIONS[sid] = {"doc": doc, "name": name, "dir": sdir, "state": src, "used": time.time()}
    data.update(session=sid, filename=name)
    return JSONResponse(data)


@app.delete("/api/session/{sid}")
def close_session(sid: str):
    with LOCK:
        _drop(sid)
    return {"ok": True}


class SaveRequest(BaseModel):
    update: list[dict] = []
    delete: list[str] = []
    add: list[dict] = []
    ops: list[dict] = []
    layers: list[dict] = []
    deletes: list[str] = []  # layouts excluídos (nomes)
    sheets: list[dict] = []  # layouts novos: [{"from": "FL-01", "name": "FL-03"}]
    views: list[dict] = []
    viewports: list[dict] = []
    vpdeletes: list[dict] = []  # viewports apagados: [{"layout", "h"}]  # viewports novos: [{"layout", "center", "width", "height", "view_center", "view_height", "layer"}]
    attribs: list[dict] = []  # campos do carimbo: [{"layout", "h", "tag", "value"}]
    logo: dict | None = None  # logo do cliente vetorizado: {"w", "h", "rects": [[cor, x, y, w, h]]}  # reenquadrar viewport: [{"layout", "h", "center", "height"}]
    format: str = "dwg"  # dwg | dxf


@app.post("/api/save/{sid}")
def save(sid: str, req: SaveRequest):
    s = _session(sid)
    doc = s["doc"]
    changes = req.model_dump()
    try:
        drawing.validate(doc, changes)
    except drawing.ChangeError as exc:  # entrada inválida: documento intacto
        raise HTTPException(422, f"Edição recusada, nada foi aplicado: {exc}")
    stem = Path(s["name"]).stem
    ext = ".dxf" if req.format == "dxf" else ".dwg"
    # nunca sobrescreve o original: <nome>_AAAAMMDD_HHMM.<ext>
    out = s["dir"] / f"{stem}_{datetime.now():%Y%m%d_%H%M}{ext}"
    try:
        stats = drawing.apply_changes(doc, changes)
        dwg_io.save(doc, out)
        data = drawing.to_json(doc)
    except Exception as exc:
        # transação: volta ao último estado bom, para um novo "Salvar" não duplicar nada
        try:
            s["doc"] = dwg_io.load(s["state"])
        except Exception:
            pass
        raise HTTPException(500, f"Falha ao gravar (nada foi alterado no desenho aberto): {exc}")
    s["last"] = s["state"] = out
    return {"file": out.name, "stats": stats, "drawing": data}


@app.post("/api/import/{sid}")
async def import_model(sid: str, file: UploadFile, format: str = "dwg"):
    """Copia o model de outro DWG/DXF para o desenho aberto e grava a cópia <nome>_AAAAMMDD_HHMM."""
    s = _session(sid)
    name = re.sub(r"[<>:\"/\\|?*\x00-\x1f&']", "_", Path(file.filename or "origem.dwg").name).strip(" .") or "origem.dwg"
    if Path(name).suffix.lower() not in (".dwg", ".dxf"):
        raise HTTPException(400, "Envie um arquivo .dwg ou .dxf")
    tmp = s["dir"] / f"_import_{uuid.uuid4().hex[:6]}{Path(name).suffix.lower()}"
    with tmp.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    try:
        src = dwg_io.load(tmp)
    except Exception as exc:
        raise HTTPException(422, f"Falha ao abrir {name}: {exc}")
    finally:
        tmp.unlink(missing_ok=True)
    out = s["dir"] / f"{Path(s['name']).stem}_{datetime.now():%Y%m%d_%H%M}{'.dxf' if format == 'dxf' else '.dwg'}"
    try:
        n = drawing.import_model(s["doc"], src)
        dwg_io.save(s["doc"], out)
        data = drawing.to_json(s["doc"])
    except Exception as exc:
        try:
            s["doc"] = dwg_io.load(s["state"])
        except Exception:
            pass
        raise HTTPException(500, f"Falha ao importar (nada foi alterado no desenho aberto): {exc}")
    s["last"] = s["state"] = out
    return {"file": out.name, "imported": n, "source": name, "drawing": data}


@app.get("/api/download/{sid}")
def download(sid: str):
    s = _session(sid)
    if "last" not in s:
        raise HTTPException(404, "Nada gravado nesta sessão.")
    p: Path = s["last"]
    return FileResponse(p, filename=p.name, media_type="application/octet-stream")


@app.get("/api/plot/{sid}")
def plot_pdf(sid: str, layout: str = "Model", mono: bool = True):
    """PDF do layout (na folha do page setup) ou do model (A3 ajustado). Usa o estado salvo/aberto."""
    s = _session(sid)
    try:
        pdf = plot.pdf_bytes(s["doc"], layout, mono)
    except KeyError:
        raise HTTPException(404, f"Layout inexistente: {layout}")
    except Exception as exc:
        raise HTTPException(500, f"Falha ao plotar: {exc}")
    name = f"{Path(s['name']).stem}_{layout}_{datetime.now():%Y%m%d_%H%M}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/plot_all/{sid}")
def plot_pdf_all(sid: str, mono: bool = True):
    """Todas as folhas (layouts, na ordem das abas) num PDF só. Usa o estado salvo/aberto."""
    s = _session(sid)
    try:
        pdf = plot.pdf_all(s["doc"], mono)
    except KeyError as exc:
        raise HTTPException(404, f"Nada para plotar: {exc}")
    except Exception as exc:
        raise HTTPException(500, f"Falha ao plotar: {exc}")
    name = f"{Path(s['name']).stem}_FOLHAS_{datetime.now():%Y%m%d_%H%M}.pdf"
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/extract/{sid}")
def extract(sid: str, kind: str = "attribs"):
    """CSV (; e UTF-8 com BOM, abre direto no Excel): attribs, blocks, texts, layers."""
    s = _session(sid)
    try:
        text = drawing.extract_csv(s["doc"], kind)
    except drawing.ChangeError as exc:
        raise HTTPException(400, str(exc))
    name = f"{Path(s['name']).stem}_{kind}_{datetime.now():%Y%m%d_%H%M}.csv"
    return Response(text.encode("utf-8"), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


app.mount("/", StaticFiles(directory=ROOT / "frontend", html=True), name="frontend")
