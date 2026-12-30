"""Import a whole Word (.docx) manuscript and turn it into typeset chapter HTML.

The text-box path sends each chapter to the AI model, which writes the HTML.
That works for a chapter at a time but cannot take a whole book, and the model
decides for itself which words to put in italics. This module reads the .docx
directly instead:

* it splits the book into chapters at its chapter headings,
* it keeps the manuscript's own italics, bold, underline, small caps and
  superscripts exactly as the author set them,
* it writes each chapter's HTML itself, so nothing is left out and no model
  call is needed.

The HTML uses the same layout as the AI path (chapter heading a quarter of
the way down a new page, justified text, the chosen font, size and line
spacing), so the rest of the pipeline (custom elements, layout options, PDF,
headers and page numbers) works on it unchanged.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from typing import List, Optional

from docx import Document
from docx.oxml.ns import qn

# How chapters can be found. "auto" tries Word heading styles first, then
# lines that look like chapter titles, then treats the book as one chapter.
SPLIT_AUTO = "auto"
SPLIT_PATTERN = "pattern"
SPLIT_NONE = "none"
SPLIT_LEVELS = {"heading1": 0, "heading2": 1, "heading3": 2}

SPLIT_CHOICES = {
    "Automatic": SPLIT_AUTO,
    "Word 'Heading 1' style": "heading1",
    "Word 'Heading 2' style": "heading2",
    "Word 'Heading 3' style": "heading3",
    "Lines like 'Chapter 1', 'Prologue', 'IV'": SPLIT_PATTERN,
    "Don't split (one chapter)": SPLIT_NONE,
}

# A short line on its own that reads like a chapter title: "Chapter 4",
# "CHAPTER FOUR: The Rains", "Part Two", "Prologue", "XIV" or "12".
_NUMBER = (
    r"(?:\d{1,3}|[ivxlcdm]+|one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|"
    r"nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[\s-](?:one|two|three|four|five|six|seven|eight|nine))?"
)
_TITLE_TAIL = r"(?:\s*[:.\-–—|]\s*.+)?"
_CHAPTER_LINE = re.compile(
    rf"^\s*(?:(?:chapter|ch\.|part|book|अध्याय|भाग)\s*{_NUMBER}\.?{_TITLE_TAIL}"
    rf"|(?:prologue|epilogue|introduction|preface|foreword|afterword|interlude|"
    rf"acknowledge?ments?|dedication|appendix|प्रस्तावना|उपसंहार|भूमिका){_TITLE_TAIL})\s*$",
    re.IGNORECASE,
)
# A number on its own, in Roman (upper case only) or Arabic numerals.
_NUMBER_LINE = re.compile(r"^\s*(?:[IVXLCDM]+|\d{1,3})\.?\s*$")
_PATTERN_MAX_CHARS = 80

# A line made only of these characters is a scene break (*** or # or ~~~).
_SCENE_BREAK = re.compile(r"^[\s*#~•·◆◇❖✦\-–—_=]+$")

_QUOTE_STYLES = ("quote", "block text", "intense quote", "blockquote")
# Left indent (in EMU) from which a paragraph is treated as a block quote.
_BLOCK_INDENT_EMU = int(0.4 * 914400)


# ---------------------------------------------------------------------------
# Reading the document
# ---------------------------------------------------------------------------

@dataclass
class Block:
    """One paragraph or table of the manuscript, already converted to HTML."""
    kind: str                      # "para", "heading", "table", "page-break"
    html: str = ""                 # inner HTML (for paragraphs and headings)
    text: str = ""                 # plain text
    level: Optional[int] = None    # outline level 0..8 for headings
    classes: List[str] = field(default_factory=list)
    page_break_before: bool = False


@dataclass
class Chapter:
    title: str                     # plain text of the chapter heading ("" if none)
    title_html: str
    blocks: List[Block]

    @property
    def word_count(self) -> int:
        words = len(re.findall(r"\w+", self.title))
        for block in self.blocks:
            words += len(re.findall(r"\w+", block.text))
        return words


@dataclass
class ImportedBook:
    front_matter: List[Block]      # text before the first chapter heading
    chapters: List[Chapter]
    split_used: str                # how the chapters were found, in words
    chapter_level: Optional[int] = None  # outline level of chapter headings
    skipped_images: int = 0
    skipped_footnotes: int = 0

    @property
    def front_matter_words(self) -> int:
        return sum(len(re.findall(r"\w+", b.text)) for b in self.front_matter)


def _style_chain(style):
    while style is not None:
        yield style
        style = style.base_style


def _style_flag(style, attr):
    """Return a font flag (italic, bold, ...) set on a style or its bases."""
    for s in _style_chain(style):
        value = getattr(s.font, attr, None)
        if value is not None:
            return value
    return None


def _style_outline_level(style):
    for s in _style_chain(style):
        name = (s.name or "").lower()
        m = re.match(r"heading (\d)$", name)
        if m:
            return int(m.group(1)) - 1
        ppr = s.element.find(qn("w:pPr"))
        if ppr is not None:
            lvl = ppr.find(qn("w:outlineLvl"))
            if lvl is not None:
                value = int(lvl.get(qn("w:val")))
                if value < 9:
                    return value
    return None


class _Styles:
    """Style lookups for one document, cached.

    python-docx resolves a style by searching the whole styles part on every
    access, which takes minutes on a full-length book, so each style is
    looked up once here.
    """

    def __init__(self, document):
        self._styles = document.styles
        self._by_id = {}
        self._flags = {}
        self._outline = {}
        self._align = {}
        self._default_para = None
        try:
            from docx.enum.style import WD_STYLE_TYPE
            self._default_para = self._styles.default(WD_STYLE_TYPE.PARAGRAPH)
        except Exception:
            self._default_para = None

    def _get(self, style_id):
        if style_id not in self._by_id:
            style = None
            for s in self._styles:
                if s.style_id == style_id:
                    style = s
                    break
            self._by_id[style_id] = style
        return self._by_id[style_id]

    def paragraph_style(self, p_element):
        ppr = p_element.pPr
        style_id = None
        if ppr is not None and ppr.pStyle is not None:
            style_id = ppr.pStyle.val
        style = self._get(style_id) if style_id else None
        return style if style is not None else self._default_para

    def run_style(self, r_element):
        rpr = r_element.rPr
        if rpr is not None and rpr.rStyle is not None:
            return self._get(rpr.rStyle.val)
        return None

    def flag(self, style, attr):
        if style is None:
            return None
        key = (style.style_id, attr)
        if key not in self._flags:
            try:
                self._flags[key] = _style_flag(style, attr)
            except (KeyError, AttributeError):
                self._flags[key] = None
        return self._flags[key]

    def outline_level(self, style):
        if style is None:
            return None
        if style.style_id not in self._outline:
            try:
                self._outline[style.style_id] = _style_outline_level(style)
            except (KeyError, AttributeError):
                self._outline[style.style_id] = None
        return self._outline[style.style_id]

    def alignment(self, style):
        if style is None:
            return None
        if style.style_id not in self._align:
            value = None
            try:
                for st in _style_chain(style):
                    if st.paragraph_format.alignment is not None:
                        value = st.paragraph_format.alignment
                        break
            except (KeyError, AttributeError):
                value = None
            self._align[style.style_id] = value
        return self._align[style.style_id]


def _para_outline_level(paragraph, styles):
    ppr = paragraph._p.pPr
    if ppr is not None:
        lvl = ppr.find(qn("w:outlineLvl"))
        if lvl is not None:
            value = int(lvl.get(qn("w:val")))
            return value if value < 9 else None
    return styles.outline_level(styles.paragraph_style(paragraph._p))


def _run_props(run, para_style, styles):
    """Effective formatting of a run: direct format, then run style, then paragraph style."""
    run_style = styles.run_style(run._r)

    def flag(attr):
        value = getattr(run.font, attr, None)
        if value is None:
            value = styles.flag(run_style, attr)
        if value is None:
            value = styles.flag(para_style, attr)
        return bool(value)

    vert = None
    rpr = run._r.rPr
    if rpr is not None:
        va = rpr.find(qn("w:vertAlign"))
        if va is not None:
            vert = va.get(qn("w:val"))
    return (
        flag("italic"),
        flag("bold"),
        bool(run.font.underline) if run.font.underline is not None else False,
        flag("small_caps"),
        flag("strike"),
        vert if vert in ("superscript", "subscript") else None,
    )


def _run_pieces(r_element):
    """Yield the text of a run with line breaks as '\n' and page breaks as '\f'."""
    for child in r_element:
        tag = child.tag
        if tag == qn("w:t"):
            yield child.text or ""
        elif tag == qn("w:tab"):
            yield "\t"
        elif tag in (qn("w:br"), qn("w:cr")):
            yield "\f" if child.get(qn("w:type")) == "page" else "\n"
        elif tag == qn("w:noBreakHyphen"):
            yield "\u2011"
        elif tag == qn("w:softHyphen"):
            yield "\u00ad"
        elif tag == qn("w:sym"):
            char = child.get(qn("w:char"))
            if char:
                try:
                    code = int(char, 16)
                    # Symbol fonts map their glyphs into the F000 private area.
                    yield chr(code - 0xF000 if code >= 0xF000 else code)
                except ValueError:
                    pass


def _iter_runs(paragraph):
    """Runs of a paragraph in reading order, including those inside links and fields."""
    from docx.text.run import Run
    p_element = paragraph._p
    for child in p_element.iter():
        if child.tag == qn("w:r"):
            # Skip deleted text from tracked changes, and text in text boxes,
            # which belongs to a shape rather than to this paragraph.
            parent = child.getparent()
            skip = False
            while parent is not None and parent is not p_element:
                if parent.tag in (qn("w:del"), qn("w:txbxContent"), qn("mc:Fallback")):
                    skip = True
                    break
                parent = parent.getparent()
            rpr = child.rPr
            if rpr is not None and rpr.find(qn("w:vanish")) is not None \
                    and rpr.find(qn("w:vanish")).get(qn("w:val"), "true") not in ("0", "false"):
                skip = True  # hidden text
            if not skip:
                yield Run(child, paragraph)


def _format_inline(text, props):
    italic, bold, underline, small_caps, strike, vert = props
    out = html.escape(text, quote=False).replace("\t", "&emsp;").replace("\n", "<br>")
    if small_caps:
        out = f'<span class="small-caps">{out}</span>'
    if strike:
        out = f"<s>{out}</s>"
    if underline:
        out = f"<u>{out}</u>"
    if vert == "superscript":
        out = f"<sup>{out}</sup>"
    elif vert == "subscript":
        out = f"<sub>{out}</sub>"
    if bold:
        out = f"<strong>{out}</strong>"
    if italic:
        out = f"<em>{out}</em>"
    return out


def _paragraph_html(paragraph, styles, use_paragraph_style=True):
    """Return (inner_html, plain_text, page_break_inside) for a paragraph.

    Consecutive runs with the same formatting are joined first, so a word
    that Word split into several runs still gets one <em> around it.
    """
    para_style = None
    if use_paragraph_style:
        # Headings skip this: their look comes from the book's own styles,
        # not from Word's (often bold, coloured) heading style.
        para_style = styles.paragraph_style(paragraph._p)

    segments = []  # [props, text]
    page_break = False
    for run in _iter_runs(paragraph):
        text = "".join(_run_pieces(run._r))
        if "\f" in text:
            page_break = True
            text = text.replace("\f", "")
        if not text:
            continue
        props = _run_props(run, para_style, styles)
        if segments and segments[-1][0] == props:
            segments[-1][1] += text
        else:
            segments.append([props, text])

    # Tabs or spaces typed at the start or end of a paragraph (a hand-made
    # first-line indent) are dropped; the book's own indent is used instead.
    if segments:
        segments[0][1] = segments[0][1].lstrip(" \t")
        segments[-1][1] = segments[-1][1].rstrip(" \t")
        segments = [seg for seg in segments if seg[1]]
    plain = "".join(t for _, t in segments)
    # Keep leading/trailing spaces out of the formatting tags, so that
    # "<em>word </em>next" does not underline or slant the space.
    parts = []
    for props, text in segments:
        stripped = text.strip(" ")
        lead = text[: len(text) - len(text.lstrip(" "))]
        trail = text[len(text.rstrip(" ")):] if stripped else ""
        if not stripped:
            parts.append(html.escape(text))
            continue
        parts.append(html.escape(lead) + _format_inline(stripped, props) + html.escape(trail))
    inner = "".join(parts).strip()
    # Leading/trailing <br> from stray soft returns add blank lines.
    inner = re.sub(r"^(?:<br>\s*)+|(?:\s*<br>)+$", "", inner)
    return inner, plain.strip(), page_break


def _paragraph_classes(paragraph, plain_text, styles):
    classes = []
    para_style = styles.paragraph_style(paragraph._p)
    style_name = (para_style.name or "").lower() if para_style is not None else ""

    if plain_text and _SCENE_BREAK.match(plain_text):
        return ["scene-break"]

    alignment = paragraph.alignment
    if alignment is None:
        alignment = styles.alignment(para_style)
    align_name = str(alignment).lower() if alignment is not None else ""
    if "center" in align_name:
        classes.append("center")
    elif "right" in align_name:
        classes.append("right")

    left_indent = paragraph.paragraph_format.left_indent
    if any(q in style_name for q in _QUOTE_STYLES) or (
        left_indent is not None and left_indent >= _BLOCK_INDENT_EMU
    ):
        classes.append("block-quote")
    return classes


def _table_html(table, styles):
    rows = []
    for row in table.rows:
        cells = []
        for cell in row.cells:
            cell_parts = [_paragraph_html(p, styles)[0] for p in cell.paragraphs]
            cells.append("<td>" + "<br>".join(c for c in cell_parts if c) + "</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return '<table class="book-table">' + "".join(rows) + "</table>"


def read_blocks(source):
    """Read a .docx (path or file-like object) into a flat list of Blocks."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = Document(source)
    styles = _Styles(document)
    body = document.element.body
    blocks: List[Block] = []
    images = 0
    break_pending = False

    for child in body.iterchildren():
        if child.tag == qn("w:tbl"):
            table = Table(child, document)
            text = " ".join(cell.text for row in table.rows for cell in row.cells)
            blocks.append(Block(kind="table", html=_table_html(table, styles), text=text,
                                page_break_before=break_pending))
            break_pending = False
            continue
        if child.tag != qn("w:p"):
            continue

        paragraph = Paragraph(child, document)
        images += len(child.findall(".//" + qn("w:drawing"))) + len(child.findall(".//" + qn("w:pict")))
        level = _para_outline_level(paragraph, styles)
        inner, plain, page_break_inside = _paragraph_html(paragraph, styles, use_paragraph_style=level is None)

        ppr = child.pPr
        page_break_before = break_pending or (
            ppr is not None and ppr.find(qn("w:pageBreakBefore")) is not None
            and ppr.find(qn("w:pageBreakBefore")).get(qn("w:val"), "true") not in ("0", "false")
        )
        break_pending = False

        if not plain:
            # An empty paragraph only carries spacing; keep any page break for the next one.
            if page_break_inside or page_break_before:
                break_pending = True
            continue

        if level is not None:
            blocks.append(Block(kind="heading", html=inner, text=plain, level=level,
                                page_break_before=page_break_before))
        else:
            blocks.append(Block(kind="para", html=inner, text=plain,
                                classes=_paragraph_classes(paragraph, plain, styles),
                                page_break_before=page_break_before))
        if page_break_inside:
            break_pending = True

    footnotes = 0
    try:
        from lxml import etree
        for rel in document.part.rels.values():
            if rel.reltype.endswith("/footnotes") or rel.reltype.endswith("/endnotes"):
                root = etree.fromstring(rel.target_part.blob)
                for note in root:
                    # Separator "notes" have a w:type; real notes do not.
                    if note.get(qn("w:type")) is None:
                        footnotes += 1
    except Exception:
        footnotes = 0
    return blocks, images, footnotes


