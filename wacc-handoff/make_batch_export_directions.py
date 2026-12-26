"""Build the Word doc with directions for the WACC batch export script.

Produces wacc-batch-export-directions.docx in the same folder. Run with
plain `python make_batch_export_directions.py`."""
from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH


OUT = Path(__file__).resolve().parent / "wacc-batch-export-directions.docx"


def _add_heading(doc: Document, text: str, level: int = 1) -> None:
    h = doc.add_heading(text, level=level)
    for run in h.runs:
        run.font.color.rgb = RGBColor(0x1A, 0x16, 0x12)


def _add_para(doc: Document, text: str, *, bold: bool = False, italic: bool = False,
              size: int = 11) -> None:
    p = doc.add_paragraph()
    r = p.add_run(text)
    r.bold = bold
    r.italic = italic
    r.font.size = Pt(size)


def _add_code(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Inches(0.25)
    r = p.add_run(text)
    r.font.name = "Consolas"
    r.font.size = Pt(10)
    r.font.color.rgb = RGBColor(0x2E, 0x44, 0x28)


def _add_bullet(doc: Document, text: str, *, level: int = 0) -> None:
    style = "List Bullet" if level == 0 else "List Bullet 2"
    p = doc.add_paragraph(text, style=style)
    for r in p.runs:
        r.font.size = Pt(11)


def build() -> Path:
    doc = Document()

    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.LEFT
    r = title.add_run("WACC Batch Export \u2014 Directions")
    r.bold = True
    r.font.size = Pt(18)

    _add_para(doc,
              "For the Perspectives on Writing series. This script turns a "
              "folder of InDesign books into a parallel folder of IDML files "
              "plus the images each book links to, so Graphion can build "
              "accessible EPUBs with every figure in place.",
              italic=True)

    doc.add_paragraph()

    _add_heading(doc, "What the script does", level=1)
    _add_para(doc,
              "InDesign packages a book as the .indd layout plus a "
              "Links folder that points to every photo, chart, and figure "
              "the book uses. IDML by itself does not carry those linked "
              "image files \u2014 only the paths to them. This script walks a "
              "folder of InDesign packages, exports each book\u2019s IDML, "
              "and copies its Links folder next to the IDML in the output "
              "tree. Graphion can then build EPUBs and repair PDFs with "
              "every figure rendered at full resolution rather than "
              "borrowed from the published PDF.")

    _add_heading(doc, "What you need before you start", level=1)
    _add_bullet(doc, "Adobe InDesign installed (any version from CC 2019 on \u2014 the script uses standard ExtendScript).")
    _add_bullet(doc, "A folder containing each book\u2019s InDesign package. A package is a folder with an .indd file, a Links subfolder, a Document fonts subfolder, and an instructions.txt. If you have .indd files without their packages, use File \u2192 Package in InDesign to produce one for each book first \u2014 the script needs the Links subfolder to find the images.")
    _add_bullet(doc, "About 2\u20134 GB of free disk space in the output location, depending on how many books you run.")
    _add_bullet(doc, "The script itself: export_idml_batch.jsx. You\u2019ll find it in the shared Google Drive folder at the top level, next to this document.")

    _add_heading(doc, "Step 1 \u2014 arrange the input folder", level=1)
    _add_para(doc,
              "Collect the InDesign packages you want to process into a "
              "single parent folder. The script will walk the tree "
              "recursively, so you can nest by year or by series as long "
              "as every leaf folder is a proper InDesign package. One "
              "working layout:")
    _add_code(doc,
              "WACC-books/\n"
              "    Perspectives-on-Writing/\n"
              "        Radical-Frameworks/\n"
              "            Radical-Frameworks.indd\n"
              "            Links/\n"
              "            Document fonts/\n"
              "            instructions.txt\n"
              "        Pathways/\n"
              "            Pathways.indd\n"
              "            Links/\n"
              "            ...\n"
              "        ...")

    _add_heading(doc, "Step 2 \u2014 open InDesign and load the script", level=1)
    _add_bullet(doc, "Open Adobe InDesign. You don\u2019t need to open any book \u2014 the script opens them one at a time on its own.")
    _add_bullet(doc, "Open the Scripts panel: Window \u2192 Utilities \u2192 Scripts (Mac/Windows identical).")
    _add_bullet(doc, "In the Scripts panel, right-click User and choose Reveal in Finder (Mac) or Reveal in Explorer (Windows).")
    _add_bullet(doc, "Copy export_idml_batch.jsx into that folder. It appears in the Scripts panel immediately.")

    _add_heading(doc, "Step 3 \u2014 run the script", level=1)
    _add_bullet(doc, "In the Scripts panel, double-click export_idml_batch.jsx.")
    _add_bullet(doc, "A folder picker opens. Choose the parent folder you arranged in Step 1 (for example WACC-books).")
    _add_bullet(doc, "A second folder picker opens. Choose where you want the output written. The script will create one subfolder per book; pick an empty folder so nothing gets mixed up with unrelated files.")
    _add_bullet(doc, "InDesign will open each .indd in turn, export its IDML, copy its Links folder next to the IDML, and close the book without saving. Progress appears in the script console.")

    _add_para(doc,
              "On a typical workstation one book takes between 15 seconds "
              "and two minutes depending on image count. The full "
              "Perspectives run (67 books) usually finishes in under an "
              "hour. You can leave it running in the background \u2014 it does "
              "not need any input once the two folders are chosen.",
              italic=True)

    _add_heading(doc, "Step 4 \u2014 verify the output", level=1)
    _add_para(doc, "When the script is done you should see an output tree shaped like:")
    _add_code(doc,
              "WACC-books-out/\n"
              "    Radical-Frameworks/\n"
              "        Radical-Frameworks.idml\n"
              "        Links/\n"
              "            fig-01.tif\n"
              "            fig-02.psd\n"
              "            ...\n"
              "    Pathways/\n"
              "        Pathways.idml\n"
              "        Links/\n"
              "            ...\n"
              "    ...")
    _add_para(doc,
              "Quick checks: every book folder should hold one .idml and "
              "a Links subfolder. If a book\u2019s Links folder is empty or "
              "missing, that book\u2019s InDesign package was missing its "
              "linked images \u2014 re-run File \u2192 Package on that book "
              "in InDesign and give it another pass.")

    _add_heading(doc, "Step 5 \u2014 upload the output to Google Drive", level=1)
    _add_bullet(doc,
                "Open the WACC Accessibility Pilot shared drive and go to the top-level folder:")
    _add_code(doc, "https://drive.google.com/drive/folders/1CZxOlH3F_N1AoxI2AdR3urSpOJGRH9G9")
    _add_bullet(doc,
                "Create a new folder called IDML + Links (dated) inside it, e.g. IDML + Links 2026-12-18.")
    _add_bullet(doc,
                "Drag the WACC-books-out tree into that folder. Once it has finished uploading, let Justin know and he will pull it into Graphion.")

    _add_heading(doc, "Common issues and how to handle them", level=1)
    _add_bullet(doc, "The script window closes immediately with no output. InDesign has not loaded the Scripts panel yet \u2014 close and reopen InDesign, open the Scripts panel, and double-click the script again.")
    _add_bullet(doc, "A book errors out with \u201ccannot find Links folder.\u201d The package for that book was never produced (File \u2192 Package was never run on it). Produce the package in InDesign and re-run just that book by pointing the input picker at its enclosing folder.")
    _add_bullet(doc, "A book errors out mentioning missing fonts. Install the fonts named in the error (or substitute them \u2014 the font choice does not affect IDML export) and re-run that book.")
    _add_bullet(doc, "The output Links folder has fewer images than the package. The InDesign package probably had unresolved links shown in red in the Links panel before packaging. Resolve them in InDesign, re-package, and re-run.")

    _add_heading(doc, "If you prefer to run only a few books first", level=1)
    _add_para(doc,
              "The script walks whatever folder you point it at. If you "
              "want to try one or two books before committing to the "
              "whole run, make a scratch folder, drop one or two package "
              "folders into it, and point the input picker at the scratch "
              "folder. The output structure is the same \u2014 there is no "
              "difference between a one-book run and a sixty-book run "
              "other than how long it takes.")

    _add_heading(doc, "Questions", level=1)
    _add_para(doc,
              "Hit me up at jlewis2@olympic.edu with any error messages or "
              "with the uploaded folder name when you\u2019re done. I\u2019ll kick "
              "off the EPUB and figure-fidelity passes from there.")

    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    out = build()
    print(f"wrote {out} ({out.stat().st_size:,} bytes)")
