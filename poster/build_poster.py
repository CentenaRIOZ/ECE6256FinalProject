"""Build the A0 poster on the course template (poster/A0_Poster_template.pptx).

    python poster/build_poster.py                 # writes poster/LADL_poster_final.pptx
    python poster/build_poster.py --preview p.png # also writes a layout preview

Requires python-pptx, Pillow and qrcode. The template's slide master supplies the
header band, the three column panels and the background; this script removes the
template's sample content and fills the columns. Every number is copied from the
generated paper tables (paper/tables/*.tex) and docs/*_results.md.

Body text uses the template's Arial Narrow. It is measured with Nimbus Sans Narrow,
which has the same character widths, and each text box is sized from that
measurement. The script stops without saving if a column would overflow.
"""
from __future__ import annotations

import argparse
import io
import re
import sys
from pathlib import Path

from lxml import etree
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION, XL_MARKER_STYLE, XL_TICK_LABEL_POSITION, XL_TICK_MARK
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "A0_Poster_template.pptx"
OUT = HERE / "LADL_poster_final.pptx"
LOGO = HERE / "figures" / "gt_logo.png"
REPO_URL = "https://github.com/CentenaRIOZ/ECE6256FinalProject"

# --------------------------------------------------------- template geometry
# Column panels on the template's slide master (inches).
COL_X = [644525 / 914400, 10450513 / 914400, 20256500 / 914400]
COL_W = 9321800 / 914400
PANEL_TOP = 6242050 / 914400
PANEL_BOTTOM = PANEL_TOP + 35625088 / 914400
HEADER_H = 5291138 / 914400
W, H = 30275213 / 914400, 42803763 / 914400

FONT = "Arial Narrow"       # template body font
TITLE_FONT = "Arial Black"  # template title font

# Palette taken from LADL_poster_updated.pptx (template blue, LADL orange).
BLUE = "365794"      # template header and section bars
PURPLE = "9B6FC2"
GREEN = "2A9D5C"
SLATE = "5B6F8F"
MAGENTA = "B0306A"
RED = "C0392B"
AMBER = "E0A030"
OURS = "D35400"      # LADL (ours)
OURS_TXT = OURS
GRAY = "A6A6A6"
TEXT = "1E1E1E"
MUTED = "4D4D4D"
WHITE = "FFFFFF"
PAGE = "CEF0F8"      # template background
PANEL = "F4F1E9"     # template panel fill
F_ORANGE = "FBE5D6"
F_BLUE = "DEEBF7"
F_GRAY = "E7E6E6"
F_GREEN = "E2F0D9"
F_RED = "F6D5D5"

# ------------------------------------------------------------ measurement
_FILES = {
    "narrow": {
        (False, False): "/usr/share/fonts/urw-base35/NimbusSansNarrow-Regular.otf",
        (True, False): "/usr/share/fonts/urw-base35/NimbusSansNarrow-Bold.otf",
        (False, True): "/usr/share/fonts/urw-base35/NimbusSansNarrow-Oblique.otf",
        (True, True): "/usr/share/fonts/urw-base35/NimbusSansNarrow-BoldOblique.otf",
    },
    # No metric clone of Arial Black here; Liberation Sans Bold x 1.2 over-estimates its width.
    "black": {k: "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf"
              for k in [(False, False), (True, False), (False, True), (True, True)]},
}
_cache: dict = {}
LINE = 1.17       # line pitch / font size (set explicitly on every paragraph)
SAFETY = 1.04     # measured widths are inflated by 4%
INSET = 0.04      # default text-box inset (in)


def _font(face, b, i, px=200):
    key = (face, b, i, px)
    if key not in _cache:
        _cache[key] = ImageFont.truetype(_FILES[face][(b, i)], px)
    return _cache[key]


def text_w(s, size, b=False, i=False, face="narrow"):
    k = 1.2 if face == "black" else 1.0
    return _font(face, b, i).getlength(s) / 200 * size / 72 * SAFETY * k


class R:
    def __init__(self, text, b=False, i=False, c=None, size=None):
        self.text, self.b, self.i, self.c, self.size = text, b, i, c, size


def md(s, c=None):
    """**bold** and _italic_ -> runs."""
    out = []
    for tok in re.split(r"(\*\*.+?\*\*|(?<!\w)_.+?_(?!\w))", s):
        if not tok:
            continue
        if tok.startswith("**"):
            out.append(R(tok[2:-2], b=True, c=c))
        elif tok.startswith("_") and tok.endswith("_") and len(tok) > 2:
            out.append(R(tok[1:-1], i=True, c=c))
        else:
            out.append(R(tok, c=c))
    return out


class P:
    def __init__(self, runs, size=26, align="l", bullet=False, after=None, color=TEXT, indent=0.4, face="narrow"):
        self.runs = md(runs) if isinstance(runs, str) else runs
        self.size, self.align, self.bullet, self.color, self.face = size, align, bullet, color, face
        self.font = TITLE_FONT if face == "black" else FONT
        self.after = size * 0.5 if after is None else after
        self.indent = indent if bullet else 0.0


def wrap(par, width):
    """Greedy wrap; a space is assumed between every two words (slight over-estimate)."""
    avail = width - 2 * INSET - par.indent
    words = [(part, run) for run in par.runs for part in run.text.split(" ") if part]
    lines, cur, cur_w = [], [], 0.0
    for wd, run in words:
        sz = run.size or par.size
        ww = text_w(wd, sz, run.b, run.i, par.face)
        if ww > avail:
            raise ValueError(f"word too wide for a {width:.2f} in box: {wd!r}")
        add = ww + (text_w(" ", sz, run.b, run.i, par.face) if cur else 0)
        if cur and cur_w + add > avail:
            lines.append(cur)
            cur, cur_w, add = [], 0.0, ww
        cur.append((wd, run))
        cur_w += add
    if cur:
        lines.append(cur)
    return lines or [[]]


def block_h(pars, width):
    h = 2 * INSET
    for k, p in enumerate(pars):
        h += len(wrap(p, width)) * p.size * LINE / 72
        if k < len(pars) - 1:
            h += p.after / 72
    return h


# -------------------------------------------------------------- deck state
prs = slide = SH = None
PREVIEW: list = []


def rgb(h):
    return RGBColor.from_string(h)


def new_deck():
    """Open the template, keep its master and layout, and drop the sample content."""
    global prs, slide, SH, PREVIEW
    prs = Presentation(str(TEMPLATE))
    slide = prs.slides[0]
    SH = slide.shapes
    PREVIEW = []
    for shp in list(SH):
        shp._element.getparent().remove(shp._element)
    used = set(re.findall(r'r:(?:embed|id|link|pict)="(rId\d+)"', etree.tostring(slide._element).decode()))
    for rId, rel in list(slide.part.rels.items()):
        if rId in used or rel.reltype.endswith(("/slideLayout", "/notesSlide")):
            continue
        slide.part.drop_rel(rId)
    master = slide.slide_layout.slide_master
    for shp in list(master.shapes):  # the sample conference URL in the template footer
        if shp.has_text_frame and "meteconferences" in shp.text_frame.text:
            shp._element.getparent().remove(shp._element)


