"""Render a CV dict to a one-page, ATS-friendly PDF (HTML template -> WeasyPrint)."""
import re
import unicodedata
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

_env = Environment(loader=FileSystemLoader(Path(__file__).with_name("templates")),
                   autoescape=select_autoescape(["html"]))

# Try the normal size first, then shrink a little to stay on one page.
FONT_SIZES = (10.5, 10, 9.5, 9)


class TooLong(Exception):
    """The CV does not fit on one page even at the smallest font size."""


def render_html(cv, font_pt=FONT_SIZES[0]):
    return _env.get_template("cv.html").render(cv=cv, font_pt=font_pt)


def render_pdf(cv):
    from weasyprint import HTML  # imported lazily: needs system Pango libraries

    for size in FONT_SIZES:
        doc = HTML(string=render_html(cv, size)).render()
        if len(doc.pages) == 1:
            return doc.write_pdf()
    raise TooLong()


def filename(cv):
    name = unicodedata.normalize("NFKD", cv.get("name") or "CV")
    name = "".join(c for c in name if not unicodedata.combining(c))
    name = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_") or "CV"
    return f"CV_{name}.pdf"
