"""Build one combined, embedded chunk index from an arbitrary set of
uploaded files - no fixed schema, no separate sales/document pipelines.
Replaces src/index.py's build_index_from_df()+src/doc_index.py's
build_doc_index() with one path:

1. Read each file. A table found in it (every xlsx sheet; a PDF/Word
   table if one exists) goes through step 2; anything left with no table
   (free-text documents, or a PDF/Word file with no table at all) goes
   through src/doc_ingest.py's existing chunker unchanged.
2. Tables are grouped by SCHEMA (identical column set) before
   summarizing - this is what lets "7 months of the same report format"
   combine into one whole-period-spanning set of totals/trends, instead
   of 7 separate single-month chunks each only "trending" across one data
   point. Without this grouping, whole-period questions ("top brand
   across all months") would regress hard versus the old sales pipeline,
   which always computed exact aggregates across the full combined
   dataset - see this phase's plan file.
3. Each schema group's combined DataFrame goes through
   src/column_roles.py + src/generic_summarize.py (no hardcoded columns).
4. Every chunk - tabular or prose - gets embedded
   (src/embeddings.py, unchanged) and chunk_type="document_chunk" or one
   of src/generic_summarize.py's tabular chunk_type values - none of
   which overlap src/index.py's AUTHORITATIVE_CHUNK_TYPES/
   WHOLE_PERIOD_AGGREGATE_TYPES, so retrieve() needs no changes.
"""

import io
from pathlib import Path

import pandas as pd
import pdfplumber
from docx import Document as DocxDocument

from src.column_roles import RESERVED_PERIOD_COLUMN
from src.doc_ingest import extract_chunks as extract_prose_chunks
from src.embeddings import embed
from src.file_types import detect_file_type
from src.generic_summarize import build_generic_chunks
from src.ingest import _month_from_filename, _month_from_text

MAX_HEADER_SCAN_ROWS = 10


def _detect_file_period(path: Path, title_text: str = "", user_period: str | None = None) -> str | None:
    """A user-supplied period (typed in at upload time - see
    backend/main.py's /api/upload and backend/db.py's file_metadata table)
    wins over everything else, since it's a direct correction rather than
    a guess. Otherwise: filename first (e.g.
    'Sale_Report_FMO-Apr-2026.xlsx' -> '2026-04'), then any text scanned
    from the file itself (a PDF/Word's own text, or an xlsx's skipped
    title rows). This is the file-level period injected as
    RESERVED_PERIOD_COLUMN - see src/column_roles.py's docstring for why
    that's trusted over an in-sheet date/Month column, which can be
    per-transaction granularity (or, confirmed on this project's real
    Dairy sheets, a full per-row timestamp mislabeled "Month")."""
    return (
        user_period
        or _month_from_filename(path)
        or (_month_from_text(title_text) if title_text else None)
    )


def _metadata_preamble(meta: dict | None) -> str:
    """One short sentence folding a file's user-supplied description/
    category into model-facing text - see src/generic_summarize.py's
    build_generic_chunks and the prose-chunk handling in build_chunk_index
    below, both of which prepend this to every chunk so it actually
    affects retrieval and disambiguation, not just a file-listing label.
    Period is deliberately NOT included here - it's folded into the data
    itself via RESERVED_PERIOD_COLUMN/_detect_file_period instead, so it's
    already present per-row rather than only in this one-off preamble."""
    if not meta:
        return ""
    parts = []
    if meta.get("category"):
        parts.append(f"Category: {meta['category']}.")
    if meta.get("description"):
        parts.append(str(meta["description"]).strip())
    return " ".join(parts)


def _detect_header_row(raw_no_header: pd.DataFrame) -> int | None:
    """Generic replacement for the old sales-specific 'Month'/'Invoice No'
    anchor scan: the real header row is the first one (within the first
    few rows) that's almost fully populated AND entirely text - title
    rows above it are typically single-cell or numeric subtotal rows,
    neither of which look like a header. No column-name assumption at
    all, works for any tabular export with a title block above the real
    header."""
    n_cols = raw_no_header.shape[1]
    for i in range(min(MAX_HEADER_SCAN_ROWS, len(raw_no_header))):
        row = raw_no_header.iloc[i]
        non_null = row.dropna()
        if len(non_null) < max(2, n_cols * 0.8):
            continue
        if all(isinstance(v, str) for v in non_null):
            return i
    return None


