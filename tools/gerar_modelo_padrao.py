"""Gera o MODELO PADRÃO de desenho (capa + folha A1) a partir de um desenho entregue no template Araxá.

Uso:
    python tools/gerar_modelo_padrao.py <exemplo.dwg|dxf> <pasta_saida> [nome] [--logo-araxa <png>]

    --logo-araxa: imagem do logo Araxá (padrão: "logo ara.png" na pasta de saída, se existir).

Do exemplo fica o que é padrão da empresa e sai o que é do projeto:
- ficam: a capa (1º layout) e a 1ª folha com viewport (renomeados 01 e 02), carimbo (bloco dinâmico), tabela
  de revisões, legenda, notas e codificação padrão, page setup (A1, plotagem por janela), viewport travado,
  layers, estilos e TODOS os blocos (biblioteca de símbolos: os do unifilar ficam disponíveis no modelo);
- saem: o model (fica vazio, para importar ou desenhar), os outros layouts, tabelas coladas (OLE/Excel),
  blocos fora da folha e os dados do projeto no carimbo (viram textos-guia: NOME DO PROJETO, DD/MM/AAAA…);
- entra: o espaço do logo do cliente (bloco LOGO_CLIENTE, moldura no layer Defpoints, que não plota), no quadro
  CLIENTE do carimbo. No CADX, *Logo do cliente* troca o conteúdo desse bloco em todas as folhas;
- entra: o logo Araxá (bloco LOGO_ARAXA) no quadro de cima à esquerda do carimbo, como desenho (hachuras), no lugar do
  quadro OLE colado no AutoCAD — que chega vazio quando o desenho passa por DXF.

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
# quadro do logo Araxá (alto à esquerda do carimbo: x de -188 a -128, y de 74 a 97); no PDF entregue o logo ocupa
# ~46 × 14 mm centrado em (-158, 85,8)
LOGO_ARAXA_BLOCK = "LOGO_ARAXA"
LOGO_ARAXA_BOX = (-183.0, 76.5, 50.0, 18.0)  # 92% da largura = ~46 mm, como no PDF entregue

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


def _bloco_logo(doc, name: str, box, guia: str) -> None:
    if "Defpoints" not in doc.layers:
        doc.layers.add("Defpoints", color=7)
    if name in doc.blocks:
        doc.blocks.delete_block(name, safe=False)
    blk = doc.blocks.new(name)
    w, h = box[2], box[3]
    blk.add_lwpolyline([(0, 0), (w, 0), (w, h), (0, h)], close=True, dxfattribs={"layer": "Defpoints"})
    t = blk.add_text(guia, height=2.5, dxfattribs={"layer": "Defpoints"})
    t.set_placement((w / 2, h / 2), align=TextEntityAlignment.MIDDLE_CENTER)


def paleta(count, k: int) -> list[tuple[int, int, int]]:
    """k cores que cobrem a imagem: k-means ponderado pela contagem, começando pela cor mais comum e depois sempre
    pela mais distante das já escolhidas (assim um degradê colorido pequeno não some entre os cinzas das bordas)."""
    cols = [(((c >> 10) << 3) + 4, (((c >> 5) & 31) << 3) + 4, ((c & 31) << 3) + 4, n) for c, n in count.items()]
    d2 = lambda a, b: (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2
    cen = [max(cols, key=lambda c: c[3])[:3]]
    while len(cen) < min(k, len(cols)):
        far = max(cols, key=lambda c: min(d2(c, m) for m in cen) * (c[3] ** 0.25))
        if min(d2(far, m) for m in cen) < 1:
            break
        cen.append(far[:3])
    for _ in range(8):
        acc = [[0, 0, 0, 0] for _ in cen]
        for c in cols:
            j = min(range(len(cen)), key=lambda i: d2(c, cen[i]))
            a = acc[j]
            a[0] += c[0] * c[3]; a[1] += c[1] * c[3]; a[2] += c[2] * c[3]; a[3] += c[3]
        cen = [(round(a[0] / a[3]), round(a[1] / a[3]), round(a[2] / a[3])) if a[3] else cen[i] for i, a in enumerate(acc)]
    return cen


def vetoriza(png: Path, max_px: int = 480, cores: int = 16) -> dict:
    """Imagem → retângulos de cor (o mesmo método da tela do CADX, frontend/app.js vectorizeLogo):
    fundo branco/transparente sai, cores reduzidas, pixels iguais lado a lado e empilhados viram um retângulo."""
    from PIL import Image

    im = Image.open(png).convert("RGBA")
    k = min(1.0, max_px / max(im.size))
    im = im.resize((max(1, round(im.width * k)), max(1, round(im.height * k))), Image.LANCZOS)
    W, H = im.size
    px = im.load()
    q = {}
    for y in range(H):
        for x in range(W):
            r, g, b, a = px[x, y]
            if a < 128 or (r > 242 and g > 242 and b > 242):
                continue
            q[(x, y)] = ((r >> 3) << 10) | ((g >> 3) << 5) | (b >> 3)
    if not q:
        raise SystemExit(f"{png}: imagem vazia (só fundo).")
    from collections import Counter
    pal = paleta(Counter(q.values()), cores)
    near = {}

    def pick(c):
        if c not in near:
            r, g, b = (c >> 10) << 3, ((c >> 5) & 31) << 3, (c & 31) << 3
            near[c] = min(range(len(pal)), key=lambda j: (pal[j][0] - r) ** 2 + (pal[j][1] - g) ** 2 + (pal[j][2] - b) ** 2)
        return near[c]

    xs, ys = [x for x, _ in q], [y for _, y in q]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    rects, open_ = [], {}
    for y in range(y0, y1 + 1):
        nxt, x = {}, x0
        while x <= x1:
            if (x, y) not in q:
                x += 1
                continue
            ci, e = pick(q[(x, y)]), x + 1
            while e <= x1 and (e, y) in q and pick(q[(e, y)]) == ci:
                e += 1
            key = (x, e, ci)
            if key in open_:
                open_[key][4] += 1
                nxt[key] = open_[key]
            else:
                r = [ci, x - x0, y - y0, e - x, 1]
                rects.append(r)
                nxt[key] = r
            x = e
        open_ = nxt
    rgb = [(r << 16) | (g << 8) | b for r, g, b in pal]
    for r in rects:
        r[0] = rgb[r[0]]
    return {"w": x1 - x0 + 1, "h": y1 - y0 + 1, "rects": rects}


def main(src: Path, out_dir: Path, nome: str = "MODELO_ARAXA_A1", logo_araxa: Path | None = None) -> None:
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

    _bloco_logo(doc, drawing.LOGO_BLOCK, LOGO_BOX, "LOGO DO CLIENTE")
    logo_araxa = logo_araxa or (out_dir / "logo ara.png")
    if logo_araxa.exists():
        _bloco_logo(doc, LOGO_ARAXA_BLOCK, LOGO_ARAXA_BOX, "LOGO ARAXÁ")
        lg = vetoriza(logo_araxa)
        drawing.set_logo(doc, lg, LOGO_ARAXA_BLOCK)
        print(f"logo Araxá: {logo_araxa.name}, {lg['w']}×{lg['h']} px, {len(lg['rects'])} retângulos")
    else:
        logo_araxa = None
        print("sem logo Araxá (passe --logo-araxa <png>)")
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
        m = car.matrix44()
        ps.add_blockref(drawing.LOGO_BLOCK, m.transform(Vec3(LOGO_BOX[0], LOGO_BOX[1], 0)), dxfattribs={"layer": car.dxf.layer})
        if logo_araxa:
            ps.add_blockref(LOGO_ARAXA_BLOCK, m.transform(Vec3(LOGO_ARAXA_BOX[0], LOGO_ARAXA_BOX[1], 0)),
                            dxfattribs={"layer": car.dxf.layer})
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
    args = sys.argv[1:]
    logo = None
    if "--logo-araxa" in args:
        i = args.index("--logo-araxa")
        logo = Path(args[i + 1])
        del args[i:i + 2]
    if len(args) not in (2, 3):
        raise SystemExit(__doc__)
    main(Path(args[0]), Path(args[1]), *args[2:], logo_araxa=logo)
