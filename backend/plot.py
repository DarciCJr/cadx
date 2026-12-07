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
    cfg = config.Configuration(
        background_policy=config.BackgroundPolicy.WHITE,
        color_policy=config.ColorPolicy.BLACK if mono else config.ColorPolicy.COLOR,
        lineweight_policy=config.LineweightPolicy.ABSOLUTE,
    )
    Frontend(RenderContext(doc), backend, config=cfg).draw_layout(target, finalize=True)
    if is_model:
        page = dlayout.Page(420, 297, dlayout.Units.mm, margins=dlayout.Margins.all(10))
        settings = dlayout.Settings(fit_page=True)
    else:
        page = dlayout.Page.from_dxf_layout(target)
        settings = dlayout.Settings(fit_page=False, scale=1)
    return page, settings


def pdf_bytes(doc: Drawing, name: str = "Model", mono: bool = True) -> bytes:
    from ezdxf.addons.drawing import pymupdf  # só na versão local

    backend = pymupdf.PyMuPdfBackend()
    page, settings = _render(doc, name, mono, backend)
    return backend.get_pdf_bytes(page, settings=settings)


def svg_page(doc: Drawing, name: str = "Model", mono: bool = True) -> tuple[str, float, float]:
    """SVG da folha e o tamanho da folha em mm (largura, altura)."""
    from ezdxf.addons.drawing import svg

    backend = svg.SVGBackend()
    page, settings = _render(doc, name, mono, backend)
    k = 25.4 if page.units == dlayout.Units.inch else 1.0
    return backend.get_string(page, settings=settings), page.width * k, page.height * k