def _inject_period(df: pd.DataFrame, period: str | None) -> pd.DataFrame:
    if period is not None:
        df = df.copy()
        df[RESERVED_PERIOD_COLUMN] = period
    return df


def _title_text(raw_no_header: pd.DataFrame, header_row: int) -> str:
    """Join whatever's in the rows skipped before the real header (title/
    period labels, in this project's real files - see
    _detect_file_period) into one string for the filename-detection
    fallback."""
    cells = raw_no_header.iloc[:header_row].to_numpy().flatten()
    return " ".join(str(c) for c in cells if isinstance(c, str))


def _read_xlsx_tables(path: Path, meta: dict | None = None) -> list[tuple[pd.DataFrame, str]]:
    """Returns [(df, sheet_label), ...] - one entry per sheet that has a
    detectable header row. A sheet with no clean header (e.g. a notes/
    cover sheet) is silently skipped, same as the old pipeline skipped
    sheet names outside CLEANERS."""
    tables = []
    xl = pd.ExcelFile(path)
    user_period = meta.get("period") if meta else None
    for sheet_name in xl.sheet_names:
        raw_no_header = xl.parse(sheet_name, header=None, nrows=MAX_HEADER_SCAN_ROWS)
        header_row = _detect_header_row(raw_no_header)
        if header_row is None:
            continue
        df = xl.parse(sheet_name, header=header_row)
        df.columns = df.columns.astype(str).str.strip()
        df = df.dropna(how="all")
        if df.empty:
            continue
        period = _detect_file_period(path, _title_text(raw_no_header, header_row), user_period)
        df = _inject_period(df, period)
        tables.append((df, f"{path.name} ({sheet_name})"))
    return tables


def _read_pdf_tables(path: Path, meta: dict | None = None) -> list[tuple[pd.DataFrame, str]]:
    tables = []
    user_period = meta.get("period") if meta else None
    with pdfplumber.open(path) as pdf:
        full_text = "\n".join(page.extract_text() or "" for page in pdf.pages)
        period = _detect_file_period(path, full_text, user_period)
        for page in pdf.pages:
            for t_idx, table in enumerate(page.extract_tables() or []):
                if len(table) < 2:
                    continue
                header = [c.strip() if isinstance(c, str) else "" for c in table[0]]
                df = pd.DataFrame(table[1:], columns=header)
                df = _coerce_numeric_strings(df)
                df = _inject_period(df, period)
                tables.append((df, f"{path.name} (page {page.page_number} table {t_idx + 1})"))
    return tables


def _read_docx_tables(path: Path, meta: dict | None = None) -> list[tuple[pd.DataFrame, str]]:
    doc = DocxDocument(str(path))
    full_text = "\n".join(p.text for p in doc.paragraphs)
    user_period = meta.get("period") if meta else None
    period = _detect_file_period(path, full_text, user_period)
    tables = []
    for t_idx, table in enumerate(doc.tables):
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        if len(rows) < 2:
            continue
        df = pd.DataFrame(rows[1:], columns=rows[0])
        df = _coerce_numeric_strings(df)
        df = _inject_period(df, period)
        tables.append((df, f"{path.name} (table {t_idx + 1})"))
    return tables


def read_tables(
    path: Path, file_type: str | None = None, meta: dict | None = None
) -> list[tuple[pd.DataFrame, str]]:
    """Public dispatcher - every table found in `path` (xlsx: one entry
    per sheet; pdf/docx: one per detected table), or [] for a file with
    no table at all. Reused by both build_chunk_index below and
    backend/data_files.py's describe_file(), so the Data page's file
    preview and the actual chat index agree on what a file "is" (tabular
    vs. prose) rather than two separate type-detection code paths that
    could disagree.

    `meta` is a file's optional user-supplied metadata (description/
    period/category - see backend/db.py's file_metadata table) - only its
    "period" is used here, as an override for automatic period detection;
    description/category feed into chunk text instead, in build_chunk_index
    below, since they're not something a single column of values could
    represent."""
    file_type = file_type or detect_file_type(path.read_bytes())
    if file_type == "xlsx":
        return _read_xlsx_tables(path, meta)
    if file_type == "pdf":
        return _read_pdf_tables(path, meta)
    if file_type == "docx":
        return _read_docx_tables(path, meta)
    return []


