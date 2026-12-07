"""Monta a versão web estática (pasta dist/) para hospedagem simples (Hostinger, GitHub Pages...).

    python tools/build_web.py [dist]

- copia frontend/;
- empacota as fontes Python do motor (backend/*.py, menos app.py) em engine/py.json;
- baixa o wheel do ezdxf (versão do requirements.txt) do PyPI, conferindo o sha256;
- grava engine/config.json (versão do Pyodide e do build) e o .htaccess de cache.

Nenhum servidor Python é necessário: o navegador roda o motor no Pyodide.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYODIDE = "314.0.8"
ENGINE = ["__init__.py", "drawing.py", "dwg_io.py", "plot.py", "webcore.py"]

HTACCESS = r"""# CADX web: HTML/JS/CSS/JSON sempre revalidados (deploy aparece na hora); wheel em cache longo
<IfModule mod_headers.c>
  <FilesMatch "\.(html|js|css|json)$">
    Header set Cache-Control "no-cache"
  </FilesMatch>
  <FilesMatch "\.whl$">
    Header set Cache-Control "public, max-age=31536000, immutable"
  </FilesMatch>
</IfModule>
AddType application/javascript .js
AddType application/json .json
AddType application/octet-stream .whl
Options -Indexes
"""


def ezdxf_version() -> str:
    m = re.search(r"^ezdxf==([\w.]+)", (ROOT / "requirements.txt").read_text(encoding="utf-8"), re.M)
    if not m:
        sys.exit("requirements.txt precisa fixar a versão: ezdxf==X.Y.Z")
    return m.group(1)


def fetch_wheel(version: str, dest: Path) -> str:
    info = json.load(urllib.request.urlopen(f"https://pypi.org/pypi/ezdxf/{version}/json", timeout=60))
    whl = next(u for u in info["urls"] if u["filename"].endswith("-py3-none-any.whl"))
    target = dest / whl["filename"]
    data = urllib.request.urlopen(whl["url"], timeout=120).read()
    if hashlib.sha256(data).hexdigest() != whl["digests"]["sha256"]:
        sys.exit("sha256 do wheel do ezdxf não confere")
    target.write_bytes(data)
    return whl["filename"]


def build_id() -> str:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    except OSError:
        sha = ""
    return sha or datetime.now(timezone.utc).strftime("%Y%m%d%H%M")


def main(out: Path) -> None:
    if out.exists():
        shutil.rmtree(out)
    shutil.copytree(ROOT / "frontend", out)
    eng = out / "engine"
    (eng / "wheels").mkdir(parents=True, exist_ok=True)
    src = {n: (ROOT / "backend" / n).read_text(encoding="utf-8") for n in ENGINE}
    (eng / "py.json").write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
    wheel = fetch_wheel(ezdxf_version(), eng / "wheels")
    bid = build_id()
    (eng / "config.json").write_text(json.dumps({"pyodide": PYODIDE, "wheel": wheel, "build": bid}), encoding="utf-8")
    idx = out / "index.html"
    idx.write_text(idx.read_text(encoding="utf-8").replace('src="app.js"', f'src="app.js?v={bid}"')
                   .replace('href="style.css"', f'href="style.css?v={bid}"'), encoding="utf-8")
    (out / ".htaccess").write_text(HTACCESS, encoding="utf-8")
    print(f"versão web em {out} (build {bid}, Pyodide {PYODIDE}, {wheel})")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "dist")
