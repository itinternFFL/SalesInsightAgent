"""PDF extraction - one of the extractors src/ingest.py's parse_upload()
dispatches to (alongside Excel and Word). Uses pdfplumber (pure-Python,
no Ghostscript/Java system dependency, unlike camelot/tabula-py) for both
table detection and plain-text extraction.

Table cells come back as plain strings (unlike Excel's native numeric
cells), and there's no "sheet name" to signal which category (Cereals/
Dairy) a table belongs to - both handled by src/ingest.py's shared
_clean_extracted_table/_detect_category_from_text, reused here rather
than duplicated.
"""

import io
from pathlib import Path

import pandas as pd
import pdfplumber

# pdfplumber's default table-finding strategy ("lines") only sees a table
# that has actual drawn ruling/border lines - a real report exported
# without visible gridlines (common from some "print/save as PDF" paths)
# would otherwise silently yield zero tables. The "text" strategy instead
# infers rows/columns from text alignment and whitespace, so it's tried
# as a fallback whenever the default strategy finds nothing on a page.
TEXT_STRATEGY = {"vertical_strategy": "text", "horizontal_strategy": "text"}

from src.ingest import (
    COMMON_COLUMNS,
    SheetParseResult,
    UploadParseResult,
    _clean_extracted_table,
    _detect_category_from_text,
    _month_from_filename,
    _month_from_text,
)


def extract(file_bytes: bytes, filename: str) -> UploadParseResult:
    month = _month_from_filename(Path(filename))
    sheets: list[SheetParseResult] = []

    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            if month is None:
                month = _month_from_text(page_text)

            category = _detect_category_from_text(page_text)
            tables = page.extract_tables() or page.extract_tables(TEXT_STRATEGY)

            for t_idx, table in enumerate(tables):
                if len(table) < 2:
                    continue  # no header + at least one data row
                sheet_label = f"page {page.page_number} table {t_idx + 1}"
                sheets.append(
                    _clean_extracted_table(
                        header=table[0],
                        rows=table[1:],
                        category=category,
                        month=month,
                        filename=filename,
                        sheet_label=sheet_label,
                    )
                )

    if not sheets:
        sheets.append(
            SheetParseResult(
                sheet_name="document",
                category="unknown",
                df=pd.DataFrame(columns=COMMON_COLUMNS),
                row_count=0,
                dropped_blank_rows=0,
                duplicate_rows=0,
                positive_sign_rows=0,
                schema_issues=["no tables were found in this PDF"],
            )
        )

    return UploadParseResult(filename=filename, month=month, sheets=sheets)