# ---------------------------------------------------------------------------
# Splitting into chapters
# ---------------------------------------------------------------------------

def _looks_like_chapter_title(block):
    return (
        block.kind in ("para", "heading")
        and len(block.text) <= _PATTERN_MAX_CHARS
        and bool(_CHAPTER_LINE.match(block.text) or _NUMBER_LINE.match(block.text))
    )


def _choose_level(blocks):
    """The outline level used for chapters.

    Start from the highest level that occurs at least twice (so a book title
    set in Heading 1 above Heading 2 chapters is not taken for the only
    chapter). If every heading at that level is followed straight away by a
    deeper heading, those are part pages ("Part One" above "Chapter 1"), so
    go one level down.
    """
    counts = {}
    for b in blocks:
        if b.kind == "heading":
            counts[b.level] = counts.get(b.level, 0) + 1
    if not counts:
        return None
    levels = sorted(counts)
    level = next((lv for lv in levels if counts[lv] >= 2), levels[0])
    while True:
        deeper = [lv for lv in levels if lv > level and counts[lv] >= 2]
        if not deeper:
            return level
        at_level = [i for i, b in enumerate(blocks) if b.kind == "heading" and b.level == level]
        all_parts = all(
            i + 1 < len(blocks) and blocks[i + 1].kind == "heading" and blocks[i + 1].level > level
            for i in at_level
        )
        if not all_parts:
            return level
        level = deeper[0]


