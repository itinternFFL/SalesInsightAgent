"""Generate RAG summary chunks from ANY tabular data, using auto-detected
column roles (src/column_roles.py) instead of a hardcoded schema - the
generalized replacement for the old sales-only src/summarize.py. Produces
the same proven chunk SHAPES that module validated (per-dimension totals,
per-period trends, stated HIGHEST/LOWEST/LARGEST conclusions, a grand
total) - parameterized by whatever metrics/dimensions/period were
actually detected for this specific file, not fixed sales columns.

chunk_type values here (metric_total, dimension_metric_totals,
metric_trend) are deliberately new/distinct from src/index.py's
AUTHORITATIVE_CHUNK_TYPES/WHOLE_PERIOD_AGGREGATE_TYPES - see this phase's
plan file for why that keeps retrieve() reusable with zero code changes.
"""

import pandas as pd

from src.column_roles import RESERVED_PERIOD_COLUMN, infer_roles

TOP_N_PER_DIMENSION = 10


def _fmt_number(x: float) -> str:
    if abs(x - round(x)) < 1e-9:
        return f"{x:,.0f}"
    return f"{x:,.2f}"


def _rank_by_magnitude(sums: pd.Series, n: int | None = None) -> pd.Series:
    """Same magnitude-first ranking src/summarize.py used - a figure
    further from zero reflects more activity, regardless of sign (this
    dataset's negative-by-convention figures aren't losses)."""
    ranked = sums.reindex(sums.abs().sort_values(ascending=False).index)
    return ranked.head(n) if n is not None else ranked


def _metric_total_chunks(df: pd.DataFrame, metrics: list[str], source_name: str) -> list[dict]:
    chunks = []
    for metric in metrics:
        total = df[metric].sum()
        avg = df[metric].mean()
        text = (
            f"In {source_name}, the TOTAL {metric} across all {len(df):,} rows "
            f"is {_fmt_number(total)}. The AVERAGE {metric} per row is "
            f"{_fmt_number(avg)}."
        )
        chunks.append({"text": text, "chunk_type": "metric_total", "source_name": source_name})
    return chunks


def _dimension_metric_totals_chunks(
    df: pd.DataFrame, metrics: list[str], dimensions: list[str], source_name: str
) -> list[dict]:
    chunks = []
    for dimension in dimensions:
        for metric in metrics:
            totals = df.groupby(dimension)[metric].sum()
            if totals.empty:
                continue
            ranked = _rank_by_magnitude(totals, TOP_N_PER_DIMENSION)
            ranked_str = "; ".join(f"{k} ({_fmt_number(v)})" for k, v in ranked.items())
            text = (
                f"In {source_name}, TOTAL {metric} by {dimension}, ranked by "
                f"magnitude - largest first: {ranked_str}. The {dimension} with "
                f"the LARGEST {metric} by magnitude was '{ranked.index[0]}' "
                f"with {_fmt_number(ranked.iloc[0])}."
            )
            chunks.append({
                "text": text,
                "chunk_type": "dimension_metric_totals",
                "source_name": source_name,
            })
    return chunks


def _metric_trend_chunks(
    df: pd.DataFrame, metrics: list[str], period: str, source_name: str
) -> list[dict]:
    # The internal reserved column name (src/column_roles.py) is never
    # meant to appear in model-facing text - "period" reads naturally
    # whether it's that injected column or a real in-sheet one.
    period_label = "period" if period == RESERVED_PERIOD_COLUMN else period
    chunks = []
    for metric in metrics:
        by_period = df.groupby(period)[metric].sum()
        try:
            by_period = by_period.sort_index()
        except TypeError:
            pass  # mixed/unsortable period values - keep groupby's own order
        if by_period.empty:
            continue
        trend_str = "; ".join(f"{p}: {_fmt_number(v)}" for p, v in by_period.items())
        highest = _rank_by_magnitude(by_period, 1).index[0]
        lowest = by_period.abs().idxmin()
        text = (
            f"In {source_name}, {metric} by {period_label}: {trend_str}. By "
            f"magnitude, the HIGHEST {period_label} for {metric} was {highest} "
            f"({_fmt_number(by_period[highest])}) and the LOWEST was {lowest} "
            f"({_fmt_number(by_period[lowest])})."
        )
        chunks.append({"text": text, "chunk_type": "metric_trend", "source_name": source_name})
    return chunks


def build_generic_chunks(df: pd.DataFrame, source_name: str, preamble: str = "") -> list[dict]:
    """df: one already-loaded table (one sheet, or one extracted PDF/Word
    table) - no fixed schema assumed. Returns [] if no usable metric was
    detected at all (e.g. a table that's actually all-text/IDs) - callers
    fall back to free-text chunking in that case, same as a document with
    no table found.

    `preamble` is optional user-supplied context (description/category -
    see src/generic_index.py's _metadata_preamble) prepended to every
    chunk's text, not just shown in a file listing - this is what actually
    lets it influence retrieval and disambiguate an oddly-named column
    (e.g. "this is the Dairy category's net sales after discounts" next to
    a column literally named "Amount in Local Currency")."""
    if df.empty:
        return []

    roles = infer_roles(df)
    metrics = roles["metrics"]
    if not metrics:
        return []

    chunks = _metric_total_chunks(df, metrics, source_name)
    if roles["dimensions"]:
        chunks += _dimension_metric_totals_chunks(df, metrics, roles["dimensions"], source_name)
    if roles["period"]:
        chunks += _metric_trend_chunks(df, metrics, roles["period"], source_name)

    if preamble:
        for chunk in chunks:
            chunk["text"] = f"{preamble} {chunk['text']}"
    return chunks