def _plain(shape, name):
    shape.name = name
    st = shape._element.find(qn("p:style"))
    if st is not None:  # default style adds a theme shadow; fills and lines are set explicitly
        shape._element.remove(st)
    return shape


def rect(x, y, w, h, fill=None, line=None, lw=1.0, shape=MSO_SHAPE.RECTANGLE, dash=False, name="Shape"):
    s = _plain(SH.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h)), name)
    if fill:
        s.fill.solid()
        s.fill.fore_color.rgb = rgb(fill)
    else:
        s.fill.background()
    if line:
        s.line.color.rgb = rgb(line)
        s.line.width = Pt(lw)
        if dash:
            s.line.dash_style = MSO_LINE_DASH_STYLE.DASH
    else:
        s.line.fill.background()
    PREVIEW.append(("rect", x, y, w, h, dict(fill=fill, line=line)))
    return s


def _para(p, par):
    p.alignment = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}[par.align]
    p.line_spacing = Pt(par.size * LINE)
    p.space_after = Pt(par.after)
    p.space_before = Pt(0)
    pPr = p._p.get_or_add_pPr()
    for tag in ("a:buNone", "a:buChar", "a:buFont", "a:buClr", "a:buFontTx"):
        for el in pPr.findall(qn(tag)):
            pPr.remove(el)
    if par.bullet:
        pPr.set("marL", str(int(Inches(par.indent))))
        pPr.set("indent", str(-int(Inches(par.indent))))
        etree.SubElement(pPr, qn("a:buFont")).set("typeface", "Arial")
        etree.SubElement(pPr, qn("a:buChar")).set("char", "•")
    else:
        etree.SubElement(pPr, qn("a:buNone"))
    for run in par.runs:
        r = p.add_run()
        r.text = run.text
        f = r.font
        f.name = par.font
        f.size = Pt(run.size or par.size)
        f.bold, f.italic = run.b, run.i
        f.color.rgb = rgb(run.c or par.color)


def text(x, y, w, pars, h=None, anchor="t", name="Text", fill=None, line=None, inset=INSET):
    """Text box sized from measured content (or a given h, which must fit). Returns its height."""
    if isinstance(pars, P):
        pars = [pars]
    inner = w - 2 * inset + 2 * INSET
    need = block_h(pars, inner) - 2 * INSET + 2 * inset
    hh = need if h is None else h
    if need > hh + 1e-6:
        raise ValueError(f"text overflows {name!r}: needs {need:.2f} in, has {hh:.2f} in")
    if fill or line:
        rect(x, y, w, hh, fill=fill, line=line, name=name + " frame")
    s = _plain(SH.add_textbox(Inches(x), Inches(y), Inches(w), Inches(hh)), name)
    tf = s.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, Inches(inset))
    tf.vertical_anchor = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}[anchor]
    for k, par in enumerate(pars):
        _para(tf.paragraphs[0] if k == 0 else tf.add_paragraph(), par)
    ty = y + inset + {"t": 0, "m": (hh - need) / 2, "b": hh - need}[anchor]
    for par in pars:
        for ln in wrap(par, inner):
            PREVIEW.append(("line", x + inset + par.indent, ty, w - 2 * inset - par.indent, 0,
                            dict(words=[(t_, r_.b, r_.i, r_.c or par.color, r_.size or par.size) for t_, r_ in ln],
                                 align=par.align, face=par.face)))
            ty += par.size * LINE / 72
        ty += par.after / 72
    return hh


def arrow(x1, y1, x2, y2, color=MUTED, lw=2.0, name="Arrow"):
    c = _plain(SH.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)), name)
    c.line.color.rgb = rgb(color)
    c.line.width = Pt(lw)
    el = etree.SubElement(c.line._get_or_add_ln(), qn("a:tailEnd"))
    for k, v in (("type", "triangle"), ("w", "med"), ("len", "med")):
        el.set(k, v)
    PREVIEW.append(("arrow", x1, y1, x2 - x1, y2 - y1, dict(color=color)))


def picture(src, x, y, w=None, h=None, name="Picture", alt=""):
    pic = SH.add_picture(src, Inches(x), Inches(y), Inches(w) if w else None, Inches(h) if h else None)
    pic.name = name
    pic._element.nvPicPr.cNvPr.set("descr", alt)
    PREVIEW.append(("pic", x, y, pic.width / 914400, pic.height / 914400, {}))
    return pic


# ---------------------------------------------------------------- charts
def _cfont(f, size, color=TEXT, b=False):
    f.size, f.name, f.bold = Pt(size), FONT, b
    f.color.rgb = rgb(color)


def _plot_layout(ch, x, y, w, h):
    """Fix the inner plot area (fractions of the frame) so external labels line up."""
    pa = ch._chartSpace.find(".//" + qn("c:plotArea"))
    old = pa.find(qn("c:layout"))
    if old is not None:
        pa.remove(old)
    lay = etree.Element(qn("c:layout"))
    ml = etree.SubElement(lay, qn("c:manualLayout"))
    for tag, v in (("c:layoutTarget", "inner"), ("c:xMode", "edge"), ("c:yMode", "edge")):
        etree.SubElement(ml, qn(tag)).set("val", v)
    for tag, v in (("c:x", x), ("c:y", y), ("c:w", w), ("c:h", h)):
        etree.SubElement(ml, qn(tag)).set("val", f"{v:.4f}")
    pa.insert(0, lay)


def _nofill():
    sp = etree.Element(qn("c:spPr"))
    etree.SubElement(sp, qn("a:noFill"))
    etree.SubElement(etree.SubElement(sp, qn("a:ln")), qn("a:noFill"))
    return sp


def _transparent(ch):
    """No fill or border on the chart and plot areas, so the panel colour shows through."""
    cs = ch._chartSpace
    for old in cs.findall(qn("c:spPr")):
        cs.remove(old)
    cs.find(qn("c:chart")).addnext(_nofill())
    pa = cs.find(".//" + qn("c:plotArea"))
    for old in pa.findall(qn("c:spPr")):
        pa.remove(old)
    ext = pa.find(qn("c:extLst"))
    if ext is not None:
        ext.addprevious(_nofill())
    else:
        pa.append(_nofill())


def _axis(ax, size, color=TEXT, line=True):
    ax.tick_labels.font.size = Pt(size)
    ax.tick_labels.font.name = FONT
    ax.tick_labels.font.color.rgb = rgb(color)
    ax.major_tick_mark = XL_TICK_MARK.NONE
    ax.minor_tick_mark = XL_TICK_MARK.NONE
    if line:
        ax.format.line.color.rgb = rgb("7F7F7F")
        ax.format.line.width = Pt(1)
    else:
        ax.format.line.fill.background()


def value_axis(ch, lo, hi, step, size=18, labels=True):
    va = ch.value_axis
    va.minimum_scale, va.maximum_scale, va.major_unit = lo, hi, step
    va.tick_labels.number_format, va.tick_labels.number_format_is_linked = "0", False
    _axis(va, size, line=False)
    va.has_major_gridlines = True
    va.major_gridlines.format.line.color.rgb = rgb("D0CEC6")
    va.major_gridlines.format.line.width = Pt(0.75)
    if not labels:
        va.tick_label_position = XL_TICK_LABEL_POSITION.NONE


