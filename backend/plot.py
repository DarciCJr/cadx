"""Plotagem com o addon de desenho do ezdxf.

Layout: folha e escala do page setup (viewports, layers congelados, espessuras).
Model: ajustado numa folha A3 paisagem.

Dois destinos com a mesma folha e a mesma escala:
- pdf_bytes: PDF pelo backend PyMuPDF (versão local);
- svg_page:  SVG pelo backend SVG (versão web: o navegador converte em PDF; o PyMuPDF não existe no Pyodide).
"""
from __future__ import annotations

from ezdxf.addons.drawing import Frontend, RenderContext, config, layout as dlayout
from ezdxf.document import Drawing


def _render(doc: Drawing, name: str, mono: bool, backend):
    is_model = name.lower() == "model"
    target = doc.modelspace() if is_model else doc.paperspace(name)  # KeyError se não existir
    # monocromático = tudo preto, menos os logos (LOGO_*: Araxá e cliente), que saem coloridos como no padrão
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE,
        color_policy=config.ColorPolicy.COLOR,
        lineweight_policy=config.LineweightPolicy.ABSOLUTE,
    )
    fe = Frontend(RenderContext(doc), backend, config=cfg)
    fe.push_property_override_function(_plot_rules(doc, mono))
    fe.draw_layout(target, finalize=True)
    if is_model:
        page = dlayout.Page(420, 297, dlayout.Units.mm, margins=dlayout.Margins.all(10))
        return page, dlayout.Settings(fit_page=True), None
    page = dlayout.Page.from_dxf_layout(target)
    settings = dlayout.Settings(fit_page=False, scale=1)
    # a folha no papel (inclui o caso "plotar janela" do template Araxá): sem ela o desenho sai deslocado
    box = _sheet_box(target)
    if box:
        page = dlayout.Page(box.size.x, box.size.y, dlayout.Units.mm, margins=dlayout.Margins.all(0))
    return page, settings, box


def _in_logo(entity) -> bool:
    ref = entity.source_block_reference
    while ref is not None:
        if ref.dxf.name.upper().startswith("LOGO_"):
            return True
        ref = ref.source_block_reference
    return False


def _plot_rules(doc: Drawing, mono: bool):
    """Como o CAD plota: layer marcado "não plotar" (e o Defpoints) não sai; monocromático deixa tudo preto,
    menos os logos (blocos LOGO_*), que saem coloridos como no padrão."""
    noplot = {l.dxf.name.lower() for l in doc.layers if not l.dxf.get("plot", 1)} | {"defpoints"}

    def rule(entity, properties) -> None:
        if properties.layer.lower() in noplot:
            properties.is_visible = False
        elif mono and not _in_logo(entity):
            properties.color = "#000000"
    return rule


def _sheet_box(target):
    from ezdxf.math import BoundingBox2d
    from .drawing import _sheet

    try:
        b = _sheet(target)
    except Exception:
        return None
    return BoundingBox2d([(b[0], b[1]), (b[2], b[3])]) if b else None


def pdf_bytes(doc: Drawing, name: str = "Model", mono: bool = True) -> bytes:
    from ezdxf.addons.drawing import pymupdf  # só na versão local

    backend = pymupdf.PyMuPdfBackend()
    page, settings, box = _render(doc, name, mono, backend)
    return backend.get_pdf_bytes(page, settings=settings, render_box=box)


def sheet_names(doc: Drawing) -> list[str]:
    """Layouts na ordem das abas (todas as folhas)."""
    return [n for n in doc.layouts.names_in_taborder() if n.lower() != "model"]


def pdf_all(doc: Drawing, mono: bool = True) -> bytes:
    """Todas as folhas num PDF só, uma página por layout, cada uma no tamanho e escala do seu page setup."""
    import pymupdf

    out = pymupdf.open()
    for name in sheet_names(doc):
        with pymupdf.open(stream=pdf_bytes(doc, name, mono), filetype="pdf") as one:
            out.insert_pdf(one)
    if not out.page_count:
        raise KeyError("o desenho não tem layouts")
    return out.tobytes(garbage=3, deflate=True)


def svg_page(doc: Drawing, name: str = "Model", mono: bool = True) -> tuple[str, float, float]:
    """SVG da folha e o tamanho da folha em mm (largura, altura)."""
    from ezdxf.addons.drawing import svg

    backend = svg.SVGBackend()
    page, settings, box = _render(doc, name, mono, backend)
    k = 25.4 if page.units == dlayout.Units.inch else 1.0
    return backend.get_string(page, settings=settings, render_box=box), page.width * k, page.height * k
