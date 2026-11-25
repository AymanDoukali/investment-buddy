"""One page of a long table: search, sort and cut are done on the whole table, then the rows of the asked page are drawn."""

import pandas as pd


def page_of(frame: pd.DataFrame, size: int, *, q: str = "", search: tuple[str, ...] = (), sort: str = "", ascending: bool = True,
            page: int = 0, prepare=None) -> dict:
    """The rows of one page of `frame`, with what the pager needs. `search` lists the columns the text is looked for in
    (case-insensitive, any of them); `prepare(frame)` runs on the rows that the search leaves, before the sort (a score relative to them); `sort` must be a column of the frame (anything else is ignored); missing values go last."""
    total = len(frame)
    q = q.strip()
    if q:
        hit = pd.Series(False, index=frame.index)
        for c in search:
            if c in frame:
                hit |= frame[c].fillna("").astype(str).str.contains(q, case=False, regex=False)
        frame = frame[hit]
    if prepare:
        frame = prepare(frame)
    if sort in frame.columns:
        key = frame[sort]
        key = key.astype(float) if sort == "in_ig" else key.map(lambda v: v.lower() if isinstance(v, str) else v)  # bool or None: numbers
        frame = frame.assign(_k=key).sort_values("_k", ascending=ascending, na_position="last", kind="stable").drop(columns="_k")
    matched = len(frame)
    pages = max(1, -(-matched // size))
    page = min(max(page, 0), pages - 1)
    rows = frame.iloc[page * size:(page + 1) * size]
    return {"rows": rows.astype(object).where(rows.notna(), None).to_dict("records"), "total": total, "matched": matched, "page": page,
            "pages": pages, "first": page * size + 1 if matched else 0, "last": min((page + 1) * size, matched), "q": q,
            "sort": sort if sort in frame.columns else "", "ascending": ascending}


def sort_choice(sort: str, cur_sort: str, cur_dir: str) -> tuple[str, bool]:
    """(column, ascending) after a click: a header clicked again reverses the current sort, a new header starts ascending, no click keeps it."""
    if not sort:
        return cur_sort, cur_dir != "desc"
    return sort, (cur_dir == "desc") if sort == cur_sort else True