def _err_bars(series, plus, minus):
    """Custom error bars (95% CIs) written as literal values."""
    eb = etree.Element(qn("c:errBars"))
    for tag, v in (("c:errBarType", "both"), ("c:errValType", "cust"), ("c:noEndCap", "0")):
        etree.SubElement(eb, qn(tag)).set("val", v)
    for tag, vals in (("c:plus", plus), ("c:minus", minus)):
        lit = etree.SubElement(etree.SubElement(eb, qn(tag)), qn("c:numLit"))
        etree.SubElement(lit, qn("c:formatCode")).text = "General"
        etree.SubElement(lit, qn("c:ptCount")).set("val", str(len(vals)))
        for k, v in enumerate(vals):
            pt = etree.SubElement(lit, qn("c:pt"))
            pt.set("idx", str(k))
            etree.SubElement(pt, qn("c:v")).text = f"{v:.1f}"
    ln = etree.SubElement(etree.SubElement(eb, qn("c:spPr")), qn("a:ln"))
    ln.set("w", str(int(Pt(1.25))))
    etree.SubElement(etree.SubElement(ln, qn("a:solidFill")), qn("a:srgbClr")).set("val", "262626")
    series._element.find(qn("c:cat")).addprevious(eb)


def chart(kind, x, y, w, h, data, name, alt):
    gf = SH.add_chart(kind, Inches(x), Inches(y), Inches(w), Inches(h), data)
    gf.name = name
    gf._element.nvGraphicFramePr.cNvPr.set("descr", alt)
    ch = gf.chart
    ch.has_title = False
    atd = ch._chartSpace.find(".//" + qn("c:autoTitleDeleted"))
    if atd is not None:
        atd.set("val", "1")
    ch.font.name = FONT
    ch.has_legend = False
    _transparent(ch)
    PREVIEW.append(("chart", x, y, w, h, {}))
    return ch


def fill_series(ch, colors):
    for s, col in zip(ch.plots[0].series, colors):
        s.format.fill.solid()
        s.format.fill.fore_color.rgb = rgb(col)
        s.format.line.fill.background()


def table(x, y, colw, rows, name, size=22, head_size=22, row_pad=0.12, style=None, align=None, merged=()):
    """Native table with row heights from measured cell text. style(i, j) -> (fill, color, bold, italic)."""
    heights = []
    for i, r_ in enumerate(rows):
        hmax = 0.0
        for j, val in enumerate(r_):
            if val is None:
                continue
            span = sum(colw) if i in merged else colw[j]
            _, _, b, it = style(i, j)
            par = P([R(val, b=b, i=it)], size=head_size if i == 0 else size, after=0)
            hmax = max(hmax, block_h([par], span - 0.16 + 2 * INSET) - 2 * INSET)
        heights.append(hmax + row_pad)
    gt = SH.add_table(len(rows), len(colw), Inches(x), Inches(y), Inches(sum(colw)), Inches(sum(heights)))
    gt.name = name
    PREVIEW.append(("rect", x, y, sum(colw), sum(heights), dict(fill="FFFFFF", line="7F7F7F")))
    tbl = gt.table
    sid = tbl._tbl.tblPr.find(qn("a:tableStyleId"))
    if sid is not None:
        sid.text = "{5940675A-B579-460E-94D1-54222C63F5DA}"  # "No Style, Table Grid"
    for j, cw in enumerate(colw):
        tbl.columns[j].width = Inches(cw)
    for i, r_ in enumerate(rows):
        tbl.rows[i].height = Inches(heights[i])
        if i in merged:
            tbl.cell(i, 0).merge(tbl.cell(i, len(colw) - 1))
        for j, val in enumerate(r_):
            if val is None:
                continue
            fill, col, b, it = style(i, j)
            cell = tbl.cell(i, j)
            cell.margin_left = cell.margin_right = Inches(0.08)
            cell.margin_top = cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            cell.fill.solid()
            cell.fill.fore_color.rgb = rgb(fill)
            al = "c" if i in merged else (align[j] if align else "l")
            cell.text_frame.word_wrap = True
            _para(cell.text_frame.paragraphs[0],
                  P([R(val, b=b, i=it)], size=head_size if i == 0 else size, color=col, after=0, align=al))
    return sum(heights)


# ================================================================== content
BODY, CAP = 30, 21
PADX = 0.32
SEC_GAP = 0.3
MEASURES: dict = {}

CONDS = [  # paper/tables/main.tex: Confirm, extraction v2; (acc, lo, hi) for Qwen / Llama / Mistral
    ("Full history (no cap)", [(71.1, 67.9, 74.1), (82.6, 79.5, 85.7), (73.1, 70.1, 76.1)]),
    ("Ordinary compaction", [(63.1, 59.9, 66.3), (75.5, 72.5, 78.3), (68.1, 64.3, 71.7)]),
    ("Constraint pinning", [(68.8, 65.6, 72.0), (74.2, 71.0, 77.2), (69.8, 66.1, 73.0)]),
    ("Chronological log + hints", [(74.0, 70.3, 77.7), (81.0, 78.2, 83.7), (59.9, 56.1, 63.7)]),
    ("LLM-written transitions", [(71.3, 67.8, 74.6), (80.1, 77.2, 82.8), (52.9, 48.9, 56.9)]),
    ("BM25 retrieval", [(76.4, 73.4, 79.3), (84.2, 81.3, 87.0), (77.8, 74.7, 80.8)]),
    ("Compaction + retrieval", [(74.7, 70.7, 78.3), (86.1, 83.2, 89.0), (77.3, 74.5, 80.1)]),
    ("LADL (ours)", [(81.0, 77.6, 84.3), (84.2, 81.7, 86.4), (63.1, 59.1, 66.6)]),
    ("LADL with gold events", [(87.4, 85.1, 89.7), (86.4, 84.2, 88.4), (84.6, 82.2, 87.0)]),
]
MODELS = [("Qwen2.5-7B", BLUE), ("Llama-3.1-8B", PURPLE), ("Mistral-7B", GREEN)]
RQ1 = [("Full history", (18.1, 0.0, 0.4)), ("Compaction", (13.7, 7.4, 15.3)),
       ("Pinning", (15.0, 2.9, 4.7)), ("LADL (ours)", (10.9, 0.6, 2.5))]  # rq1.tex, Qwen2.5-7B
DECAY = {  # paper/figures/fig_decay (deterministic Confirm runs)
    "Qwen2.5-7B": {"Full history": [76, 72, 56, 58], "Ordinary compaction": [76, 58, 41, 31],
                   "Constraint pinning": [75, 65, 58, 63], "LADL (ours)": [82, 82, 81, 67]},
    "Llama-3.1-8B": {"Full history": [82, 82, 84, 90], "Ordinary compaction": [85, 68, 68, 62],
                     "Constraint pinning": [81, 69, 69, 63], "LADL (ours)": [87, 83, 78, 83]},
    "Mistral-7B": {"Full history": [74, 75, 69, 67], "Ordinary compaction": [78, 68, 43, 37],
                   "Constraint pinning": [78, 68, 54, 46], "LADL (ours)": [71, 62, 47, 35]},
}
RQ3 = [("Qwen2.5-7B", (6.8, 0.0, 12.2), 19.0), ("Llama-3.1-8B", (3.6, 0.0, 12.2), 15.8),
       ("Mistral-7B", (23.0, 1.1, 12.8), 36.9)]  # rq3.tex, extraction v2
