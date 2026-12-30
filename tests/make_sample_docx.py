"""Build sample manuscripts for testing the Word import.

Run: python tests/make_sample_docx.py OUT_DIR
"""
import os
import sys

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.shared import Inches


def headed_book(path):
    """Title page, then chapters in Heading 1 with the formatting a novel uses."""
    doc = Document()
    doc.add_paragraph("The Long Monsoon", style="Title")
    doc.add_paragraph("A novel by Asha Rao").alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    doc.add_heading("Chapter 1 - The Rains", level=1)
    p = doc.add_paragraph("The rain came early that year. Ma called it ")
    p.add_run("barsaat").italic = True
    p.add_run(", the way her mother had, and ")
    p.add_run("nobody").bold = True
    p.add_run(" argued with her.")
    # A word Word has split into two runs, both italic.
    p = doc.add_paragraph("He read the letter twice: ")
    p.add_run("Come ho").italic = True
    p.add_run("me soon").italic = True
    p.add_run(". Then he folded it away.")
    doc.add_paragraph("Nothing in this sentence should be in italics at all.")
    doc.add_paragraph("***")
    doc.add_paragraph("The second scene starts after the break, and it has an ordinary indent? No, the first line after a break is not indented.")
    doc.add_paragraph("“Love never goes to waste,” she said, and the quote style keeps it set in from both sides.", style="Quote")
    poem = doc.add_paragraph()
    poem.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = poem.add_run("I can smell winter in the air")
    r.add_break()
    poem.add_run("The petals of the rose")
    r = poem.runs[-1]
    r.add_break()
    poem.add_run("Fall mercilessly")
    doc.add_heading("A smaller section", level=2)
    p = doc.add_paragraph("Water is H")
    p.add_run("2").font.subscript = True
    p.add_run("O and this is the 1")
    p.add_run("st").font.superscript = True
    p.add_run(" footnote-like mark.")

    doc.add_heading("Chapter 2 - Ink", level=1)
    for i in range(1, 41):
        p = doc.add_paragraph(f"Paragraph {i} of chapter two. ")
        p.add_run("Only this clause is italic").italic = True
        p.add_run(" and the rest of the paragraph is plain text that runs on long enough to wrap across several lines of the page.")

    doc.add_heading("Epilogue", level=1)
    p = doc.add_paragraph("The end, written in ")
    p.add_run("Emphasis").style = doc.styles["Emphasis"]
    p.add_run(" character style.")
    doc.save(path)


def parts_book(path):
    """A Heading 1 part page above Heading 2 chapters."""
    doc = Document()
    doc.add_heading("Part One", level=1)
    doc.add_heading("I", level=2)
    doc.add_paragraph("First chapter text.")
    doc.add_heading("II", level=2)
    doc.add_paragraph("Second chapter text.")
    doc.add_heading("Part Two", level=1)
    doc.add_heading("III", level=2)
    doc.add_paragraph("Third chapter text.")
    doc.save(path)


def plain_book(path):
    """No heading styles: chapter titles typed as ordinary lines."""
    doc = Document()
    doc.add_paragraph("For my mother.")
    doc.add_paragraph("Prologue")
    doc.add_paragraph("Before it all began.")
    doc.add_paragraph("Chapter One")
    p = doc.add_paragraph("It was a ")
    p.add_run("bright").italic = True
    p.add_run(" cold day.")
    doc.add_paragraph("CHAPTER 2")
    doc.add_paragraph("A chapter heading in capitals.")
    doc.add_paragraph("XIV")
    doc.add_paragraph("A roman numeral alone.")
    doc.add_paragraph("Chapter 1 was long ago, says this ordinary sentence that is much longer than any chapter title would be in a real book.")
    doc.save(path)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    headed_book(os.path.join(out, "sample_headed.docx"))
    parts_book(os.path.join(out, "sample_parts.docx"))
    plain_book(os.path.join(out, "sample_plain.docx"))
    print("written to", out)
