"""Embed general-document chunks into a retrieval-ready DataFrame - the
non-sales counterpart to src/index.py's build_index_from_df(). No disk
cache tier here (unlike src/index.py's get_index()): there's no single
"whole dataset" to merge documents into the way sales rows combine into
one table, so caching happens one level up, in the per-request RBAC-
scoped cache backend/main.py already keeps for the sales index - this
just builds fresh from a given file list.

chunk_type="document_chunk" on every row is deliberate, not cosmetic -
src/index.py's retrieve() checks chunk_type for its month-filter and
"authoritative chunk" boost, and this value is absent from both of those
sales-specific sets, making retrieve() a safe no-op for document rows
and fully reusable as-is (see this phase's plan file).
"""

from pathlib import Path

import pandas as pd

from src.doc_ingest import extract_chunks
from src.embeddings import embed


def build_doc_index(paths: list[Path]) -> pd.DataFrame:
    rows = []
    for path in paths:
        rows.extend(extract_chunks(path.read_bytes(), path.name))

    columns = ["filename", "chunk_index", "text"]
    df = pd.DataFrame(rows, columns=columns)
    df["chunk_type"] = "document_chunk"

    if len(df):
        df["embedding"] = list(embed(df["text"].tolist()))
    else:
        df["embedding"] = []

    return df
