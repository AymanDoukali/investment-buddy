"""One page of a long table: search, filters, sort and cut are done on the whole table, then the rows of the asked page are drawn."""

import json
import math

import numpy as np
import pandas as pd

FILTER_OPS = (">=", "<=", "=", "contains", "is")  # the first three compare numbers, the last two compare text


def _number(v) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return math.nan


def _filtered(frame: pd.DataFrame, filters: list[tuple[str, str, str]]) -> pd.DataFrame:
    """The rows that pass every filter. A row whose value is missing fails a numeric filter. A filter on an unknown column or with an
    unknown operator, or a number that is not one, is ignored: it comes from a form, and the page must not fail on it."""
    for col, op, value in filters:
        if col not in frame.columns or op not in FILTER_OPS:
            continue
        if op in FILTER_OPS[:3]:
            wanted = _number(value)
            if math.isnan(wanted):
                continue
            n = pd.to_numeric(frame[col].map(_number), errors="coerce")
            mask = {">=": n >= wanted, "<=": n <= wanted, "=": pd.Series(np.isclose(n, wanted, rtol=1e-6), index=frame.index) & n.notna()}[op]
        else:
            text = frame[col].fillna("").astype(str).str.lower()
            mask = text.str.contains(value.lower(), regex=False) if op == "contains" else text == value.lower()
        frame = frame[mask.fillna(False)]
    return frame


def page_of(frame: pd.DataFrame, size: int, *, q: str = "", search: tuple[str, ...] = (), sorts: list[tuple[str, bool]] = (),
            filters: list[tuple[str, str, str]] = (), page: int = 0, prepare=None) -> dict:
    """The rows of one page of `frame`, with what the pager needs. `search` lists the columns the text is looked for in
    (case-insensitive, any of them); `filters` are (column, operator, value) triples, all of which must hold; `prepare(frame)` runs on the rows that
    the search and the filters leave, before the sort (a score relative to them: a filter on a column it makes is applied after it); `sorts` are
    (column, ascending) pairs, the first the main one (a column that is not in the frame is ignored); missing values go last."""
    total = len(frame)
    q = q.strip()
    if q:
        hit = pd.Series(False, index=frame.index)
        for c in search:
            if c in frame:
                hit |= frame[c].fillna("").astype(str).str.contains(q, case=False, regex=False)
        frame = frame[hit]
    early = [f for f in filters if f[0] in frame.columns]
    frame = _filtered(frame, early)
    if prepare:
        frame = prepare(frame)
    frame = _filtered(frame, [f for f in filters if f not in early])
    sorts = [(c, a) for c, a in sorts if c in frame.columns]
    if sorts:
        keys = {}
        for i, (col, _) in enumerate(sorts):
            key = frame[col]
            keys[f"_k{i}"] = key.astype(float) if col == "in_ig" else key.map(lambda v: v.lower() if isinstance(v, str) else v)  # bool or None: numbers
        frame = frame.assign(**keys).sort_values(list(keys), ascending=[a for _, a in sorts], na_position="last", kind="stable").drop(columns=list(keys))
    matched = len(frame)
    pages = max(1, -(-matched // size))
    page = min(max(page, 0), pages - 1)
    rows = frame.iloc[page * size:(page + 1) * size]
    applied = [f for f in filters if f[0] in frame.columns and f[1] in FILTER_OPS]
    return {"rows": rows.astype(object).where(rows.notna(), None).to_dict("records"), "total": total, "matched": matched, "page": page,
            "pages": pages, "first": page * size + 1 if matched else 0, "last": min((page + 1) * size, matched), "q": q,
            "sorts_text": ",".join(f"{c}:{'asc' if a else 'desc'}" for c, a in sorts), "order": {c: (i + 1, a) for i, (c, a) in enumerate(sorts)},
            "filters_text": json.dumps(applied), "n_filters": len(applied)}


def parse_sorts(text: str) -> list[tuple[str, bool]]:
    """[(column, ascending)] from "score:desc,name:asc"; a part that is not of that form is dropped, so is a column given twice."""
    out: list[tuple[str, bool]] = []
    for part in text.split(","):
        col, _, way = part.rpartition(":")
        if col and way in ("asc", "desc") and col not in [c for c, _ in out]:
            out.append((col, way == "asc"))
    return out


def parse_filters(text: str) -> list[tuple[str, str, str]]:
    """[(column, operator, value)] from the JSON the table form carries ([["sector", "contains", "tech"], ...]); anything else gives no filter."""
    try:
        raw = json.loads(text) if text else []
        return [(str(c), str(op), str(v)) for c, op, v in raw][:20]
    except (ValueError, TypeError):
        return []


def sort_choice(sort: str, current: str, extend: bool = False) -> list[tuple[str, bool]]:
    """The sort after a click on a header (`sort`), from the one in force (`current`, as parse_sorts reads it): a header clicked again reverses the
    main sort, a new header starts ascending and replaces the others; with `extend` (shift-click) a new header becomes the next criterion and a
    header already used reverses its own way. No click keeps the sort."""
    now = parse_sorts(current)
    if not sort:
        return now
    if extend:
        if any(c == sort for c, _ in now):
            return [(c, not a if c == sort else a) for c, a in now]
        return [*now, (sort, True)]
    return [(sort, not now[0][1])] if now and now[0][0] == sort else [(sort, True)]
