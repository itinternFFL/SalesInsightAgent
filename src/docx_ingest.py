"""Word (.docx) extraction - one of the extractors src/ingest.py's
parse_upload() dispatches to (alongside Excel and PDF). Uses python-docx.

Real tables (document.tables) are extracted the same structured way as a
PDF table, reusing src/ingest.py's shared _clean_extracted_table -
category is guessed from the nearest preceding paragraph text, since
python-docx has no per-page grouping the way pdfplumber does.

The expected case, per product confirmation, is that these documents have
NO real tables - the sales data is free-form text. Rather than guess-parse
financial figures out of prose with no real sample to validate against
(a real risk of silently fabricating wrong numbers), that case returns
zero rows plus the raw extracted text, flagged for manual review through
the same confirm/reject flow a schema mismatch already uses - see
extract()'s docstring below.
"""

import io
from pathlib import Path

import pandas as pd
from docx import Document
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph

from src.ingest import (
    COMMON_COLUMNS,
    SheetParseResult,
    UploadParseResult,
    _clean_extracted_table,
    _detect_category_from_text,
    _month_from_filename,
    _month_from_text,
)

# How many of the most recent non-empty paragraphs to consider "nearby" a
# table for category detection - keeps a category found before an early
# table from bleeding into a later, unrelated one.
NEARBY_PARAGRAPH_WINDOW = 5


def _iter_block_items(document):
    """Standard python-docx recipe: paragraphs and tables in true document
    order (python-docx's own .paragraphs/.tables properties each lose the
    other type's interleaving, which is exactly what's needed to tell
    which paragraph text sits near which table)."""
    for child in document.element.body.iterchildren():
        if child.tag == qn("w:p"):
            yield Paragraph(child, document)
        elif child.tag == qn("w:tbl"):
            yield Table(child, document)


def extract(file_bytes: bytes, filename: str) -> UploadParseResult:
    doc = Document(io.BytesIO(file_bytes))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    month = _month_from_filename(Path(filename)) or _month_from_text(all_text)

    sheets: list[SheetParseResult] = []
    recent_paragraphs: list[str] = []
    table_count = 0

    for block in _iter_block_items(doc):
        if isinstance(block, Paragraph):
            if block.text.strip():
                recent_paragraphs.append(block.text)
                recent_paragraphs = recent_paragraphs[-NEARBY_PARAGRAPH_WINDOW:]
            continue

        table_count += 1
        rows = [[cell.text.strip() for cell in row.cells] for row in block.rows]
        if len(rows) < 2:
            continue  # no header + at least one data row

        category = _detect_category_from_text("\n".join(recent_paragraphs))
        sheets.append(
            _clean_extracted_table(
                header=rows[0],
                rows=rows[1:],
                category=category,
                month=month,
                filename=filename,
                sheet_label=f"table {table_count}",
            )
        )

    if not sheets:
        sheets.append(
            SheetParseResult(
                sheet_name="document text",
                category="unknown",
                df=pd.DataFrame(columns=COMMON_COLUMNS),
                row_count=0,
                dropped_blank_rows=0,
                duplicate_rows=0,
                positive_sign_rows=0,
                schema_issues=[
                    "This document has no tables - free-form text extraction of sales "
                    "figures isn't supported yet (no real sample file to build reliable "
                    "parsing against). The extracted text is available below for manual "
                    "review; please share a sample report in this format so automatic "
                    "extraction can be added safely."
                ],
                raw_text=all_text,
            )
        )

    return UploadParseResult(filename=filename, month=month, sheets=sheets)
