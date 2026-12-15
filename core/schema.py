"""Infer a proposed schema from a sample; the requester reviews it in the UI."""
import pandas as pd

TYPES = ["VARCHAR", "BIGINT", "DECIMAL(18,2)", "DATE", "TIMESTAMP"]
PATTERNS = [("BIGINT", r"-?\d+"), ("DECIMAL(18,2)", r"-?\d+\.\d+"), ("DATE", r"\d{4}-\d{2}-\d{2}"),
            ("TIMESTAMP", r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(\.\d+)?")]


def _clean(s):
    v = s.dropna().astype(str).str.strip()
    return v[(v != "") & (v.str.lower() != "none") & (v.str.lower() != "nan")]


def infer_type(s):
    v = _clean(s)
    if v.empty:
        return "VARCHAR"
    for t, pat in PATTERNS:
        if v.str.fullmatch(pat).all():
            return t
    return "VARCHAR"


def infer(df: pd.DataFrame, pk_hint=None, declared=None):
    """declared: optional {col: type} from source metadata (e.g. SQL Server) that wins over inference."""
    rows, pk_found = [], False
    for i, col in enumerate(df.columns, 1):
        s, name = df[col], col.upper()
        has_nulls = len(_clean(s)) < len(s)
        is_pk = name == (pk_hint or "").upper() or (
            not pk_hint and not pk_found and name.endswith("_ID") and not has_nulls and s.is_unique)
        pk_found |= is_pk
        rows.append({"column_name": name, "data_type": (declared or {}).get(name) or infer_type(s),
                     "is_nullable": bool(has_nulls and not is_pk), "is_pk": bool(is_pk), "ordinal": i,
                     "sample_value": str(_clean(s).iloc[0]) if len(_clean(s)) else ""})
    return rows