def _coerce_numeric_strings(df: pd.DataFrame) -> pd.DataFrame:
    """PDF/Word table cells always come back as plain strings, unlike
    Excel's native numeric cells - without this, every column stays
    object dtype and src/column_roles.py's numeric-dtype check would
    never find a metric at all. Tries each column as numeric (after
    stripping thousands-separator commas); leaves it as text if it
    doesn't convert cleanly."""
    df = df.copy()
    for col in df.columns:
        cleaned = df[col].astype(str).str.replace(",", "", regex=False).str.strip()
        numeric = pd.to_numeric(cleaned, errors="coerce")
        if numeric.notna().mean() > 0.8:  # mostly-numeric column - trust the conversion
            df[col] = numeric
    return df


def _schema_signature(df: pd.DataFrame) -> tuple:
    # Excludes RESERVED_PERIOD_COLUMN - it's only present on files where a
    # period was actually detected, so comparing it would wrongly split
    # otherwise-identical reports (one with a detected period, one
    # without) into separate groups.
    return tuple(sorted(str(c) for c in df.columns if c != RESERVED_PERIOD_COLUMN))


def build_chunk_index(paths: list[Path], file_metadata: dict[str, dict] | None = None) -> pd.DataFrame:
    """`file_metadata` is filename -> {"description", "period", "category"}
    (see backend/db.py's file_metadata table) for whichever uploaded files
    have any user-supplied metadata - missing entirely, or missing any of
    the three keys, is fine and just means no override/preamble for that
    file. Passed in by backend/main.py's _scoped_chunk_index rather than
    queried here directly, so this module stays decoupled from the
    backend's database."""
    file_metadata = file_metadata or {}
    schema_groups: dict[tuple, list[pd.DataFrame]] = {}
    schema_labels: dict[tuple, list[str]] = {}
    schema_preambles: dict[tuple, list[str]] = {}
    prose_rows: list[dict] = []

    for path in paths:
        meta = file_metadata.get(path.name)
        preamble = _metadata_preamble(meta)
        file_type = detect_file_type(path.read_bytes())
        tables: list[tuple[pd.DataFrame, str]] = []
        try:
            tables = read_tables(path, file_type, meta)
        except Exception:
            tables = []  # fall through to prose handling below

        if tables:
            for df, label in tables:
                sig = _schema_signature(df)
                schema_groups.setdefault(sig, []).append(df)
                schema_labels.setdefault(sig, []).append(label)
                if preamble:
                    schema_preambles.setdefault(sig, [])
                    if preamble not in schema_preambles[sig]:
                        schema_preambles[sig].append(preamble)
        else:
            # No table found (or not a table-bearing format) - prose path,
            # unchanged from the earlier document-only pipeline.
            try:
                chunks = extract_prose_chunks(path.read_bytes(), path.name)
            except Exception:
                continue  # genuinely unreadable - skip rather than fail the whole index
            if preamble:
                for c in chunks:
                    c["text"] = f"{preamble} {c['text']}"
            prose_rows.extend(chunks)

    all_chunks: list[dict] = []
    for sig, dfs in schema_groups.items():
        combined = pd.concat(dfs, ignore_index=True) if len(dfs) > 1 else dfs[0]
        labels = schema_labels[sig]
        source_name = labels[0] if len(labels) == 1 else f"{len(labels)} combined reports (e.g. {labels[0]})"
        preamble = " ".join(schema_preambles.get(sig, []))
        all_chunks.extend(build_generic_chunks(combined, source_name, preamble))

    for row in prose_rows:
        all_chunks.append({
            "text": row["text"],
            "chunk_type": "document_chunk",
            "filename": row["filename"],
        })

    columns = ["text", "chunk_type", "source_name", "filename"]
    df = pd.DataFrame(all_chunks, columns=columns)
    df["embedding"] = list(embed(df["text"].tolist())) if len(df) else []
    return df
