"""Editable CV as a Word file (.docx), for students who want to change it in
Word, WPS Office or Google Docs.

Same content and order as the PDF (templates/cv.html): one column, real text,
no tables or images, so it stays ATS-friendly. Each PDF layout has a Word
look: Clássico black and white, Moderno with teal name and headings,
Compacto smaller. Section headings use Word's own heading styles, so the
document outline and screen readers work.
"""
import io

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt, RGBColor

import pdf

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MIME = {".pdf": "application/pdf", ".docx": DOCX_MIME}


def mime_for(name):
    """Content type of a CV file we send, from its extension."""
    return MIME.get(name[name.rfind("."):].lower(), "application/octet-stream")


FONT = "Arial"   # the PDF uses Liberation Sans, which has Arial's metrics
TEAL = RGBColor(0x0F, 0x5C, 0x6E)
BLACK = RGBColor(0x11, 0x11, 0x11)
GREY = RGBColor(0x55, 0x55, 0x55)

# Same sections and order as the PDF: students put education first.
SECTIONS = [("Formação", "education"), ("Experiência", "experience")]
LISTS = [("Competências", "skills"), ("Línguas", "languages")]


def filename(cv):
    return pdf.filename(cv)[:-len(".pdf")] + ".docx"


def _set_font(style_or_run, size=None, bold=None, color=None):
    """Set the font everywhere Word looks for it (theme fonts would win otherwise)."""
    font = style_or_run.font
    font.name = FONT
    if size is not None:
        font.size = Pt(size)
    if bold is not None:
        font.bold = bold
    if color is not None:
        font.color.rgb = color
    element = style_or_run.element
    rpr = element.get_or_add_rPr()
    fonts = rpr.find(qn("w:rFonts"))
    if fonts is None:
        fonts = OxmlElement("w:rFonts")
        rpr.append(fonts)
    for attr in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
        fonts.set(qn(attr), FONT)
    for attr in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
        fonts.attrib.pop(qn(attr), None)


def _spacing(paragraph_format, before=0, after=0):
    paragraph_format.space_before = Pt(before)
    paragraph_format.space_after = Pt(after)


def _bottom_border(paragraph, color):
    """A thin line under a heading, like the PDF."""
    ppr = paragraph._p.get_or_add_pPr()
    border = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")          # eighths of a point: 0.75 pt
    bottom.set(qn("w:space"), "1")
    bottom.set(qn("w:color"), str(color))
    border.append(bottom)
    ppr.append(border)


def render_docx(cv, layout=pdf.DEFAULT_LAYOUT):
    layout = layout if layout in pdf.LAYOUTS else pdf.DEFAULT_LAYOUT
    size = pdf.LAYOUTS[layout]["sizes"][0]
    modern = layout == "moderno"
    accent = TEAL if modern else BLACK

    doc = Document()
    sec = doc.sections[0]
    sec.page_height, sec.page_width = Mm(297), Mm(210)          # A4
    sec.top_margin = sec.bottom_margin = Mm(15)
    sec.left_margin = sec.right_margin = Mm(16)

    styles = doc.styles
    _set_font(styles["Normal"], size=size, color=BLACK)
    _spacing(styles["Normal"].paragraph_format)
    styles["Normal"].paragraph_format.line_spacing = 1.15
    _set_font(styles["Title"], size=round(size * (2.1 if modern else 1.8)), bold=True, color=accent)
    _spacing(styles["Title"].paragraph_format, after=2)
    # The default Title style has a coloured bottom border; remove it.
    tppr = styles["Title"].element.get_or_add_pPr()
    for b in tppr.findall(qn("w:pBdr")):
        tppr.remove(b)
    _set_font(styles["Heading 1"], size=round(size * (1.2 if modern else 1.1), 1), bold=True, color=accent)
    _spacing(styles["Heading 1"].paragraph_format, before=9 if layout != "compacto" else 6, after=3)
    styles["Heading 1"].paragraph_format.keep_with_next = True
    _set_font(styles["List Bullet"], size=size, color=BLACK)
    _spacing(styles["List Bullet"].paragraph_format)

    def heading(title):
        h = doc.add_heading(title if modern else title.upper(), level=1)
        _bottom_border(h, accent)
        return h

    doc.add_paragraph(cv.get("name") or "", style="Title")
    if cv.get("contact"):
        p = doc.add_paragraph()
        run = p.add_run(cv["contact"])
        if modern:
            run.font.color.rgb = GREY
        _spacing(p.paragraph_format, after=6)

    if cv.get("summary"):
        heading("Perfil")
        doc.add_paragraph(cv["summary"])

    for title, key in SECTIONS:
        entries = cv.get(key) or []
        if not entries:
            continue
        heading(title)
        for e in entries:
            p = doc.add_paragraph()
            _spacing(p.paragraph_format, before=2)
            p.paragraph_format.keep_with_next = bool(e.get("details"))
            head = e.get("title") or ""
            if e.get("org"):
                head = f"{head}, {e['org']}" if head else e["org"]
            p.add_run(head).bold = True
            if e.get("dates"):
                d = p.add_run(f" | {e['dates']}")
                if modern:
                    d.font.color.rgb = GREY
            for detail in e.get("details") or []:
                doc.add_paragraph(detail, style="List Bullet")

    for title, key in LISTS:
        if cv.get(key):
            heading(title)
            doc.add_paragraph(", ".join(cv[key]))
    if cv.get("extras"):
        heading("Outros")
        for x in cv["extras"]:
            doc.add_paragraph(x, style="List Bullet")

    props = doc.core_properties
    props.title = f"CV - {cv.get('name') or ''}".strip(" -")
    props.author = cv.get("name") or ""
    props.last_modified_by = cv.get("name") or ""
    props.comments = props.keywords = props.subject = props.category = ""

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()