def split_chapters(blocks, split=SPLIT_AUTO):
    """Split blocks into chapters.

    Returns (front_matter, chapters, description, chapter_level). Headings at
    a higher level than the chapter level (a "Part One" page above the
    chapters) also start a new section, so they get a page of their own.
    """
    level = None
    if split in SPLIT_LEVELS:
        level = SPLIT_LEVELS[split]
        description = f"Word 'Heading {level + 1}' paragraphs"
    elif split == SPLIT_AUTO:
        level = _choose_level(blocks)
        description = (f"Word 'Heading {level + 1}' paragraphs" if level is not None
                       else "lines that look like chapter titles")

    if split == SPLIT_NONE:
        starts = []
        description = "the whole document as one chapter"
    elif level is not None:
        starts = [i for i, b in enumerate(blocks) if b.kind == "heading" and b.level <= level]
    else:
        starts = [i for i, b in enumerate(blocks) if _looks_like_chapter_title(b)]
        description = "lines that look like chapter titles"

    if not starts:
        if split not in (SPLIT_NONE,):
            description += " (none found, so the whole document is one chapter)"
        return [], [Chapter(title="", title_html="", blocks=list(blocks))], description, level

    front = blocks[: starts[0]]
    chapters = []
    bounds = starts + [len(blocks)]
    for start, end in zip(bounds, bounds[1:]):
        head = blocks[start]
        body = list(blocks[start + 1 : end])
        # The page break that starts a chapter is already given by the heading.
        if body:
            body[0].page_break_before = False
        chapters.append(Chapter(title=head.text, title_html=head.html, blocks=body))
    return front, chapters, description, level


