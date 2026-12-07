"""Bateria de validação do CADX sobre uma pasta de DWG/DXF.

Para cada arquivo: abre pelo mesmo caminho do servidor (dwg_io + drawing.to_json), mede tempo e
tamanho do JSON enviado à tela, grava sem editar (mesmo formato), reabre e compara a estrutura:
contagem por tipo no model space, em cada layout e nos blocos, e o conjunto de handles.

Nada é gravado ao lado dos arquivos de origem: as cópias vão para uma pasta temporária
(ou --saida) e são apagadas no fim, salvo --manter. O relatório (CSV + resumo) vai para --saida.

Uso (na pasta cadx):
    python tools/validar_lote.py <pasta> [--saida DIR] [--max N] [--manter]
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
import tempfile
import time
import traceback
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from backend import drawing, dwg_io  # noqa: E402


def estrutura(doc) -> dict:
    out = {"model": Counter(e.dxftype() for e in doc.modelspace())}
    for name in doc.layouts.names_in_taborder():
        if name.lower() != "model":
            out["layout:" + name] = Counter(e.dxftype() for e in doc.layouts.get(name))
    blk = Counter()
    for b in doc.blocks:
        if not b.is_any_layout:
            blk.update(e.dxftype() for e in b)
    out["blocks"] = blk
    # R12 (AC1009) e anteriores não guardam handles fixos: o ezdxf cria novos a cada leitura
    out["_handles"] = None if doc.dxfversion <= "AC1009" else {e.dxf.handle for e in doc.modelspace()}
    return out


def comparar(a: dict, b: dict) -> list[str]:
    dif = []
    for k in sorted(set(a) | set(b)):
        if k == "_handles":
            continue
        ca, cb = a.get(k, Counter()), b.get(k, Counter())
        for t in sorted(set(ca) | set(cb)):
            if ca.get(t, 0) != cb.get(t, 0):
                dif.append(f"{k}.{t}: {ca.get(t, 0)}→{cb.get(t, 0)}")
    lost = a["_handles"] - b["_handles"] if a["_handles"] is not None and b["_handles"] is not None else set()
    if lost:
        dif.append(f"handles perdidos no model: {len(lost)}")
    return dif


def validar(path: Path, tmp: Path) -> dict:
    r = {"arquivo": path.name, "abre": False, "ida_volta": False, "seg_abrir": "", "mb_json": "",
         "entidades_tela": "", "layouts": "", "nao_desenhados": "", "diferencas": "", "erro": ""}
    try:
        t0 = time.perf_counter()
        doc = dwg_io.load(path)
        data = drawing.to_json(doc)
        payload = json.dumps(data, separators=(",", ":"))
        r.update(abre=True, seg_abrir=round(time.perf_counter() - t0, 2), mb_json=round(len(payload) / 1e6, 2),
                 entidades_tela=len(data["entities"]) + sum(len(l["entities"]) for l in data["layouts"]),
                 layouts=len(data["layouts"]),
                 nao_desenhados=" ".join(f"{t['type']}={t['model'] + t['blocks']}" for t in data["types"] if not t["drawn"]))
        antes = estrutura(doc)
        drawing.apply_changes(doc, {})  # salvar sem editar
        out = tmp / f"{path.stem}_rt{path.suffix.lower()}"
        dwg_io.save(doc, out)
        depois = estrutura(dwg_io.load(out))
        dif = comparar(antes, depois)
        r.update(ida_volta=not dif, diferencas="; ".join(dif[:12]))
    except Exception as exc:
        r["erro"] = f"{type(exc).__name__}: {exc}"[:300]
        r["trace"] = traceback.format_exc(limit=4)
    return r


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("pasta", type=Path)
    ap.add_argument("--saida", type=Path, default=None)
    ap.add_argument("--max", type=int, default=0)
    ap.add_argument("--manter", action="store_true", help="não apaga as cópias gravadas")
    a = ap.parse_args()
    dwg_io.setup()
    files = sorted(p for p in a.pasta.rglob("*") if p.suffix.lower() in (".dxf", ".dwg"))
    if a.max:
        files = files[: a.max]
    saida = a.saida or Path(tempfile.mkdtemp(prefix="cadx_validacao_"))
    saida.mkdir(parents=True, exist_ok=True)
    tmp = saida / "_copias"
    tmp.mkdir(exist_ok=True)
    rows = []
    for i, f in enumerate(files, 1):
        r = validar(f, tmp)
        rows.append(r)
        flag = "OK " if r["abre"] and r["ida_volta"] else ("DIF" if r["abre"] else "ERR")
        print(f"[{i}/{len(files)}] {flag} {f.name}  {r['seg_abrir']}s  {r['erro'] or r['diferencas']}"[:220])
    cols = ["arquivo", "abre", "ida_volta", "seg_abrir", "mb_json", "entidades_tela", "layouts",
            "nao_desenhados", "diferencas", "erro"]
    with (saida / "validacao.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, cols, extrasaction="ignore", delimiter=";")
        w.writeheader()
        w.writerows(rows)
    n = len(rows)
    ok_open = sum(r["abre"] for r in rows)
    ok_rt = sum(r["ida_volta"] for r in rows)
    print(f"\nArquivos: {n} · abrem: {ok_open} · ida e volta sem diferença: {ok_rt}")
    for r in rows:
        if r["erro"]:
            print(f"  ERRO {r['arquivo']}: {r['erro']}")
    print(f"Relatório: {saida / 'validacao.csv'}")
    if not a.manter:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
