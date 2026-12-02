"""Markdown report: grade -> dimensions -> what to fix."""

from __future__ import annotations

from typing import Final, Literal

from censor.model import AuditReport, Status

Lang = Literal["en", "ko"]
_LABELS: Final[dict[Lang, dict[str, str]]] = {
    "en": {
        "grade": "Grade",
        "score": "score",
        "capped": "capped at C by a failed blocker",
        "dimension": "Dimension",
        "dim_score": "Score (0-10)",
        "fix_heading": "To fix",
        "nothing": "Nothing to fix.",
        "none": "no grade: no check applied",
        "scale_heading": "Scale and sample",
        "sample_note": "Sampled: a key with no duplicate in the sample is not proven unique.",
        "egress_heading": "What can leave (information)",
        "security.sensitive_columns": "Sensitive columns",
        "security.dispatch": "Allowed external dispatch (Pilum)",
    },
    "ko": {
        "grade": "등급",
        "score": "점수",
        "capped": "차단 체크 실패로 C 상한 적용",
        "dimension": "차원",
        "dim_score": "점수 (0-10)",
        "fix_heading": "고칠 항목",
        "nothing": "고칠 항목이 없습니다.",
        "none": "등급 없음: 적용된 체크가 없음",
        "scale_heading": "규모와 표본",
        "sample_note": "표본 평가: 표본에 중복이 없다고 전체 키가 유일하다는 뜻은 아닙니다.",
        "egress_heading": "밖으로 나갈 수 있는 것 (정보)",
        "security.sensitive_columns": "민감 컬럼",
        "security.dispatch": "허용된 외부 전송 (Pilum)",
    },
}
_ORDER: Final = {Status.FAIL: 0, Status.ERROR: 1, Status.WARN: 2}
# Information items (status na) listed in their own section; ids are `<kind>:<subject>`.
_EGRESS_INFO: Final = ("security.sensitive_columns", "security.dispatch")


def _egress_lines(report: AuditReport, t: dict[str, str]) -> list[str]:
    items = [
        c for c in report.checks if c.status == Status.NA and c.id.partition(":")[0] in _EGRESS_INFO
    ]
    if not items:
        return []
    lines = ["", f"## {t['egress_heading']}", ""]
    for c in items:
        kind, _, subject = c.id.partition(":")
        lines.append(f"- {t[kind]} `{subject or c.subject}` — {c.evidence}")
    return lines


def _narrowing(report: AuditReport) -> list[tuple[str, str]]:
    pairs = (("sample", report.sample), ("since", report.since))
    return [(name, value) for name, value in pairs if value]


def render_markdown(report: AuditReport, lang: Lang = "en") -> str:
    t = _LABELS[lang]
    lines = [
        f"# Censor report — {report.run_id}",
        "",
        f"`{report.target}` · tier {report.tier}",
        "",
    ]
    narrowed = [f"{name}: {value}" for name, value in _narrowing(report)]
    if narrowed:
        lines += [" · ".join(narrowed), ""]
    if report.grade is None or report.score is None:
        lines.append(t["none"])
    else:
        capped = f" ({t['capped']})" if report.capped_by_blocker else ""
        lines.append(f"**{t['grade']} {report.grade}** · {t['score']} {report.score:.1f}{capped}")
    lines += ["", f"| {t['dimension']} | {t['dim_score']} |", "|---|---|"]
    for d in report.dimensions:
        lines.append(f"| {d.dimension.value} | {'n/a' if d.score is None else f'{d.score:.1f}'} |")
    todo = sorted(
        (c for c in report.checks if c.status in _ORDER),
        key=lambda c: (_ORDER[c.status], -c.weight, c.id),
    )
    lines += ["", f"## {t['fix_heading']}", ""]
    if not todo:
        lines.append(t["nothing"])
    for c in todo:
        blocker = " · blocker" if c.blocker else ""
        lines.append(f"- **{c.status.value}**{blocker} `{c.id}` — {c.evidence}")
        if c.fix:
            lines.append(f"  - {c.fix}")
    lines += _egress_lines(report, t)
    if narrowed or report.notices:
        lines += ["", f"## {t['scale_heading']}", ""]
        lines += [f"- {entry}" for entry in narrowed]
        if report.sample:
            lines.append(f"- {t['sample_note']}")
        for notice in report.notices:
            lines += ["", "```text", notice, "```"]
    return "\n".join(lines) + "\n"
