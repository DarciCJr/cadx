"""Leitura e gravação de DWG/DXF.

DWG é formato fechado: a conversão DWG <-> DXF é feita pelo ODA File Converter
(gratuito, Open Design Alliance) através do add-on `odafc` do ezdxf. O DXF é
editado com o ezdxf. Esta é a única camada que sabe de DWG: para a versão web,
troca-se o conversor aqui (ODA SDK, Autodesk APS Design Automation etc.).
"""
from __future__ import annotations

import glob
import os
from pathlib import Path

import ezdxf
from ezdxf.addons import odafc
from ezdxf.document import Drawing

# Locais onde o ODA File Converter costuma ficar (instalação normal ou user-scope).
_CANDIDATES = [
    os.environ.get("ODAFC_PATH", ""),
    r"C:\Program Files\ODA\ODAFileConverter*\ODAFileConverter.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\ODAFileConverter\**\ODAFileConverter.exe"),
    str(Path(__file__).resolve().parent.parent / "tools" / "**" / "ODAFileConverter.exe"),
]


def find_odafc() -> str | None:
    for pattern in _CANDIDATES:
        if not pattern:
            continue
        hits = sorted(glob.glob(pattern, recursive=True))
        if hits:
            return hits[-1]  # versão mais nova pela ordem do nome
    return None


def setup() -> str | None:
    path = find_odafc()
    if path:
        ezdxf.options.set("odafc-addon", "win_exec_path", path)
    return path


def dwg_available() -> bool:
    return odafc.is_installed()


def load(path: Path) -> Drawing:
    ext = path.suffix.lower()
    if ext == ".dxf":
        return ezdxf.readfile(path)
    if ext == ".dwg":
        if not dwg_available():
            raise RuntimeError(
                "ODA File Converter não encontrado: necessário para abrir DWG. "
                "Veja README.md (seção Conversor DWG)."
            )
        return odafc.readfile(path)
    raise ValueError(f"Extensão não suportada: {ext}")


def save(doc: Drawing, path: Path, version: str | None = None) -> None:
    """Grava DWG ou DXF conforme a extensão de `path`.

    `version` no formato do ezdxf ("R2018", "AC1032"...); se None, mantém a do documento.
    """
    ext = path.suffix.lower()
    if ext == ".dxf":
        doc.saveas(path)
    elif ext == ".dwg":
        if not dwg_available():
            raise RuntimeError("ODA File Converter não encontrado: necessário para gravar DWG.")
        odafc.export_dwg(doc, path, version=version or doc.dxfversion, replace=True)
    else:
        raise ValueError(f"Extensão não suportada: {ext}")
