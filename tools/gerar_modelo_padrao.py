"""Gera o MODELO PADRÃO de desenho (capa + folha A1) a partir de um desenho entregue no template Araxá.

Uso:
    python tools/gerar_modelo_padrao.py <exemplo.dwg|dxf> <pasta_saida> [nome]

Do exemplo fica o que é padrão da empresa e sai o que é do projeto:
- ficam: a capa (1º layout) e a 1ª folha com viewport (renomeados 01 e 02), carimbo (bloco dinâmico), tabela
  de revisões, legenda, notas e codificação padrão, page setup (A1, plotagem por janela), viewport travado,
  layers, estilos e TODOS os blocos (biblioteca de símbolos: os do unifilar ficam disponíveis no modelo);
- saem: o model (fica vazio, para importar ou desenhar), os outros layouts, tabelas coladas (OLE/Excel),
  blocos fora da folha e os dados do projeto no carimbo (viram textos-guia: NOME DO PROJETO, DD/MM/AAAA…);
- entra: o espaço do logo do cliente (bloco LOGO_CLIENTE, moldura no layer Defpoints, que não plota), no quadro
  CLIENTE do carimbo. No CADX, *Logo do cliente* troca o conteúdo desse bloco em todas as folhas.

Saída: <nome>.dxf (padrão MODELO_ARAXA_A1) e, com o ODA File Converter, <nome>.dwg.
Nunca grava por cima do exemplo.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ezdxf.enums import TextEntityAlignment  # noqa: E402
from ezdxf.math import Vec3  # noqa: E402

from backend import drawing, dwg_io  # noqa: E402
from tools.gerar_documento_teste import _norm, _texto  # noqa: E402

# quadro CLIENTE do carimbo, em coordenadas do bloco (origem no canto inferior direito da folha), medido no
# 8656-BS-000-E0-DI-0001-00: x de -126 a -60, y de 17,5 a 39,3; o rótulo "CLIENTE:" ocupa o alto do quadro
LOGO_BOX = (-125.0, 18.3, 64.0, 15.8)  # x, y, largura, altura

# textos-guia (tag sem acento, ver _norm); o que não está aqui fica como no exemplo (ex.: notas padrão, RESPTEC)
GUIA = {
    "NOME_PROJETO": "NOME DO PROJETO", "ENDERECO": "CIDADE / UF", "ENDEREO": "CIDADE / UF",
    "NIVEL_PROJ": "PROJETO BÁSICO", "TITULO": "TÍTULO DO DESENHO", "TTULO": "TÍTULO DO DESENHO",
    "SUBTITULO": "", "SUBTTULO": "", "CODCLIENTE": "", "ESC": "INDICADA", "XX/XX/XXXX": "DD/MM/AAAA",
    "ELAB": "", "VER": "", "APR": "", "N_ARAXA": "XXXX-XX-XXX-XX-XX-XXXX",
    # rótulos de vista (título e escala do desenho na folha)
    "SUBTIT": "TÍTULO DA VISTA", "SUBTITB": "TÍTULO DA VISTA", "SUBTIT2": "", "ESCB": "ESC.: INDICADA",
    "N_DESENHO": "",
}


def _guia(tag: str, folha: int, total: int) -> str | None:
    t = _norm(tag)
    if t == "N":
        return f"{folha:02d}"
    if t == "FL":
        return f"/{total:02d}"
    if t.startswith("REFER"):
        return ""
    if "CAPA" in t:
        return {"NIVEL": "PROJETO BÁSICO", "NOME": "NOME DO PROJETO", "TITULO": "TÍTULO DO DOCUMENTO",
                "SUBTITULO": ""}.get(t.split("_")[0], "")
    return GUIA.get(t)


def _carimbo(ps):
    ins = [e for e in ps.query("INSERT") if e.attribs]
    return max(ins, key=lambda e: len(e.attribs), default=None)


def _dentro(ins, ps) -> bool:
    x0, y0, x1, y1 = drawing._sheet(ps) or (-1e9, -1e9, 1e9, 1e9)
    p = ins.dxf.insert
    return x0 - 1 <= p.x <= x1 + 1 and y0 - 1 <= p.y <= y1 + 1


def _bloco_logo(doc) -> None:
    if "Defpoints" not in doc.layers:
        doc.layers.add("Defpoints", color=7)
    if drawing.LOGO_BLOCK in doc.blocks:
        doc.blocks.delete_block(drawing.LOGO_BLOCK, safe=False)
    blk = doc.blocks.new(drawing.LOGO_BLOCK)
    w, h = LOGO_BOX[2], LOGO_BOX[3]
    blk.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True, dxfattribs={"layer": "Defpoints"})
    t = blk.add_text("LOGO DO CLIENTE", height=2.5, dxfattribs={"layer": "Defpoints"})
    t.set_placement((w / 2, h / 2), align=TextEntityAlignment.MIDDLE_CENTER)


def main(src: Path, out_dir: Path, nome: str = "MODELO_ARAXA_A1") -> None:
    dwg_io.setup()
    doc = dwg_io.load(src)
    drawing.fix_viewport_status(doc)  # viewports de layouts não abertos vêm "desligados" do AutoCAD
    names = [n for n in doc.layouts.names_in_taborder() if n.lower() != "model"]
    com_vp = [n for n in names if any(v is not doc.paperspace(n).main_viewport() for v in doc.paperspace(n).viewports())]
    capa = names[0]
    folha = next((n for n in com_vp if n != capa), None)
    if folha is None:
        raise SystemExit("O exemplo precisa de uma capa e de pelo menos uma folha com viewport.")
    keep = [capa, folha]

    msp = doc.modelspace()
    for e in list(msp):
        msp.delete_entity(e)
    for n in names:
        if n not in keep:
            doc.layouts.delete(n)

    _bloco_logo(doc)
    for i, n in enumerate(keep, 1):
        ps = doc.paperspace(n)
        car = _carimbo(ps)
        revs = sorted((e for e in ps.query("INSERT") if e.dxf.name.upper().startswith("REVIS")),
                      key=lambda e: -e.dxf.insert.y)
        for e in list(ps.query("OLE2FRAME")):  # tabelas Excel do projeto e quadros OLE vazios
            ps.delete_entity(e)
        for e in list(ps.query("INSERT")):
            if e is car or e in revs:
                continue
            if not _dentro(e, ps):  # esquecido fora da folha
                ps.delete_entity(e)
                continue
            for a in e.attribs:  # rótulos de vista
                v = _guia(a.dxf.tag, i, len(keep))
                if v is not None:
                    _texto(a, v)
        for a in car.attribs:
            v = _guia(a.dxf.tag, i, len(keep))
            if v is not None:
                _texto(a, v)
        for k, r in enumerate(revs):  # linhas da tabela ficam; só a de cima preenchida
            for a in r.attribs:
                t = _norm(a.dxf.tag)
                _texto(a, {"REV": "0A", "DATA": "DD/MM/AAAA", "DESCR": "EMISSÃO INICIAL"}.get(t, "") if k == 0 else "")
        x, y, _, _ = LOGO_BOX
        p = car.matrix44().transform(Vec3(x, y, 0))
        ps.add_blockref(drawing.LOGO_BLOCK, p, dxfattribs={"layer": car.dxf.layer})
        if n != f"{i:02d}":
            doc.layouts.rename(n, f"{i:02d}")

    for b in doc.blocks:  # valores padrão das definições também saem do projeto de origem
        for d in b.query("ATTDEF"):
            v = _guia(d.dxf.tag, 1, len(keep))
            if v is not None:
                _texto(d, v)
    for x in doc.objects.query("XRECORD"):  # histórico de gravação com caminhos de pastas de usuários
        if any(isinstance(t.value, str) and ":\\Users\\" in t.value for t in x.tags):
            x.reset([])

    out_dir.mkdir(parents=True, exist_ok=True)
    dxf = out_dir / f"{nome}.dxf"
    if dxf.resolve() == src.resolve():
        raise SystemExit("A saída não pode ser o próprio exemplo.")
    doc.saveas(dxf)
    print("gravado:", dxf)
    if dwg_io.dwg_available():
        dwg = out_dir / f"{nome}.dwg"
        dwg_io.save(doc, dwg)
        print("gravado:", dwg)


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