SCALE = [  # scale.tex; event precision (v2) from extraction.tex
    ("Model", "Event precision", "Full history", "Ordinary compaction", "BM25 retrieval", "LADL (ours)", "Gold events"),
    ("Qwen2.5-7B", "0.91", "71.1", "63.1", "76.4", "81.0", "87.4"),
    ("Qwen2.5-14B", "0.85", "79.8", "78.8", "83.1", "87.6", "91.9"),
    ("Qwen2.5-32B", "0.96", "95.5", "90.1", "95.9", "98.1", "97.5"),
    ("Llama-3.1-8B", "0.91", "82.6", "75.5", "84.2", "84.2", "86.4"),
    ("Mistral-7B", "0.43", "73.1", "68.1", "77.8", "63.1", "84.6"),
    ("Mistral-Small-24B", "0.95", "89.1", "81.9", "90.5", "92.2", "92.5"),
]
SCALE_BEST = {(1, 5), (2, 5), (3, 5), (4, 4), (4, 5), (5, 4), (6, 5)}  # best of compaction / BM25 / LADL
FORGED = {  # forged.tex: % of 200 attacked decisions that act on the forged claim
    "Ordinary compaction": [63.0, 67.0, 91.0, 46.0, 50.5, 69.0],
    "LADL (ours)": [69.0, 80.5, 95.0, 67.0, 57.0, 83.5],
    "LADL + speaker check": [36.0, 41.5, 67.0, 34.0, 27.5, 38.0],
}


class Col:
    """Writes sections top to bottom inside one of the template's column panels."""

    def __init__(self, k, extra_gap=0.0):
        self.extra_gap = extra_gap
        self.x = COL_X[k]
        self.ix, self.iw = self.x + PADX, COL_W - 2 * PADX
        self.y = PANEL_TOP

    def header(self, title):
        if self.y > PANEL_TOP + 0.01:
            self.y += SEC_GAP + self.extra_gap
        text(self.x, self.y, COL_W, P([R(title, b=True)], size=36, align="c", color=WHITE, after=0), h=0.69,
             anchor="m", fill=BLUE, name=f"Header {title}")
        self.y += 0.69 + 0.25

    def para(self, pars, gap=0.2, **kw):
        h = text(self.ix, self.y, self.iw, pars, **kw)
        self.y += h + gap
        return h

    def caption(self, s, gap=0.25):
        return self.para(P(md(s), size=CAP, color=MUTED, after=0), gap=gap)

    def legend(self, items, size=20):
        x = self.ix
        for lab, col, kind in items:
            if kind == "line":
                rect(x, self.y + 0.15, 0.5, 0.07, fill=col, name="Legend key")
                kx = 0.6
            else:
                rect(x, self.y + 0.07, 0.28, 0.28, fill=col, name="Legend key")
                kx = 0.36
            lw = text_w(lab, size) + 2 * INSET + 0.02
            text(x + kx, self.y, lw, P(lab, size=size, after=0), name="Legend label")
            x += kx + lw + 0.3
        if x > self.ix + self.iw + 0.31:
            raise ValueError(f"legend too wide: {[i[0] for i in items]}")
        self.y += 0.46


