"""Tests for the Word import. Run with: python -m pytest tests"""
import os
import sys

import pytest
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import docx_import as di  # noqa: E402
import make_sample_docx  # noqa: E402


@pytest.fixture(scope="module")
def samples(tmp_path_factory):
    out = tmp_path_factory.mktemp("samples")
    make_sample_docx.headed_book(str(out / "headed.docx"))
    make_sample_docx.parts_book(str(out / "parts.docx"))
    make_sample_docx.plain_book(str(out / "plain.docx"))
    return out


def body_of(html):
    return html.split("<body>", 1)[1]


def test_heading_styles_split_chapters(samples):
    book = di.import_docx(str(samples / "headed.docx"))
    assert [c.title for c in book.chapters] == ["Chapter 1 - The Rains", "Chapter 2 - Ink", "Epilogue"]
    assert [b.text for b in book.front_matter] == ["The Long Monsoon", "A novel by Asha Rao"]
    assert book.chapter_level == 0


def test_source_italics_and_bold_are_kept_exactly(samples):
    book = di.import_docx(str(samples / "headed.docx"))
    body = body_of(di.chapter_html(book.chapters[0], 14, 1.5, "English", "Garamond", "fonts/Garamond.ttf", 0))
    assert "<em>barsaat</em>" in body
    assert "<strong>nobody</strong>" in body
    # A word split over two italic runs gets one <em>.
    assert "<em>Come home soon</em>" in body
    assert "<p>Nothing in this sentence should be in italics at all.</p>" in body
    assert "<sub>2</sub>" in body and "<sup>st</sup>" in body
    # Word's bold heading style does not leak into the chapter heading.
    assert '<h1 class="chapter-heading">Chapter 1 - The Rains</h1>' in body


def test_character_style_italics(samples):
    book = di.import_docx(str(samples / "headed.docx"))
    body = body_of(di.chapter_html(book.chapters[2], 14, 1.5, "English", "Garamond", "fonts/Garamond.ttf", 0))
    assert "<em>Emphasis</em>" in body


def test_layout_classes(samples):
    book = di.import_docx(str(samples / "headed.docx"))
    body = body_of(di.chapter_html(book.chapters[0], 14, 1.5, "English", "Garamond", "fonts/Garamond.ttf", 0))
    assert '<p class="scene-break">***</p>' in body
    assert 'class="block-quote"' in body
    assert '<p class="center">I can smell winter in the air<br>The petals of the rose<br>Fall mercilessly</p>' in body
    assert '<h2 class="section-heading">A smaller section</h2>' in body
    # First paragraph after the heading and after a scene break is not indented.
    assert body.count('class="no-indent"') >= 2


def test_every_paragraph_is_kept(samples):
    book = di.import_docx(str(samples / "headed.docx"))
    body = body_of(di.chapter_html(book.chapters[1], 14, 1.5, "English", "Garamond", "fonts/Garamond.ttf", 0))
    for i in range(1, 41):
        assert f"Paragraph {i} of chapter two." in body


def test_part_pages_above_chapters(samples):
    book = di.import_docx(str(samples / "parts.docx"))
    assert [c.title for c in book.chapters] == ["Part One", "I", "II", "Part Two", "III"]
    assert book.chapter_level == 1


def test_chapter_lines_without_heading_styles(samples):
    book = di.import_docx(str(samples / "plain.docx"))
    assert [c.title for c in book.chapters] == ["Prologue", "Chapter One", "CHAPTER 2", "XIV"]
    assert [b.text for b in book.front_matter] == ["For my mother."]
    # An ordinary sentence that starts with "Chapter 1" stays in the text.
    assert "Chapter 1 was long ago" in book.chapters[-1].blocks[-1].text


@pytest.mark.parametrize("line,expected", [
    ("Chapter 12", True), ("CHAPTER TWENTY-ONE: Home", True), ("Part Two", True),
    ("Prologue", True), ("XIV", True), ("अध्याय 3", True),
    ("Part of me wanted to go.", False), ("Book of days", False), ("Chapter 1 was long ago, in a real sentence that goes on", False),
])
def test_chapter_line_pattern(line, expected):
    block = di.Block(kind="para", text=line)
    assert di._looks_like_chapter_title(block) is expected


def test_choose_split_manually(samples):
    book = di.import_docx(str(samples / "headed.docx"), di.SPLIT_NONE)
    assert len(book.chapters) == 1 and book.chapters[0].title == ""
    # Splitting at Heading 2 also gives each Heading 1 its own section.
    book = di.import_docx(str(samples / "headed.docx"), "heading2")
    assert [c.title for c in book.chapters] == [
        "Chapter 1 - The Rains", "A smaller section", "Chapter 2 - Ink", "Epilogue"]


def test_typed_indents_and_empty_paragraphs(tmp_path):
    doc = Document()
    doc.add_heading("One", level=1)
    doc.add_paragraph("\tA paragraph with a typed tab indent.")
    doc.add_paragraph("")
    doc.add_paragraph("   Spaces too.")
    centred = doc.add_paragraph("THE END")
    centred.alignment = WD_ALIGN_PARAGRAPH.CENTER
    path = tmp_path / "t.docx"
    doc.save(str(path))
    book = di.import_docx(str(path))
    body = body_of(di.chapter_html(book.chapters[0], 14, 1.5, "English", "G", "g", 0))
    assert '<p class="no-indent">A paragraph with a typed tab indent.</p>' in body
    assert "<p>Spaces too.</p>" in body
    assert '<p class="center">THE END</p>' in body
    assert "<p></p>" not in body
