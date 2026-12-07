"""A self-contained HTML report that opens offline.

Every number is printed from the report data; nothing is computed or reworded here. Text an
assistant or a person wrote (``--notes``) goes in its own labelled box, escaped, so a reader can
tell measured numbers from commentary.
"""

from __future__ import annotations

import json
from dataclasses import asdict
from html import escape
from typing import Any

from libra.compare import Report
from libra.report import HOME, UNVERIFIED, lines

STYLE = """
:root{--bg:#fbfaf7;--fg:#1d1d1b;--muted:#6b6a65;--line:#e4e1d8;--card:#fff;--bad:#b42318;
--good:#067647;--accent:#3e4ba8;color-scheme:light dark}
@media (prefers-color-scheme:dark){:root{--bg:#141413;--fg:#ecebe6;--muted:#a3a29b;
--line:#2e2d2a;--card:#1d1c1a;--bad:#f97066;--good:#47cd89;--accent:#9ea8ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
main{max-width:920px;margin:0 auto;padding:32px 16px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:16px;margin:32px 0 8px}
.meta{color:var(--muted);font-size:13px}.meta code{font-size:12px}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:12px;margin:20px 0}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card b{display:block;font-size:20px;font-variant-numeric:tabular-nums}
.card span{color:var(--muted);font-size:12px}.bad b{color:var(--bad)}.good b{color:var(--good)}
table{width:100%;border-collapse:collapse;background:var(--card);border:1px solid var(--line);
border-radius:10px;overflow:hidden;font-variant-numeric:tabular-nums}
td,th{padding:7px 12px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
th{font-size:12px;color:var(--muted);font-weight:600}tr:last-child td{border-bottom:0}
td.cause{color:var(--accent);font-size:13px;padding-top:0}
.notes{background:var(--card);border:1px dashed var(--muted);border-radius:10px;padding:12px 14px;
white-space:pre-wrap}.notes small{display:block;color:var(--muted);margin-bottom:6px}
.wrap{overflow-x:auto}footer{color:var(--muted);font-size:12px;margin-top:32px}
"""


def _card(label: str, value: str, tone: str = "") -> str:
    return f'<div class="card {tone}"><b>{escape(value)}</b><span>{escape(label)}</span></div>'


def _cards(report: Report) -> str:
    m = report.metrics()
    cards = [_card("rows before -> after", f"{report.before.rows:,} -> {report.after.rows:,}")]
    if report.key:
        dup = int(m["dup_keys"])
        tone = "bad" if dup > m["dup_keys_before"] else ""
        cards.append(_card("duplicate keys after", f"{dup:,}", tone))
    if report.changes is not None:
        cards.append(_card("rows with changed values", f"{report.changes['changed_rows']:,}"))
    if report.contract is not None:
        old, new = report.contract["before"], report.contract["after"]
        tone = "bad" if report.contract["broken"] else "good"
        cards.append(_card("contract grade", f"{old['grade']} -> {new['grade']}", tone))
    return f'<div class="cards">{"".join(cards)}</div>'


def _summary_table(report: Report) -> str:
    rows: list[str] = []
    for label, value in lines(report):
        if not label.strip() and value.startswith("<- "):
            rows.append(f'<tr><td></td><td class="cause">{escape(value)}</td></tr>')
        else:
            rows.append(f"<tr><td>{escape(label.strip())}</td><td>{escape(value)}</td></tr>")
    return f'<div class="wrap"><table>{"".join(rows)}</table></div>'


def _num(value: Any) -> str:
    if value is None:
        return "-"
    if isinstance(value, float) and not value.is_integer():
        return f"{value:,.2f}"
    return f"{int(value):,}" if isinstance(value, int | float) else escape(str(value))


def _columns_table(report: Report) -> str:
    names = list(dict.fromkeys([*report.before.columns, *report.after.columns]))
    head = (
        "<tr><th>column</th><th>type</th><th>empty</th><th>distinct (approx)</th>"
        "<th>total</th><th>changed</th></tr>"
    )
    changed = (report.changes or {}).get("columns", {})
    body: list[str] = []
    for name in names:
        b, a = report.before.columns.get(name, {}), report.after.columns.get(name, {})

        def pair(field: str, b: dict[str, Any] = b, a: dict[str, Any] = a) -> str:
            return f"{_num(b.get(field))} -> {_num(a.get(field))}"

        body.append(
            f"<tr><td>{escape(name)}</td><td>{escape(str(a.get('type', b.get('type', ''))))}</td>"
            f"<td>{pair('nulls')}</td><td>{pair('distinct_approx')}</td><td>{pair('sum')}</td>"
            f"<td>{_num(changed.get(name))}</td></tr>"
        )
    return f'<div class="wrap"><table>{head}{"".join(body)}</table></div>'


def _contract_table(report: Report) -> str:
    if report.contract is None:
        return ""
    head = "<tr><th>column</th><th>rule</th><th>violating before</th><th>after</th></tr>"
    body = "".join(
        f"<tr><td>{escape(r['column'])}</td><td>{escape(r['rule'])}</td>"
        f"<td>{_num(r['before'])}</td><td>{_num(r['after'])}</td></tr>"
        for r in report.contract["rules"]
    )
    title = escape(report.contract["name"])
    return f'<h2>Contract: {title}</h2><div class="wrap"><table>{head}{body}</table></div>'


def render(report: Report, failures: list[str], notes: str | None = None) -> str:
    engine = escape(report.engine) + ("" if report.verified else f" ({escape(UNVERIFIED)})")
    failed = (
        "<h2>Failed conditions</h2><ul>"
        + "".join(f"<li><code>{escape(f)}</code></li>" for f in failures)
        + "</ul>"
        if failures
        else ""
    )
    note_box = (
        '<h2>Notes</h2><div class="notes"><small>Written by a person or an assistant, '
        "not measured.</small>" + escape(notes) + "</div>"
        if notes
        else ""
    )
    causes = (
        f"<p class='meta'>Links marked likely are {escape(report.likely_causes['note'])}.</p>"
        if report.likely_causes is not None
        else ""
    )
    data = json.dumps(asdict(report), ensure_ascii=False, default=str).replace("</", "<\\/")
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>libra diff</title><style>{STYLE}</style></head>
<body><main>
<h1>How the result changed</h1>
<p class="meta">before <code>{escape(report.before_label)}</code> · after
<code>{escape(report.after_label)}</code> · engine {engine}</p>
{_cards(report)}{failed}
<h2>Summary</h2>{_summary_table(report)}{causes}
<h2>Columns</h2>{_columns_table(report)}
{_contract_table(report)}{note_box}
<footer>Generated by <a href="{HOME}">de-libra</a>.
Only aggregates were read from the warehouse; no rows.</footer>
<script type="application/json" id="libra-report">{data}</script>
</main></body></html>
"""