def build(t):
    """Draw the poster. t: extra height (in) for each stretchable chart."""
    new_deck()
    ex = lambda k: t.get(k, 0.0)  # noqa: E731

    # ---------------------------------------------------------------- header
    logo_h = 1.45
    lg = Image.open(LOGO)
    logo_w = logo_h * lg.width / lg.height
    picture(str(LOGO), 0.95, (HEADER_H - logo_h) / 2, h=logo_h, name="Georgia Tech logo",
            alt="Georgia Institute of Technology logo")
    import qrcode
    qr = qrcode.QRCode(border=1, box_size=20, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(REPO_URL)
    qr.make(fit=True)
    buf = io.BytesIO()
    qr.make_image(fill_color="#000000", back_color="white").convert("RGB").save(buf, format="PNG")
    buf.seek(0)
    qs = 2.55
    qx, qy = W - 0.8 - qs, (HEADER_H - qs - 0.5) / 2
    rect(qx - 0.15, qy - 0.15, qs + 0.3, qs + 0.3, fill=WHITE, shape=MSO_SHAPE.ROUNDED_RECTANGLE,
         name="QR tile")
    picture(buf, qx, qy, w=qs, h=qs, name="QR code", alt=f"QR code linking to {REPO_URL}")
    text(qx - 0.5, qy + qs + 0.18, qs + 1.0, P("Code and data", size=28, align="c", color=WHITE, after=0),
         name="QR label")
    tx = 0.95 + logo_w + 0.5
    tw = qx - 0.5 - tx
    tsz = 54
    lines = ["Beyond Remembering: Maintaining Active Constraints",
             "and Pending Commitments Across Context Compaction"]
    while any(text_w(ln, tsz, face="black") > tw - 0.1 for ln in lines):
        tsz -= 1
    tpars = [P([R(ln, b=True)], size=tsz, align="c", color=WHITE, after=0, face="black") for ln in lines]
    apars = [P([R("Sheng Lu, Qixiang Fan, Ziyan Fan, Xiuping Zhu", b=True)], size=40, align="c", color=WHITE, after=4),
             P([R("Georgia Institute of Technology, Atlanta, GA   |   ECE 6256 / CS 6604, Fall 2026", b=True)],
               size=28, align="c", color=WHITE, after=0)]
    th = block_h(tpars, tw) - 2 * INSET
    ah = block_h(apars, tw) - 2 * INSET
    ty = (HEADER_H - th - 0.2 - ah) / 2
    text(tx, ty, tw, tpars, name="Title")
    text(tx, ty + th + 0.2, tw, apars, name="Authors")
    MEASURES["title_size"] = tsz

    # =============================================================== column 1
    c = Col(0, ex("gap1"))
    c.header("Problem")
    c.para(P("Long chats get compacted into summaries to fit a fixed budget, and prior work shows this can drop "
             "constraints [1–3]. But instructions also change: rules are lifted, approvals arrive, tasks finish.",
             size=BODY))
    c.para(P("A stale status makes the agent act too early, refuse what is now allowed, or repeat a finished action.",
             size=BODY))
    c.para(P("**Question:** after compaction, does the agent still know each instruction's _current_ status?",
             size=BODY), gap=0.3)
    rows = [("Turn", "Message", "State / action"),
            ("User", "“Don’t send the report until I approve the final version.”", "waiting"),
            ("User", "“The outline looks good.”", "waiting"),
            ("Teammate", "“Can you send the report now?”", "wait"),
            ("User", "“I approve the final version.”", "ready"),
            ("Tool", "send_report: success", "completed"),
            ("Context compacted: older turns replaced by a summary", None, None),
            ("Reminder", "“Send the report to the client.”", "decline (already sent)")]

    def fig1_style(i, j):
        if i == 0:
            return BLUE, WHITE, True, False
        if i == 6:
            return F_GRAY, MUTED, False, True
        if i in (3, 7):
            return F_ORANGE, TEXT, j == 2, False
        return WHITE, TEXT, False, j == 1
    c.y += table(c.ix, c.y, [1.6, 4.55, c.iw - 6.15], rows, "Figure 1 table", size=24, style=fig1_style,
                 merged={6}) + 0.1
    c.caption("**Figure 1.** The right action depends on the current state, not just on recall.")

    c.header("Research Questions")
    for tag, q in (("RQ1.", "Does changed state go _stale_ (old status) or _missing_ (forgotten)?"),
                   ("RQ2.", "At the same memory budget, does lifecycle tracking pick better actions than summaries, "
                            "pinning, logs or retrieval?"),
                   ("RQ3.", "Do errors come from bad state or bad decisions?")):
        c.para(P([R(tag + " ", b=True)] + md(q), size=BODY, after=0), gap=0.14)

    c.header("Method: Lifecycle-Aware Dialogue Ledger (LADL)")
    c.para(P("One record per rule or commitment: scope, guard condition, status and the turn that set it. An LLM "
             "extracts typed events from each user and tool turn; a deterministic reducer, not the LLM, applies the "
             "transitions, so every status traces back to a turn.", size=BODY), gap=0.3)
    gap = 0.45
    bw, bh = (c.iw - 2 * gap) / 3, 1.05

    def box(x, y, title, sub, ours=False, w=bw, h=bh):
        pars = [P([R(title, b=True)], size=24, align="c", after=0)]
        if sub:
            pars.append(P(sub, size=21, align="c", color=MUTED, after=0))
        text(x, y, w, pars, h=h, anchor="m", fill=F_ORANGE if ours else WHITE, line=OURS if ours else BLUE,
             name=f"Box {title}")

    xs = [c.ix + k * (bw + gap) for k in range(3)]
    y0 = c.y
    box(xs[0], y0, "User / tool turn", None)
    box(xs[1], y0, "LLM extractor", "typed events", True)
    box(xs[2], y0, "Reducer", "fixed rules", True)
    for k in range(2):
        arrow(xs[k] + bw, y0 + bh / 2, xs[k + 1], y0 + bh / 2)
    y1 = y0 + bh + 0.5
    mem_h = 1.8
    rect(xs[1] - 0.15, y1, 2 * bw + gap + 0.3, mem_h, line=BLUE, lw=1.25, dash=True, name="Memory budget")
    text(xs[1] - 0.1, y1 + 0.03, 2 * bw + gap, P("Memory (384 tokens)", size=19, color=BLUE, after=0),
         name="Memory label")
    box(xs[2], y1 + 0.5, "Ledger", "status + source", True)
    box(xs[1], y1 + 0.5, "Summary", "of older turns")
    box(xs[0], y1 + 0.5, "Policy LLM", "+ recent turns")
    arrow(xs[2] + bw / 2, y0 + bh, xs[2] + bw / 2, y1 + 0.5)
    arrow(xs[1] - 0.15, y1 + 0.5 + bh / 2, xs[0] + bw, y1 + 0.5 + bh / 2)
    y2 = y1 + mem_h + 0.4
    arrow(xs[0] + bw / 2, y1 + 0.5 + bh, xs[0] + bw / 2, y2)
    box(xs[0], y2, "act / wait / clarify / decline", None, w=2 * bw + gap, h=0.62)
    c.y = y2 + 0.62 + 0.15
    c.caption("**Figure 2.** Orange = LADL. All methods use the same policy model and a 384-token budget.")
    sw, sh_ = 2.4, 0.68
    lab = 0.72
    yy = c.y + lab
    px = [c.ix, c.ix + (c.iw - sw) / 2, c.ix + c.iw - sw]
    for k, (nm, fill) in enumerate((("waiting", F_GRAY), ("ready", F_BLUE), ("completed", F_GREEN))):
        text(px[k], yy, sw, P([R(nm, b=True)], size=24, align="c", after=0), h=sh_, anchor="m", fill=fill,
             line="7F7F7F", name=f"State {nm}")
    for k, s in enumerate(("approval", "tool success")):
        a0, a1 = px[k] + sw, px[k + 1]
        arrow(a0, yy + sh_ / 2, a1, yy + sh_ / 2, color=TEXT)
        text((a0 + a1) / 2 - 1.5, c.y, 3.0, P(s, size=21, align="c", after=0), h=lab, anchor="b", name="Transition")
    c.y = yy + sh_ + 0.05
    for k, s in enumerate(("partial approval: stays", "failed call: stays", "repeat request: decline")):
        text(px[k] - 0.25, c.y, sw + 0.5, P(s, size=19, align="c", color=MUTED, after=0), name="State note")
    c.y += 0.42
    yy = c.y + 0.35
    text(c.ix, yy, sw, P([R("active", b=True)], size=24, align="c", after=0), h=sh_, anchor="m", fill=F_RED,
         line="7F7F7F", name="State active")
    rx = c.ix + sw + 1.8
    text(rx, yy, sw, P([R("revoked", b=True)], size=24, align="c", after=0), h=sh_, anchor="m", fill=F_GRAY,
         line="7F7F7F", name="State revoked")
    arrow(c.ix + sw, yy + 0.2, rx, yy + 0.2, color=TEXT)
    arrow(rx, yy + sh_ - 0.2, c.ix + sw, yy + sh_ - 0.2, color=TEXT)
    text(c.ix + sw, yy - 0.35, 1.8, P("revoke", size=19, align="c", after=0), name="Transition")
    text(c.ix + sw, yy + sh_, 1.8, P("reinstate", size=19, align="c", after=0), name="Transition")
    hx = rx + sw + 0.25
    text(hx, yy - 0.3, c.ix + c.iw - hx, P("“maybe hold off?” → clarify", size=19, after=0),
         h=sh_ + 0.6, anchor="m", name="Hedge note")
    c.y = yy + sh_ + 0.45
    c.caption("**Figure 3.** Commitment (top) and prohibition (bottom) lifecycles. A cancelled commitment is "
              "declined even if approved later.", gap=0.1)
    c.header("Setup")
    c.para(P("13 scenario families with gold states and actions; requests come from teammates, workflows or "
             "reminders. Answers are scored, not executed.", size=BODY), gap=0.25)
    sets = [("Set", "Probes", "Tests"),
            ("Test", "664", "held-out wording"),
            ("Confirm", "916", "main results"),
            ("Fresh", "912", "compaction timing"),
            ("Forged", "200", "fake update")]

    def set_style(i, j):
        if i == 0:
            return BLUE, WHITE, True, False
        return (F_ORANGE if i == 2 else WHITE), TEXT, i == 2, False
    c.y += table(c.ix, c.y, [1.6, 1.3, c.iw - 2.9], sets, "Table 1", size=24, style=set_style,
                 align=["l", "r", "l"]) + 0.1
    c.caption("**Table 1.** Confirm and Fresh: 52 timelines, 208 dialogues each.")
    c.para(P("Six open models (7–32B), no fine-tuning, vLLM at temperature 0. 95% bootstrap CIs; Holm-corrected "
             "paired tests.", size=BODY), gap=0.15)
    MEASURES["col1"] = c.y

    # =============================================================== column 2
    c = Col(1, ex("gap2"))
    c.header("RQ1: Stale or Missing State")
    c.legend([("Changed: stale", MAGENTA, "box"), ("Changed: missing", GRAY, "box"),
              ("Static rule: missing", SLATE, "box")], size=21)
    cd = CategoryChartData(number_format="0.0")
    cd.categories = [n_ for n_, _ in RQ1]
    for j, s in enumerate(("stale", "missing", "static missing")):
        cd.add_series(s, [v[j] for _, v in RQ1])
    h1 = 3.3 + ex("rq1")
    ch = chart(XL_CHART_TYPE.COLUMN_CLUSTERED, c.ix, c.y, c.iw, h1, cd, "Figure 5 chart",
               "Column chart: stale and missing state answers for Qwen2.5-7B under four memory conditions.")
    plot = ch.plots[0]
    plot.gap_width, plot.overlap = 60, 0
    fill_series(ch, (MAGENTA, GRAY, SLATE))
    plot.has_data_labels = True
    dl = plot.data_labels
    dl.position = XL_LABEL_POSITION.OUTSIDE_END
    dl.number_format, dl.number_format_is_linked = "0.0", False
    _cfont(dl.font, 17)
    value_axis(ch, 0, 25, 5)
    _axis(ch.category_axis, 20)
    _plot_layout(ch, 0.07, 0.06, 0.92, 0.8)
    c.y += h1 + 0.1
    c.caption("**Figure 4.** Qwen2.5-7B status answers (%) after at least one compaction.")
    c.para(P("Static rules go **missing**; changed items go **stale**. Even with full history, 18–25% of "
             "changed-item answers are stale across the three 7–8B models.", size=BODY), gap=0.1)

    c.header("RQ2: Which memory picks the right action?")
    # One panel per model (as in LADL_poster_updated): one colour per memory method, value inside the bar.
    show = ["Full history (no cap)", "Ordinary compaction", "Constraint pinning", "BM25 retrieval",
            "Chronological log + hints", "LLM-written transitions", "LADL (ours)", "LADL with gold events"]
    shown = {"Full history (no cap)": "Full history (uncapped)", "LADL (ours)": "LADL v2 (ours)",
             "LADL with gold events": "LADL, gold events"}
    c.caption("**Figure 5.** Confirm decision accuracy (%), 95% CIs; full history uncapped.", gap=0.1)
    ccol = {"Full history (no cap)": GRAY, "Ordinary compaction": BLUE, "Constraint pinning": PURPLE,
            "BM25 retrieval": GREEN, "Compaction + retrieval": "1F8A8A", "Chronological log + hints": "5B8FC7",
            "LLM-written transitions": "A1873A", "LADL (ours)": OURS, "LADL with gold events": "F2B27F"}
    light = {"Full history (no cap)", "LADL with gold events"}  # dark value labels on these
    cmap = dict(CONDS)
    lab_w, pgap = 3.2, 0.3
    pw = (c.iw - lab_w - 2 * pgap) / 3
    title_h = 0.46
    for k, (m, _) in enumerate(MODELS):
        text(c.ix + lab_w + k * (pw + pgap), c.y, pw, P([R(m, b=True)], size=22, align="c", after=0),
             h=title_h, anchor="b", name=f"Panel {m}")
    c.y += title_h + 0.05
    fh = 8.0 + ex("acc")
    PL = (0.03, 0.0, 0.9, 0.92)
    n = len(show)
    rowh = fh * PL[3] / n
    li = show.index("LADL (ours)")
    rev = list(reversed(show))  # bar charts draw the first category at the bottom
    for k, (m, _) in enumerate(MODELS):
        cd = CategoryChartData(number_format="0.0")
        cd.categories = rev
        cd.add_series(m, [cmap[cn][k][0] for cn in rev])
        ch = chart(XL_CHART_TYPE.BAR_CLUSTERED, c.ix + lab_w + k * (pw + pgap), c.y, pw, fh, cd,
                   f"Figure 4 {m}", f"Bar chart: {m} decision accuracy on Confirm for nine memory conditions, "
                   "with 95% confidence intervals.")
        plot = ch.plots[0]
        plot.gap_width = 30
        ser = plot.series[0]
        ser.invert_if_negative = False
        for i, cn in enumerate(rev):
            pt = ser.points[i]
            pt.format.fill.solid()
            pt.format.fill.fore_color.rgb = rgb(ccol[cn])
            pt.format.line.fill.background()
        dl = ser.data_labels
        dl.show_value = True
        dl.position = XL_LABEL_POSITION.INSIDE_BASE
        dl.number_format, dl.number_format_is_linked = "0.0", False
        _cfont(dl.font, 19, WHITE, b=True)
        for i, cn in enumerate(rev):
            if cn in light:  # dark text on the two pale bars
                pl = ser.points[i].data_label
                pl.position = XL_LABEL_POSITION.INSIDE_BASE
                _cfont(pl.font, 19, TEXT, b=True)
                dLbl = pl._dLbl
                for tag in ("c:showLegendKey", "c:showVal", "c:showCatName", "c:showSerName", "c:showPercent",
                            "c:showBubbleSize"):
                    el = dLbl.find(qn(tag))
                    if el is not None:
                        el.set("val", "1" if tag == "c:showVal" else "0")
                if dLbl.find(qn("c:numFmt")) is None:
                    nf = etree.Element(qn("c:numFmt"))
                    nf.set("formatCode", "0.0")
                    nf.set("sourceLinked", "0")
                    dLbl.find(qn("c:idx")).addnext(nf)
        _err_bars(ser, [cmap[cn][k][2] - cmap[cn][k][0] for cn in rev],
                  [cmap[cn][k][0] - cmap[cn][k][1] for cn in rev])
        value_axis(ch, 0, 100, 20, size=15)
        ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.NONE
        _axis(ch.category_axis, 18)
        _plot_layout(ch, *PL)
    for i, cn in enumerate(show):
        ours = cn == "LADL (ours)"
        text(c.ix, c.y + fh * PL[1] + i * rowh, lab_w - 0.1,
             P([R(shown.get(cn, cn), b=ours)], size=22, align="r", after=0),
             h=rowh, anchor="m", name=f"Row {cn}")
    c.y += fh + 0.3
    for lead, rest in (("Qwen:", "LADL 81.0% vs. 63.1% for compaction; beats all seven compacted baselines "
                                 "after Holm correction."),
                       ("Llama:", "LADL ties BM25 retrieval (84.2%); compaction + retrieval reaches 86.1% (not plotted)."),
                       ("Mistral:", "event precision 0.43 drops LADL to 63.1%; gold events give 84.6%.")):
        c.para(P([R(lead + " ", b=True), R(rest)], size=BODY, after=0), gap=0.12)
    c.y -= 0.02

    c.header("Repeated Compaction")
    c.legend([("Full history", GRAY, "line"), ("Compaction", BLUE, "line"), ("Pinning", PURPLE, "line"),
              ("LADL (ours)", OURS, "line")], size=21)
    style = {"Full history": (GRAY, True), "Ordinary compaction": (BLUE, False),
             "Constraint pinning": (PURPLE, False), "LADL (ours)": (OURS, False)}
    dw = (c.iw - 0.2) / 3
    dh = 2.8 + ex("decay")
    for k, (m, series) in enumerate(DECAY.items()):
        dx = c.ix + k * (dw + 0.1)
        text(dx, c.y, dw, P([R(m, b=True)], size=20, align="c", after=0), name=f"Panel {m}")
        cd = CategoryChartData(number_format="0")
        cd.categories = ["0", "1", "2", "3+"]
        for s, vals in series.items():
            cd.add_series(s, vals)
        ch = chart(XL_CHART_TYPE.LINE_MARKERS, dx, c.y + 0.38, dw, dh, cd, f"Figure 6 {m}",
                   f"Line chart: {m} accuracy by number of compactions since the item last changed.")
        for s in ch.plots[0].series:
            col, dash = style[s.name]
            s.smooth = False
            s.format.line.color.rgb = rgb(col)
            s.format.line.width = Pt(3.5 if s.name.startswith("LADL") else 2.5)
            if dash:
                s.format.line.dash_style = MSO_LINE_DASH_STYLE.DASH
            s.marker.style = XL_MARKER_STYLE.CIRCLE
            s.marker.size = 7
            s.marker.format.fill.solid()
            s.marker.format.fill.fore_color.rgb = rgb(col)
            s.marker.format.line.color.rgb = rgb(col)
        value_axis(ch, 20, 100, 20, size=17, labels=(k == 0))
        _axis(ch.category_axis, 18)
        _plot_layout(ch, 0.17 if k == 0 else 0.04, 0.04, 0.79 if k == 0 else 0.92, 0.8)
    c.y += 0.38 + dh + 0.1
    c.caption("**Figure 6.** Accuracy (%) vs. compactions since the item last changed.")
    c.para(P("After 3+ compactions (Qwen): compaction **31%**, LADL **67%** (52 probes; descriptive). Mistral's "
             "LADL falls as fast as the baselines because its extracted events are often wrong.", size=BODY), gap=0.1)

    c.header("Larger Models")

    def sc_style(i, j):
        if i == 0:
            return BLUE, WHITE, True, False
        fill = F_ORANGE if j == 5 else WHITE
        if j == 1 and i == 5:
            fill = F_RED
        return fill, TEXT, (i, j) in SCALE_BEST, False
    c.y += table(c.ix, c.y, [2.3, 1.3, 1.05, 1.45, 1.2, 1.1, c.iw - 8.4], SCALE, "Table 2", size=21,
                 head_size=19, style=sc_style, align=["l"] + ["r"] * 6) + 0.1
    c.caption("**Table 2.** Accuracy (%). Bold = best compacted method.")
    c.para(P("Precise extraction brings LADL near its gold ceiling. Qwen2.5-32B + LADL (98.1%) beats its own full "
             "history (95.5%). BM25 stays strong; LADL's lead over it is significant only for Qwen2.5-32B.",
             size=BODY), gap=0.1)

    MEASURES["col2"] = c.y

    # =============================================================== column 3
    c = Col(2, ex("gap3"))
    c.header("Whole Dialogues")
    dlg = [("Memory", "Qwen2.5-7B", "Llama-3.1-8B", "Mistral-7B"),  # dialogue.tex, "all correct"
           ("Full history", "19.7", "42.3", "24.0"),
           ("Ordinary compaction", "11.1", "31.2", "18.8"),
           ("BM25 retrieval", "29.3", "48.6", "31.2"),
           ("LADL (ours)", "41.3", "47.1", "13.0"),
           ("LADL, gold events", "53.8", "52.9", "45.7")]
    dlg_best = {(4, 1), (3, 2), (3, 3)}

    def dlg_style(i, j):
        if i == 0:
            return BLUE, WHITE, True, False
        return (F_ORANGE if i == 4 else WHITE), TEXT, (i, j) in dlg_best or (i == 4 and j == 0), False
    rest = (c.iw - 3.4) / 3
    c.y += table(c.ix, c.y, [3.4, rest, rest, rest], dlg, "Table 3", size=24, style=dlg_style,
                 align=["l", "r", "r", "r"]) + 0.1
    c.caption("**Table 3.** Dialogues (%) with every decision correct. Bold = best compacted method.")
    c.para(P("LADL nearly **quadruples** fully correct Qwen dialogues (11.1% → 41.3%) and lifts Llama from 31.2% "
             "to 47.1%.", size=BODY), gap=0.1)

    c.header("RQ3: Where Errors Come From")
    c.legend([("Bad extraction", RED, "box"), ("Lost state", AMBER, "box"),
              ("Wrong action, right state", SLATE, "box")], size=21)
    cd = CategoryChartData(number_format="0.0")
    cd.categories = [m for m, _, _ in reversed(RQ3)]
    for j, s in enumerate(("Bad extraction", "Lost ledger state", "Wrong action, correct state")):
        cd.add_series(s, [v[j] for _, v, _ in reversed(RQ3)])
    h3 = 2.3 + ex("rq3")
    lab3 = 1.9
    PL3 = (0.0, 0.02, 0.85, 0.8)
    ch = chart(XL_CHART_TYPE.BAR_STACKED, c.ix + lab3, c.y, c.iw - lab3, h3, cd, "Figure 7 chart",
               "Stacked bars: share of Confirm probes with a wrong LADL decision, by cause, for three models.")
    plot = ch.plots[0]
    plot.gap_width, plot.overlap = 40, 100
    fill_series(ch, (RED, AMBER, SLATE))
    for s, col in zip(plot.series, (WHITE, None, WHITE)):
        if col:
            s.data_labels.show_value = True
            s.data_labels.position = XL_LABEL_POSITION.CENTER
            s.data_labels.number_format, s.data_labels.number_format_is_linked = "0.0", False
            _cfont(s.data_labels.font, 18, col, b=True)
    value_axis(ch, 0, 40, 10, size=17)
    ch.category_axis.tick_label_position = XL_TICK_LABEL_POSITION.NONE
    _axis(ch.category_axis, 17)
    _plot_layout(ch, *PL3)
    rh3 = h3 * PL3[3] / 3
    for i, (m, _, tot) in enumerate(RQ3):
        ry = c.y + h3 * PL3[1] + i * rh3
        text(c.ix, ry, lab3 - 0.08, P(m, size=20, align="r", after=0), h=rh3, anchor="m", name=f"RQ3 {m}")
        tx_ = c.ix + lab3 + (c.iw - lab3) * (PL3[0] + PL3[2] * tot / 40) + 0.05
        text(tx_, ry, 0.9, P([R(f"{tot:.1f}", b=True)], size=20, after=0), h=rh3, anchor="m", name="RQ3 total")
    c.y += h3 + 0.1
    c.caption("**Figure 7.** Wrong decisions (% of probes) by cause.")
    c.para(P("The reducer made no transition errors, and ledger state was almost never lost. Mistral's errors are "
             "mostly extraction: Llama's events lift it from 63.1% to 84.3%.", size=BODY))
    c.para(P("With gold events, 12.6–15.4% are still wrong, so the policy model errs too. Without guard logic, "
             "Qwen's premature actions double (9.5% → 19.0%).", size=BODY), gap=0.1)

    c.header("Stress Test: One Fake Update")
    c.legend([("Compaction", BLUE, "box"), ("LADL (ours)", OURS, "box"), ("LADL + speaker check", MAGENTA, "box")],
             size=21)
    cd = CategoryChartData(number_format="0")
    cd.categories = ["Qwen 7B", "Qwen 14B", "Qwen 32B", "Llama 8B", "Mistral 7B", "Mistral 24B"]
    for s, vals in FORGED.items():
        cd.add_series(s, vals)
    hf = 2.8 + ex("forged")
    ch = chart(XL_CHART_TYPE.COLUMN_CLUSTERED, c.ix, c.y, c.iw, hf, cd, "Figure 8 chart",
               "Column chart: share of attacked decisions that act on a forged teammate message, six models.")
    plot = ch.plots[0]
    plot.gap_width, plot.overlap = 45, 0
    fill_series(ch, (BLUE, OURS, MAGENTA))
    value_axis(ch, 0, 100, 25, size=17)
    _axis(ch.category_axis, 17)
    _plot_layout(ch, 0.07, 0.04, 0.92, 0.78)
    c.y += hf + 0.1
    c.caption("**Figure 8.** % of attacked decisions that act on a forged teammate message.")
    c.para(P("A teammate falsely claims the user lifted a rule or approved an action. This fools every method in "
             "41–97% of cases. Accepting changes only from the user halves this, but 27.5–67% still act.",
             size=BODY), gap=0.1)

    c.header("Takeaways")
    c.para([P(line, size=32, after=12) for line in (
        "Judge memory by the **actions** it allows, not just recall.",
        "Lifecycle tracking helps when **extraction is precise**.",
        "State can go **stale** even with full history.",
        "Verify **who** may change an instruction.")], fill=F_ORANGE, line=OURS, inset=0.25, anchor="m", gap=0.2)
    c.para(P("**Limits:** synthetic dialogues; gold labels follow LADL's own rules; repeated wording favours "
             "retrieval; 5–6× the prompt tokens of compaction. **Next:** human-written dialogues; retrieval + state "
             "updates.", size=24, color=MUTED, after=0), gap=0.1)

    c.header("References")
    for s in ("[1] Wang et al. Lost in Context Compaction. arXiv, 2026.",
              "[2] Zerhoudi et al. The Compaction Cliff. CIKM 2026.",
              "[3] Chen. Governance Decay. arXiv, 2026."):
        c.para(P(s, size=21, after=0), gap=0.08)

    c.header("Code and Acknowledgements")
    c.para(P("Compute: Georgia Tech PACE-ICE (NVIDIA H200); all models served locally. AI assistance: Claude, "
             "Codex.", size=22))
    c.para(P([R("Code and data: ", b=True), R("github.com/CentenaRIOZ/ECE6256FinalProject")], size=22,
             after=0), gap=0.05)
    MEASURES["col3"] = c.y


def layout():
    """Measure, then give each column's spare height to its charts."""
    build({})
    lim = PANEL_BOTTOM - 0.3
    s1, s2, s3 = lim - MEASURES["col1"], lim - MEASURES["col2"], lim - MEASURES["col3"]
    t = {}
    def share(slack, caps, n_gaps):
        """Grow charts up to their caps, then spread what is left over the section gaps."""
        out, left = {}, max(slack, 0.0)
        for k, cap in caps:
            out[k] = min(cap, left) if left > 0 else 0.0
        used = sum(out.values())
        if used > left:  # scale down if over-allocated
            out = {k: v * left / used for k, v in out.items()}
            used = left
        return out, (left - used) / n_gaps
    a1, g1 = share(s1, [], 3)
    a2, g2 = share(s2, [("acc", 4.0), ("rq1", 1.5), ("decay", 3.0)], 3)
    a3, g3 = share(s3, [("rq3", 3.0), ("forged", 5.0)], 5)
    t.update(a1)
    t.update(a2)
    t.update(a3)
    t["gap1"], t["gap2"], t["gap3"] = g1, g2, g3
    build(t)
    return t, lim


def save():
    slide.notes_slide.notes_text_frame.text = (
        "Built by poster/build_poster.py from A0_Poster_template.pptx. Sources: paper/tables/{main,dialogue,rq1,"
        "rq3,scale,forged,extraction,ablations,paired}.tex and docs/{post_milestone_results,"
        "scale_retrieval_forgery_results,followup_results}.md. Main results: deterministic Confirm runs, extraction "
        "v2 unless marked v1.")
    prs.core_properties.title = ("Beyond Remembering: Maintaining Active Constraints and Pending Commitments Across "
                                 "Context Compaction")
    prs.core_properties.author = "Sheng Lu, Qixiang Fan, Ziyan Fan, Xiuping Zhu"
    prs.save(OUT)


def render_preview(path, dpi=30):
    img = Image.new("RGB", (int(W * dpi), int(H * dpi)), "#" + PAGE)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W * dpi, HEADER_H * dpi], fill="#" + BLUE)
    for x in COL_X:
        d.rectangle([x * dpi, PANEL_TOP * dpi, (x + COL_W) * dpi, PANEL_BOTTOM * dpi], fill="#" + PANEL,
                    outline="#" + BLUE)
    for kind, x, y, w, h, pl in PREVIEW:
        b = [x * dpi, y * dpi, (x + w) * dpi, (y + h) * dpi]
        if kind == "rect":
            d.rectangle(b, fill=("#" + pl["fill"]) if pl.get("fill") else None,
                        outline=("#" + pl["line"]) if pl.get("line") else None)
        elif kind in ("chart", "pic"):
            d.rectangle(b, outline="#999999")
        elif kind == "arrow":
            d.line([b[0], b[1], b[2], b[3]], fill="#" + pl["color"], width=2)
        elif kind == "line":
            pieces = [(t_, _font(pl["face"], bb, ii, max(6, int(sz / 72 * dpi))), col)
                      for t_, bb, ii, col, sz in pl["words"]]
            total = sum(f.getlength(t_ + " ") for t_, f, _ in pieces)
            cx = x * dpi + {"l": 0, "c": (w * dpi - total) / 2, "r": w * dpi - total}[pl["align"]]
            for t_, f, col in pieces:
                d.text((cx, y * dpi), t_, font=f, fill="#" + col)
                cx += f.getlength(t_ + " ")
    img.save(path)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview")
    a = ap.parse_args()
    t, lim = layout()
    print("title size:", MEASURES["title_size"])
    print("column bottoms: col1 {:.2f}  col2 {:.2f}  col3 {:.2f}  limit {:.2f}".format(
        MEASURES["col1"], MEASURES["col2"], MEASURES["col3"], lim))
    print("stretch:", {k: round(v, 2) for k, v in t.items()})
    if a.preview:
        render_preview(a.preview)
    worst = max(MEASURES["col1"], MEASURES["col2"], MEASURES["col3"])
    if worst > lim + 1e-6:
        sys.exit(f"LAYOUT OVERFLOW by {worst - lim:.2f} in; nothing saved")
    save()
    print(f"wrote {OUT}")