def import_docx(source, split=SPLIT_AUTO) -> ImportedBook:
    """Read a .docx and split it into chapters."""
    blocks, images, footnotes = read_blocks(source)
    front, chapters, description, level = split_chapters(blocks, split)
    return ImportedBook(front_matter=front, chapters=chapters, split_used=description,
                        chapter_level=level, skipped_images=images, skipped_footnotes=footnotes)


# ---------------------------------------------------------------------------
# Writing chapter HTML
# ---------------------------------------------------------------------------

def _blocks_html(blocks, chapter_level):
    out = []
    first_after_break = True
    for block in blocks:
        if block.page_break_before:
            out.append('<div class="page-break"></div>')
            first_after_break = True
        if block.kind == "table":
            out.append(block.html)
            first_after_break = True
            continue
        if block.kind == "heading":
            # Headings below the chapter level become section headings.
            depth = 2 if chapter_level is None else min(6, max(2, block.level - chapter_level + 1))
            out.append(f'<h{depth} class="section-heading">{block.html}</h{depth}>')
            first_after_break = True
            continue
        classes = list(block.classes)
        if "scene-break" in classes:
            out.append(f'<p class="scene-break">{block.html}</p>')
            first_after_break = True
            continue
        if first_after_break and "no-indent" not in classes:
            # Book convention: the first paragraph after a heading or a break
            # is not indented.
            classes.append("no-indent")
        first_after_break = False
        class_attr = f' class="{" ".join(classes)}"' if classes else ""
        out.append(f"<p{class_attr}>{block.html}</p>")
    return "\n    ".join(out)


