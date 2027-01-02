"""Render a CV dict to a one-page, ATS-friendly PDF (HTML template -> WeasyPrint)."""
import re
import unicodedata
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

_env = Environment(loader=FileSystemLoader(Path(__file__).with_name("templates")),
                   autoescape=select_autoescape(["html"]))

# All layouts are single-column with real text, so all stay ATS-friendly.
# For each, try the first font size, then shrink a little to stay on one page.
LAYOUTS = {
    # A short CV is set larger so it uses the page; a long one shrinks to fit.
    # "base": the usual size (Word, and for measuring how long a CV is).
    "classico": {"name": "Clássico", "desc": "simples, preto e branco",
                 "sizes": (12, 11.5, 11, 10.5, 10, 9.5, 9), "base": 10.5},
    "moderno": {"name": "Moderno", "desc": "nome e títulos a cor",
                "sizes": (12, 11.5, 11, 10.5, 10, 9.5, 9), "base": 10.5},
    "compacto": {"name": "Compacto", "desc": "cabe mais numa página",
                 "sizes": (10.5, 10, 9.5, 9, 8.5, 8), "base": 9.5},
}
DEFAULT_LAYOUT = "classico"
FONT_SIZES = LAYOUTS[DEFAULT_LAYOUT]["sizes"]


class TooLong(Exception):
    """The CV does not fit on one page even at the smallest font size."""


def _layout(layout):
    return layout if layout in LAYOUTS else DEFAULT_LAYOUT


def sections(cv):
    """Education first for students (the default), experience first for people
    who already work. Flow sets cv["education_first"] from the profile."""
    order = [("Formação", "education"), ("Experiência", "experience")]
    order = order if cv.get("education_first", True) else order[::-1]
    return order + [("Projectos", "projects")]


LISTS = [("Competências", "skills"), ("Certificações", "certifications"), ("Línguas", "languages")]


def list_sections(cv):
    """(title, lines) for the short lists. Grouped skills ('Linguagens: Python,
    SQL') and certificates get a line each; anything else is one comma line."""
    out = []
    for title, key in LISTS:
        items = [x for x in cv.get(key) or [] if x]
        if not items:
            continue
        one_each = key == "certifications" or any(":" in x for x in items)
        out.append((title, items if one_each else [", ".join(items)]))
    return out


def render_html(cv, font_pt=None, layout=DEFAULT_LAYOUT):
    layout = _layout(layout)
    font_pt = font_pt or LAYOUTS[layout]["sizes"][0]
    return _env.get_template("cv.html").render(cv=cv, font_pt=font_pt, layout=layout,
                                               sections=sections(cv), lists=list_sections(cv))


def render_pdf(cv, layout=DEFAULT_LAYOUT):
    from weasyprint import HTML  # imported lazily: needs system Pango libraries

    layout = _layout(layout)
    pages = 2 if cv.get("two_pages") else 1          # "Mais longo" may take two pages
    for size in LAYOUTS[layout]["sizes"]:
        doc = HTML(string=render_html(cv, size, layout)).render()
        if len(doc.pages) <= pages:
            return doc.write_pdf()
    raise TooLong()


def page_count(cv, layout=DEFAULT_LAYOUT):
    """Pages at the layout's largest font: how long the CV really is.
    None when the PDF library isn't installed."""
    try:
        from weasyprint import HTML
    except (ImportError, OSError):
        return None
    layout = _layout(layout)
    return len(HTML(string=render_html(cv, LAYOUTS[layout]["base"], layout)).render().pages)


def is_thin(cv, share=0.55, layout=DEFAULT_LAYOUT):
    """True when the CV fills less than `share` of one page at the usual size:
    it is rendered with an empty block taking the rest; still one page means
    the content is shorter. None when the PDF library isn't installed."""
    try:
        from weasyprint import HTML
    except (ImportError, OSError):
        return None
    layout = _layout(layout)
    html = render_html(cv, LAYOUTS[layout]["base"], layout).replace(
        "</body>", f'<div style="height:{(1 - share) * 267:.0f}mm"></div></body>')   # 267mm: A4 inside the margins
    return len(HTML(string=html).render().pages) == 1


def filename(cv):
    name = unicodedata.normalize("NFKD", cv.get("name") or "CV")
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "CV"
    return f"CV_{name}.pdf"
