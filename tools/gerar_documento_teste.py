"""Gera um documento de teste do CADX a partir de um desenho no template Araxá.

Uso:
    python tools/gerar_documento_teste.py <origem.dwg|dxf> <pasta_saida>

Do desenho de origem fica só o template: carimbo (bloco dinâmico com atributos), folha A1, logo,
page setup e viewports. Todo o conteúdo do projeto sai: o model é esvaziado, as notas/legendas
do projeto são apagadas e os atributos do carimbo recebem textos de teste. No model entram
objetos de todos os tipos que o CADX trata (linha, polilinha com arco, círculo, arco, texto,
MTEXT, hachura, cota, bloco com atributos), um conjunto por folha, dentro da janela do viewport.

Saída: CADX_TESTE_ARAXA.dxf e, com o ODA File Converter instalado, CADX_TESTE_ARAXA.dwg.
"""
from __future__ import annotations

import re
import sys
import unicodedata
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ezdxf.enums import TextEntityAlignment  # noqa: E402

from backend import dwg_io  # noqa: E402

KEEP_BLOCKS_PAPER = ("REVIS",)  # tabela de revisões; o carimbo é o bloco anônimo com N_ARAXA
FOLHAS = 2
HOJE = date.today().strftime("%d/%m/%Y")

ATTR_CARIMBO = {
    "NOME_PROJETO": "PROJETO TESTE CADX",
    "NIVEL_PROJ": "PROJETO BÁSICO",
    "SUBTÍTULO": "",
    "CODCLIENTE": "",
    "ESC": "INDICADA",
    "XX/XX/XXXX": HOJE,
    "ELAB": "VA",
    "VER": "VA",
    "APR": "VA",
    "RESPTEC": "-",
    "CREA": "-",
    "N_ARAXA": "0000-XX-000-E0-DI-0001",
}


def _norm(tag: str) -> str:
    """Tag sem acento: no DWG de origem os tags acentuados chegam com codificação trocada (TÍTULO → T?TULO)."""
    t = unicodedata.normalize("NFKD", tag.upper())
    return re.sub(r"[^A-Z0-9_/]", "", t.encode("ascii", "ignore").decode())


def _texto(a, value: str) -> None:
    """Troca o valor de ATTRIB/ATTDEF, inclusive o de várias linhas (MTEXT embutido)."""
    a.dxf.text = value
    if a.has_embedded_mtext_entity:
        mt = a.virtual_mtext_entity()
        mt.text = value
        a.embed_mtext(mt)


def _carimbo(ins) -> bool:
    return any(a.dxf.tag == "N_ARAXA" for a in ins.attribs)


def _valor(tag: str, n: int) -> str | None:
    """Valor de teste para um tag do carimbo (já normalizado); None = não mexe."""
    fixos = {_norm(k): v for k, v in ATTR_CARIMBO.items()}
    fixos.update({"TTULO": f"DOCUMENTO DE TESTE DO CADX - FOLHA {n}", "TITULO": f"DOCUMENTO DE TESTE DO CADX - FOLHA {n}",
                  "SUBTTULO": "", "SUBTITULO": "", "ENDEREO": "-", "ENDERECO": "-",
                  "N": f"{n:02d}", "FL": f"/{FOLHAS:02d}"})
    if tag in fixos:
        return fixos[tag]
    if tag.startswith("NOTAS"):
        return "1 - DOCUMENTO DE TESTE DO CADX. 2 - SEM VALOR DE PROJETO."
    if tag.startswith("REFER"):
        return ""
    if "CAPA" in tag:
        return {"NIVEL": "PROJETO BÁSICO", "NOME": "PROJETO TESTE CADX",
                "TITULO": "DOCUMENTO DE TESTE", "SUBTITULO": ""}.get(tag.split("_")[0], "")
    return None


def _limpa_atributos(ins, n: int) -> None:
    for a in ins.attribs:
        v = _valor(_norm(a.dxf.tag), n)
        if v is not None:
            _texto(a, v)