def chapter_html(chapter, font_size, line_height, language, font_style, font_path,
                 chapter_level=None):
    """Full HTML page for one chapter, in the same layout as the AI path."""
    lang = "hi" if language == "Hindi" else "en"
    font_size_px = f"{font_size}px" if str(font_size).strip() else "16px"
    line_height = str(line_height).strip() or "1.5"
    title = html.escape(chapter.title or "Chapter")
    heading = (f'<h1 class="chapter-heading">{chapter.title_html}</h1>'
               if chapter.title else '<div class="chapter-start"></div>')
    body = _blocks_html(chapter.blocks, chapter_level)
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>{title}</title>
    <style>
        @font-face {{
            font-family: "{font_style}";
            src: url("{font_path}");
            font-weight: normal;
            font-style: normal;
        }}

        body {{
            font-family: "{font_style}", serif;
            font-size: {font_size_px};
            line-height: {line_height};
            text-align: justify;
            margin: 2rem 4rem;
            hyphens: auto;
        }}

        h1.chapter-heading {{
            text-align: center;
            margin-top: 20vh; /* a quarter of the way down a new page */
            margin-bottom: 3em;
            page-break-before: always;
            font-weight: normal;
        }}

        .chapter-start {{
            page-break-before: always;
        }}

        h2.section-heading, h3.section-heading, h4.section-heading,
        h5.section-heading, h6.section-heading {{
            text-align: center;
            margin-top: 1.5em;
            margin-bottom: 1em;
            page-break-after: avoid;
        }}

        p {{
            text-indent: 1em;
            margin-top: 0.2em;
            margin-bottom: 0.1em;
        }}

        p.no-indent, p.center, p.right {{
            text-indent: 0;
        }}

        p.center {{ text-align: center; }}
        p.right {{ text-align: right; }}

        p.scene-break {{
            text-align: center;
            text-indent: 0;
            margin: 1em 0;
        }}

        p.block-quote {{
            margin-left: 2em;
            margin-right: 2em;
            text-indent: 0;
        }}

        .small-caps {{ font-variant: small-caps; }}

        .page-break {{ page-break-before: always; }}

        table.book-table {{
            border-collapse: collapse;
            margin: 1em auto;
        }}

        table.book-table td {{
            border: 1px solid #000;
            padding: 0.2em 0.5em;
            text-align: left;
        }}
    </style>
</head>
<body>
    {heading}
    {body}
</body>
</html>
"""


def front_matter_chapter(book: ImportedBook) -> Optional[Chapter]:
    """The text before the first chapter heading as an untitled section, or None."""
    if not book.front_matter:
        return None
    return Chapter(title="", title_html="", blocks=list(book.front_matter))
