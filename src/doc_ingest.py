"""General-document extraction + chunking - the non-sales counterpart to
src/ingest.py. Handles arbitrary PDFs, Word docs, Excel sheets, and plain
text files (HR policies, contracts, finance sheets that aren't sales
reports, anything else) with no fixed column schema - just extracted text,
split into retrieval-sized chunks. See src/doc_index.py for how these
chunks get embedded, and ACCESS-CONTROL.md / the project's plan file for
why this is a deliberately separate pipeline from the sales one (that one
stays pandas-exact; this one is standard semantic-chunk RAG).
"""

import io
from pathlib import Path

import pandas as pd
import pdfplumber
from docx import Document

from src.file_types import detect_file_type
from src.ingest import UnsupportedFileError

TARGET_WORDS = 200
OVERLAP_WORDS = 30


def _split_into_chunks(text: str) -> list[str]:
    """Paragraph-aware sliding window: merges consecutive paragraphs up to
    ~TARGET_WORDS, with ~OVERLAP_WORDS carried into the next chunk so a
    fact split across a chunk boundary isn't lost to either side. Simple
    on purpose - no new dependency, matches this codebase's existing
    preference for direct, inspectable code over a text-splitting library
    for a job this size."""
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    if not paragraphs:
        paragraphs = [text.strip()] if text.strip() else []

    chunks: list[str] = []
    current_words: list[str] = []

    for para in paragraphs:
        para_words = para.split()
        if current_words and len(current_words) + len(para_words) > TARGET_WORDS:
            chunks.append(" ".join(current_words))
            current_words = current_words[-OVERLAP_WORDS:] if OVERLAP_WORDS else []
        current_words.extend(para_words)
        while len(current_words) > TARGET_WORDS * 2:
            # A single paragraph far bigger than the target - cut it down
            # to size directly rather than letting one chunk balloon.
            chunks.append(" ".join(current_words[:TARGET_WORDS]))
            current_words = current_words[TARGET_WORDS - OVERLAP_WORDS:]

    if current_words:
        chunks.append(" ".join(current_words))

    return chunks


def _extract_pdf_text(file_bytes: bytes) -> str:
    pages = []
    with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
    return "\n\n".join(pages)


def _extract_docx_text(file_bytes: bytes) -> str:
    doc = Document(io.BytesIO(file_bytes))
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                parts.append(" | ".join(cells))
    return "\n\n".join(parts)


def _format_sheet_as_text(df: pd.DataFrame) -> str:
    """Plain 'ColA: val1 | ColB: val2' lines, one per row - no tabulate
    dependency needed for a real markdown table, and this reads at least
    as well for an embedding model (which doesn't benefit from column
    alignment the way a human reader does)."""
    columns = [str(c) for c in df.columns]
    lines = []
    for _, row in df.iterrows():
        lines.append(" | ".join(f"{col}: {row[col]}" for col in columns))
    return "\n".join(lines)


def _extract_xlsx_text(file_bytes: bytes) -> str:
    """Generic spreadsheet -> text, no EXPECTED_COLUMNS/CLEANERS assumption
    - this is for finance/other sheets that aren't the sales-report
    format src/ingest.py handles. Each sheet becomes one row-per-line text
    block; no attempt at numeric aggregation (see this plan's Context -
    exact-number guarantees are deliberately sales-only)."""
    sheets = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None)
    parts = []
    for sheet_name, df in sheets.items():
        if df.empty:
            continue
        parts.append(f"## {sheet_name}\n\n{_format_sheet_as_text(df)}")
    return "\n\n".join(parts)


def _extract_txt_text(file_bytes: bytes) -> str:
    # Strict decode - a genuinely binary file (image, executable, etc.)
    # should be rejected as unsupported, not silently turned into garbage
    # chunks via a lossy ("replace") decode.
    return file_bytes.decode("utf-8")


_EXTRACTORS = {
    "pdf": _extract_pdf_text,
    "docx": _extract_docx_text,
    "xlsx": _extract_xlsx_text,
}


def extract_chunks(file_bytes: bytes, filename: str) -> list[dict]:
    """Returns [{"filename", "chunk_index", "text"}, ...] for one file.
    Dispatches on real file signature (src/file_types.py), with a plain-
    text fallback for anything that isn't a recognized binary format -
    txt/md/csv and similar all read fine as UTF-8 text, so there's no need
    for a signature check on those; only a genuinely unrecognized binary
    format is rejected."""
    file_type = detect_file_type(file_bytes)
    extractor = _EXTRACTORS.get(file_type)

    if extractor is None:
        try:
            text = _extract_txt_text(file_bytes)
        except Exception as e:
            raise UnsupportedFileError(
                f"Could not read {filename} as a document - unrecognized file type."
            ) from e
    else:
        try:
            text = extractor(file_bytes)
        except Exception as e:
            raise UnsupportedFileError(
                f"Could not read {filename} - it may be corrupted: {e}"
            ) from e

    chunks = _split_into_chunks(text)
    return [
        {"filename": filename, "chunk_index": i, "text": chunk}
        for i, chunk in enumerate(chunks)
    ]