def _limpa_definicoes(doc) -> None:
    """Valores padrão (ATTDEF) dos blocos que restaram também saem do projeto de origem."""
    for b in doc.blocks:
        for d in b.query("ATTDEF"):
            v = _valor(_norm(d.dxf.tag), 1)
            if v is not None:
                _texto(d, v)


def _set(ins, tag: str, value: str) -> None:
    for a in ins.attribs:
        if _norm(a.dxf.tag) == _norm(tag):
            _texto(a, value)


def _layers(doc) -> None:
    for name, color in (("TESTE-GERAL", 7), ("TESTE-EQUIP", 1), ("TESTE-CABO", 3), ("TESTE-TEXTO", 2),
                        ("TESTE-COTA", 4), ("TESTE-HACH", 8)):
        if name not in doc.layers:
            doc.layers.add(name, color=color)


def _bloco_equip(doc) -> str:
    """Bloco simples com atributos (TAG e DESCRICAO), para testar extração e edição de blocos."""
    name = "CADX_TESTE_EQUIP"
    if name in doc.blocks:
        return name
    b = doc.blocks.new(name)
    b.add_lwpolyline([(-10, -6), (10, -6), (10, 6), (-10, 6)], close=True)
    b.add_circle((0, 0), 4)
    b.add_line((-10, -6), (10, 6))
    b.add_attdef("TAG", (0, 8), dxfattribs={"height": 3}).set_placement((0, 8), align=TextEntityAlignment.BOTTOM_CENTER)
    b.add_attdef("DESCRICAO", (0, -9), dxfattribs={"height": 2}).set_placement((0, -9), align=TextEntityAlignment.TOP_CENTER)
    return name


def _conteudo(msp, blk: str, c: tuple[float, float], w: float, h: float, n: int) -> None:
    """Um conjunto de teste centrado em `c`, cabendo em w × h (unidades do model)."""
    cx, cy = c
    x0, y0 = cx - w / 2, cy - h / 2
    msp.add_lwpolyline([(x0, y0), (x0 + w, y0), (x0 + w, y0 + h), (x0, y0 + h)], close=True,
                       dxfattribs={"layer": "TESTE-GERAL"})
    msp.add_text(f"FOLHA {n} - CONJUNTO DE TESTE", dxfattribs={"layer": "TESTE-TEXTO", "height": 12}) \
        .set_placement((cx, y0 + h - 25), align=TextEntityAlignment.MIDDLE_CENTER)
    # equipamentos ligados por cabos
    xs = [x0 + w * f for f in (0.15, 0.38, 0.62, 0.85)]
    yb = cy + h * 0.12
    for i, x in enumerate(xs, 1):
        ins = msp.add_blockref(blk, (x, yb), dxfattribs={"layer": "TESTE-EQUIP", "xscale": 2, "yscale": 2})
        ins.add_auto_attribs({"TAG": f"EQ-{n}{i:02d}", "DESCRICAO": f"EQUIPAMENTO {i}"})
    for a, b in zip(xs, xs[1:]):
        msp.add_line((a + 20, yb), (b - 20, yb), dxfattribs={"layer": "TESTE-CABO"})
    # barramento com polilinha (com trecho em arco) e derivações
    yb2 = cy - h * 0.12
    msp.add_lwpolyline([(xs[0], yb2, 0), (xs[1], yb2, 0), (xs[2], yb2, -0.3), (xs[3], yb2, 0)],
                       format="xyb", dxfattribs={"layer": "TESTE-CABO", "const_width": 1.5})
    for x in xs:
        msp.add_line((x, yb - 12), (x, yb2), dxfattribs={"layer": "TESTE-CABO"})
    # círculo, arco, hachura, cota, MTEXT
    msp.add_circle((xs[0], cy - h * 0.32), 18, dxfattribs={"layer": "TESTE-GERAL"})
    msp.add_arc((xs[1], cy - h * 0.32), 18, 0, 180, dxfattribs={"layer": "TESTE-GERAL"})
    hx, hy = xs[2] - 25, cy - h * 0.40
    hatch = msp.add_hatch(color=256, dxfattribs={"layer": "TESTE-HACH"})
    hatch.paths.add_polyline_path([(hx, hy), (hx + 50, hy), (hx + 50, hy + 30), (hx, hy + 30)], is_closed=True)
    hatch.set_pattern_fill("ANSI31", scale=2)
    dim = msp.add_linear_dim(base=(xs[0], yb + 45), p1=(xs[0], yb), p2=(xs[1], yb),
                             override={"dimtxt": 6, "dimasz": 4, "dimexo": 2, "dimexe": 2},
                             dxfattribs={"layer": "TESTE-COTA"})
    dim.render()
    msp.add_mtext("NOTA DE TESTE: este texto tem largura de quadro definida e deve quebrar as linhas "
                  "dentro do retângulo, como no AutoCAD. Edite, mova e salve para conferir.",
                  dxfattribs={"layer": "TESTE-TEXTO", "char_height": 5, "width": 160,
                              "insert": (xs[3] - 80, cy - h * 0.28)})


