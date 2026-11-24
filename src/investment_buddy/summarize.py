"""Write data/endpoints_summary.md from the captures: endpoints and JSON structure, never values.

Run: uv run python -m investment_buddy.summarize
"""

import json
from collections import defaultdict
from urllib.parse import parse_qsl, urlsplit

from investment_buddy import captures, config


def main() -> None:
    groups: dict = defaultdict(
        lambda: {"count": 0, "statuses": set(), "params": set(), "shapes": [], "bodies": [], "redacted": False}
    )
    for day in captures.list_days():
        for e in captures.read_index(day):
            g = groups[(e["host"], e["method"], e["path"])]
            g["count"] += 1
            g["statuses"].add(e["status"])
            g["params"] |= {k for k, _ in parse_qsl(urlsplit(e["url"]).query, keep_blank_values=True)}
            g["redacted"] |= e["redacted"]
            if e["file"]:
                text = (captures.SNAPSHOTS_DIR / day / e["file"]).read_text(encoding="utf-8")
                g["shapes"].append(captures.structure(json.loads(text)))
            if e.get("request_body"):
                try:
                    g["bodies"].append(captures.structure(json.loads(e["request_body"])))
                except json.JSONDecodeError:
                    g["bodies"].append("non-JSON body")

    lines = ["# Endpoints summary (keys and types only, generated)", ""]
    for (host, method, path), g in sorted(groups.items()):
        lines.append(f"## {method} {host}{path}")
        lines.append(f"- calls: {g['count']}, statuses: {sorted(g['statuses'])}")
        if g["params"]:
            lines.append(f"- query params (names only): {sorted(g['params'])}")
        if g["redacted"]:
            lines.append("- bodies redacted (auth-looking URL)")
        if g["bodies"]:
            lines += ["- request body structure:", "```json", json.dumps(captures._merge(g["bodies"]), indent=1), "```"]
        if g["shapes"]:
            lines += ["- response structure:", "```json", json.dumps(captures._merge(g["shapes"]), indent=1), "```"]
        lines.append("")

    out = config.get().path("endpoints_summary")
    out.write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(groups)} endpoints written to {out}")


if __name__ == "__main__":
    main()
