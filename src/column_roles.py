"""Auto-detect what each column in an arbitrary tabular upload is FOR -
the replacement for src/ingest.py's old hardcoded EXPECTED_COLUMNS dict.
No sales-specific (or any other vertical-specific) column names anywhere
here; this has to work equally for a sales report, a finance budget sheet,
or an HR headcount table.

One real, flagged-not-hidden judgment call: telling a genuine numeric
METRIC (sum it, it means something - net sales, quantity, headcount)
apart from a numeric-looking IDENTIFIER (summing it is meaningless -
employee ID, invoice number, material code) can't be done from the
values alone in general - a column of all-unique numbers could be either.
The one heuristic used is the column's NAME matching a generic identifier
pattern (id/no/code/number/key as a whole segment) - domain-agnostic, not
tied to any particular vertical's vocabulary, but still a real heuristic
that can misfire on an unusually-named column.
"""

import re

import pandas as pd

MAX_METRICS = 6
MAX_DIMENSIONS = 3
MIN_DIMENSION_CARDINALITY = 2
MAX_DIMENSION_CARDINALITY = 50

_ID_LIKE_PATTERN = re.compile(r"\b(id|no|code|number|key)\b", re.IGNORECASE)

_MONTH_NAMES = (
    "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|"
    "january|february|march|april|june|july|august|september|october|november|december"
)
_PERIOD_NAME_PATTERN = re.compile(
    r"(^|[\s_-])(date|month|period|year|quarter)([\s_-]|$)", re.IGNORECASE
)


def _looks_id_like(column_name: str) -> bool:
    return bool(_ID_LIKE_PATTERN.search(str(column_name)))


def _looks_like_period_column(column_name: str, series: pd.Series) -> bool:
    if pd.api.types.is_datetime64_any_dtype(series):
        return True
    if _PERIOD_NAME_PATTERN.search(str(column_name)):
        return True
    # A handful of string values matching a month name/abbreviation is a
    # reasonable signal even without a date-typed column or a period-ish
    # name (e.g. a column literally named "Apr-2026" headers aren't
    # possible in a DataFrame, but a values column containing month-year
    # strings is).
    if series.dtype == object:
        sample = series.dropna().astype(str).head(20)
        if len(sample) and sample.str.contains(_MONTH_NAMES, case=False, regex=True).mean() > 0.5:
            return True
    return False


RESERVED_PERIOD_COLUMN = "_report_period"


def infer_roles(df: pd.DataFrame) -> dict:
    """Returns {"metrics": [...], "dimensions": [...], "period": col_or_None}.
    Capped at MAX_METRICS/MAX_DIMENSIONS to avoid a combinatorial chunk
    explosion on a wide spreadsheet - see src/generic_summarize.py.

    If RESERVED_PERIOD_COLUMN is present, it always wins over any in-sheet
    date-like column, no cardinality comparison needed - src/generic_index.py
    injects it from each file's own filename/title (reusing
    src/ingest.py's existing month-detection) specifically because some
    real exports store a per-TRANSACTION date/"Month" column that's far
    too granular (or, confirmed on this project's real Dairy sheets,
    literally a full per-row timestamp mislabeled "Month") to represent
    "which reporting period this file covers" - the filename is the
    authoritative source for that, same as the original sales pipeline
    relied on it rather than trusting the in-sheet column."""
    if RESERVED_PERIOD_COLUMN in df.columns:
        period_col = RESERVED_PERIOD_COLUMN
    else:
        period_col = None

    metric_candidates = []
    dimension_candidates = []
    period_candidates = []  # (col, cardinality) - picked by LOWEST cardinality below
    n_rows = len(df)

    for col in df.columns:
        series = df[col]

        if col == RESERVED_PERIOD_COLUMN:
            continue

        if period_col is None and _looks_like_period_column(col, series):
            # Don't just take the first match - a raw day-level "Date"
            # column and a "Month" column can both look period-like, and
            # the day-level one would make every trend chunk a useless
            # wall of hundreds of single-day entries instead of a
            # meaningful month-by-month trend. Collect every candidate
            # and let the cardinality comparison below (done once all
            # columns are scanned) pick the coarser, more useful one.
            period_candidates.append((col, series.nunique(dropna=True)))
            continue

        if pd.api.types.is_numeric_dtype(series):
            if _looks_id_like(col):
                continue
            non_null = series.dropna()
            if not len(non_null):
                continue
            # A sequential code/identifier (material code, order number) is
            # almost always a positive whole number with little variation
            # in shape; a genuine measured quantity is far more likely to
            # include negative values (a real signal in this kind of
            # accounting data, not sales-specific) or fractional values
            # (quantities, rates). Name matching alone missed columns like
            # a bare "Material" with no "code"/"id" in its name at all -
            # this catches those without hardcoding any column name.
            has_negative = (non_null < 0).any()
            has_decimals = not (non_null == non_null.round()).all()
            shape_score = (2 if has_negative else 0) + (1 if has_decimals else 0)
            metric_candidates.append((col, shape_score, len(non_null)))
            continue

        if pd.api.types.is_datetime64_any_dtype(series):
            continue  # a date column that lost out on being the period - not a dimension either

        cardinality = series.nunique(dropna=True)
        upper_bound = min(MAX_DIMENSION_CARDINALITY, max(5, n_rows // 2))
        if MIN_DIMENSION_CARDINALITY <= cardinality <= upper_bound:
            dimension_candidates.append((col, cardinality))

    # Shape score first (negative/decimal values are strong "real metric"
    # signals), non-null count as a tiebreak only.
    metric_candidates.sort(key=lambda x: (x[1], x[2]), reverse=True)
    dimension_candidates.sort(key=lambda x: x[1])  # lower cardinality = cleaner dimension first
    # Lowest-cardinality period candidate wins - see the loop above for why
    # (prefers "Month" over a raw day-level "Date" when both exist). Only
    # used when RESERVED_PERIOD_COLUMN didn't already settle it above.
    if period_col is None and period_candidates:
        period_col = min(period_candidates, key=lambda x: x[1])[0]

    return {
        "metrics": [c for c, _, _ in metric_candidates[:MAX_METRICS]],
        "dimensions": [c for c, _ in dimension_candidates[:MAX_DIMENSIONS]],
        "period": period_col,
    }