def main(src: Path, out_dir: Path) -> None:
    dwg_io.setup()
    doc = dwg_io.load(src)
    names = [n for n in doc.layouts.names_in_taborder() if n.lower() != "model"]
    with_vp = [n for n in names if any(vp is not doc.paperspace(n).main_viewport() for vp in doc.paperspace(n).viewports())]
    keep = with_vp[:FOLHAS]
    if len(keep) < FOLHAS:
        raise SystemExit(f"O desenho de origem precisa de {FOLHAS} layouts com viewport.")

    msp = doc.modelspace()
    for e in list(msp):
        msp.delete_entity(e)
    for n in names:
        if n not in keep:
            doc.layouts.delete(n)

    _layers(doc)
    blk = _bloco_equip(doc)
    for i, n in enumerate(keep, 1):
        ps = doc.paperspace(n)
        rev_kept = False
        for ins in list(ps.query("INSERT")):
            if _carimbo(ins):
                _limpa_atributos(ins, i)
            elif ins.dxf.name.upper().startswith(KEEP_BLOCKS_PAPER) and not rev_kept:
                rev_kept = True
                for tag, v in {"REV": "0A", "DATA": HOJE, "DESCR": "EMISSÃO INICIAL (TESTE)",
                               "ELAB": "VA", "VER": "VA", "APR": "VA"}.items():
                    _set(ins, tag, v)
            else:  # notas, legendas, títulos de vista e revisões do projeto de origem
                ps.delete_entity(ins)
        for e in list(ps.query("MTEXT TEXT")):
            ps.delete_entity(e)
        vp = next(v for v in ps.viewports() if v is not ps.main_viewport())
        k = vp.get_scale()
        c = (vp.dxf.view_center_point.x, vp.dxf.view_center_point.y)
        _conteudo(msp, blk, c, 0.9 * vp.dxf.width / k, 0.85 * vp.dxf.height / k, i)
        doc.layouts.rename(n, f"FL-{i:02d}")

    doc.blocks.delete_all_blocks()  # tira os blocos do projeto de origem que ficaram sem uso
    _limpa_definicoes(doc)
    for x in doc.objects.query("XRECORD"):  # histórico de gravação com caminhos de pastas de usuários
        if any(isinstance(t.value, str) and ":\\Users\\" in t.value for t in x.tags):
            x.reset([])
    doc.header["$CLAYER"] = "TESTE-GERAL"
    out_dir.mkdir(parents=True, exist_ok=True)
    dxf = out_dir / "CADX_TESTE_ARAXA.dxf"
    doc.saveas(dxf)
    print("gravado:", dxf)
    if dwg_io.dwg_available():
        dwg = out_dir / "CADX_TESTE_ARAXA.dwg"
        dwg_io.save(doc, dwg)
        print("gravado:", dwg)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
