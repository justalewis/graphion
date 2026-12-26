"""WACC/Writing Spaces Title II compliance audit.

Walks every article under content/journals/writing-spaces, runs the
full lint pass + figure accounting + WCAG criterion assessment, and
writes a gap report to wacc-handoff/TITLE_II_AUDIT_2026-12-23.md.

Runs from the Graphion repo root; no external dependencies beyond
what Graphion already ships.
"""
from __future__ import annotations

import collections
import os
import sys
import time
from pathlib import Path

GRAPHION = Path(r"C:/Users/Justin/Desktop/GitHub/graphion")
os.chdir(GRAPHION)
sys.path.insert(0, str(GRAPHION))

import acr
import describe
import lint as lint_mod


JOURNAL_ROOT = GRAPHION / "content" / "journals" / "writing-spaces"
TEMPLATE_DIR = JOURNAL_ROOT / "template"
REPORT_PATH = GRAPHION / "wacc-handoff" / "TITLE_II_AUDIT_2026-12-23.md"


def discover(root: Path):
    """Build article rows for every article.md under `root`,
    grouping by issue directory."""
    rows = []
    for idx, article_md in enumerate(sorted(root.rglob("article.md")), 1):
        article_dir = article_md.parent
        parts = article_md.relative_to(root).parts
        # Expected shape: issues/<issue>/articles/<slug>/article.md
        issue_label = parts[1] if len(parts) >= 2 else ""
        slug = article_dir.name
        rows.append({
            "id": idx,
            "slug": slug,
            "title": slug,
            "project_path": str(article_dir),
            "issue_id": issue_label,
            "issue_label": issue_label,
        })
    return rows


def run_lint_corpus(rows):
    """Run every lint check against every article. Returns:
      - per_check: {check_name: {'pass': n, 'warn': n, 'fail': n, 'units': {...}}}
      - per_article_fail_count: {article_id: int}
      - crashes: [article_slug, ...]
    """
    per_check = collections.defaultdict(
        lambda: {"pass": 0, "warn": 0, "fail": 0, "units": collections.Counter()}
    )
    per_article_fails = {}
    crashes = []
    for row in rows:
        try:
            results = lint_mod.run(row)
        except Exception as exc:
            crashes.append(f"{row['slug']}: {type(exc).__name__}: {exc}")
            continue
        fails_here = 0
        for r in results:
            bucket = per_check[r.name]
            bucket[r.level] = bucket.get(r.level, 0) + 1
            for k, v in (r.units or {}).items():
                if isinstance(v, int):
                    bucket["units"][k] += v
            if r.level == "fail":
                fails_here += 1
        per_article_fails[row["id"]] = fails_here
    return per_check, per_article_fails, crashes


def figure_accounting(rows):
    """Walk the corpus for figures; count by state + proposal flag."""
    queue = describe.build(rows)
    by_state = collections.Counter()
    proposed_count = 0
    of_text_count = 0
    exists_count = 0
    for f in queue.items:
        by_state[f.state] += 1
        if f.has_proposal:
            proposed_count += 1
        if f.of_text:
            of_text_count += 1
        if f.exists:
            exists_count += 1
    return {
        "total": len(queue.items),
        "by_state": dict(by_state),
        "proposed": proposed_count,
        "of_text": of_text_count,
        "exists": exists_count,
        "groups": len(queue.groups),
    }


def criterion_status(crit, per_check, content):
    """Infer a compliance status for one WCAG criterion from the
    aggregated lint output.

    Returns one of: "Supports", "Partially Supports", "Does Not",
    "Not Evaluated", "Not Applicable", with a reason string.
    """
    # N/A when a criterion needs a feature the corpus doesn't carry.
    if crit.needs:
        present = content.has(crit.needs)
        if present is None:
            return ("Not Applicable",
                    f"No article has {crit.needs.lower()} content.")
    if not crit.basis:
        return ("Not Evaluated", "No machine check bears on this criterion.")

    # For each lint-based basis, roll up.
    lint_bases = [name for kind, name in crit.basis if kind == "lint"]
    has_pdfua = any(kind == "pdfua" for kind, _ in crit.basis)
    has_verapdf = any(kind == "verapdf" for kind, _ in crit.basis)
    has_pa11y = any(kind == "pa11y" for kind, _ in crit.basis)
    has_reflow = any(kind == "reflow" for kind, _ in crit.basis)

    # Sum lint results across the named checks.
    checks_evaluated = 0
    checks_passed = 0
    checks_failed = 0
    unit_summary = []
    for name in lint_bases:
        if name not in per_check:
            continue
        b = per_check[name]
        checks_evaluated += 1
        if b["fail"] == 0 and b["warn"] == 0:
            checks_passed += 1
        else:
            checks_failed += 1
        for k, v in b["units"].items():
            unit_summary.append(f"{k}={v}")

    # External validators (verapdf / pa11y / pdfua) can't be run in
    # this audit — their records live in Graphion's register DB and
    # require the binaries installed + the files built. Report as
    # "Not Evaluated" so the honest zero is visible.
    external_bits = []
    if has_pdfua:
        external_bits.append("pdfua")
    if has_verapdf:
        external_bits.append("verapdf")
    if has_pa11y:
        external_bits.append("pa11y")
    if has_reflow:
        external_bits.append("reflow")

    if checks_evaluated == 0 and external_bits:
        return ("Not Evaluated",
                f"Depends on external validator(s): {', '.join(external_bits)}. "
                f"Run against built galleys to settle.")

    if checks_failed > 0:
        reason = ("; ".join(unit_summary)) or "lint found issues"
        if external_bits:
            reason += f" (also depends on {', '.join(external_bits)})"
        return ("Does Not Support", reason)

    if external_bits:
        return ("Partially Supports",
                f"Lint checks pass; external validators ({', '.join(external_bits)}) "
                f"not run in this audit.")

    return ("Supports",
            "; ".join(unit_summary) or "all lint checks pass")


def main():
    t0 = time.time()
    rows = discover(JOURNAL_ROOT)
    print(f"Discovered {len(rows)} articles.", file=sys.stderr)

    per_issue = collections.Counter(r["issue_label"] for r in rows)

    per_check, per_article_fails, crashes = run_lint_corpus(rows)
    print(f"Lint complete. {len(per_check)} checks seen; "
          f"{len(crashes)} article crashes.", file=sys.stderr)

    figs = figure_accounting(rows)
    print(f"Figures: {figs['total']} total "
          f"({figs['by_state']})", file=sys.stderr)

    content = acr.survey(rows)

    # WCAG 2.1 A+AA criterion matrix.
    matrix = []
    for crit in acr.CRITERIA:
        status, reason = criterion_status(crit, per_check, content)
        matrix.append({
            "number": crit.number,
            "name": crit.name,
            "level": crit.level,
            "status": status,
            "reason": reason,
            "basis": ", ".join(f"{k}:{n}" for k, n in crit.basis) or "—",
        })

    # Write the report.
    lines = []
    lines.append("# Writing Spaces — Title II compliance audit")
    lines.append("")
    lines.append(f"**Date:** 2026-12-23  ")
    lines.append(f"**Corpus:** `content/journals/writing-spaces`  ")
    lines.append(f"**Articles:** {len(rows)} across {len(per_issue)} volumes  ")
    lines.append(f"**Figures:** {figs['total']}  ")
    lines.append(f"**Lint crashes:** {len(crashes)}  ")
    lines.append(f"**Audit runtime:** {time.time() - t0:.1f}s  ")
    lines.append("")
    lines.append("## Per-volume article counts")
    lines.append("")
    lines.append("| Volume | Articles |")
    lines.append("|---|---:|")
    for vol, n in sorted(per_issue.items()):
        lines.append(f"| {vol} | {n} |")
    lines.append("")
    lines.append("## Figures by state")
    lines.append("")
    lines.append("| State | Count |")
    lines.append("|---|---:|")
    for state, n in sorted(figs["by_state"].items()):
        lines.append(f"| {state} | {n} |")
    lines.append(f"| **total** | **{figs['total']}** |")
    lines.append(f"| of-text (fail 1.4.5) | {figs['of_text']} |")
    lines.append(f"| has proposal pending review | {figs['proposed']} |")
    lines.append(f"| source image exists on disk | {figs['exists']} |")
    lines.append("")
    lines.append("## Lint-check roll-up across the corpus")
    lines.append("")
    lines.append("| Check | Pass | Warn | Fail | Units |")
    lines.append("|---|---:|---:|---:|---|")
    for name in sorted(per_check.keys()):
        b = per_check[name]
        unit_str = "; ".join(f"{k}={v}" for k, v in sorted(b["units"].items())
                              if v > 0)
        lines.append(f"| {name} | {b['pass']} | {b['warn']} | {b['fail']} | "
                     f"{unit_str} |")
    lines.append("")
    lines.append("## WCAG 2.1 A+AA gap matrix")
    lines.append("")
    status_order = {"Does Not Support": 0, "Partially Supports": 1,
                    "Not Evaluated": 2, "Supports": 3, "Not Applicable": 4}
    matrix.sort(key=lambda r: (status_order[r["status"]], r["number"]))
    lines.append("| # | Name | Level | Status | Basis | Reason |")
    lines.append("|---|---|---|---|---|---|")
    for m in matrix:
        lines.append(f"| {m['number']} | {m['name']} | {m['level']} | "
                     f"**{m['status']}** | {m['basis']} | {m['reason']} |")
    lines.append("")
    lines.append("## Corpus content survey (what's actually in the articles)")
    lines.append("")
    lines.append(f"- Articles with media: "
                 f"{content.media if hasattr(content, 'media') else 'n/a'}")
    lines.append(f"- Articles with forms: "
                 f"{content.forms if hasattr(content, 'forms') else 'n/a'}")
    lines.append(f"- Articles with scripts: "
                 f"{content.scripts if hasattr(content, 'scripts') else 'n/a'}")
    lines.append(f"- Articles total: "
                 f"{content.articles if hasattr(content, 'articles') else 'n/a'}")
    lines.append(f"- Articles read: "
                 f"{content.read if hasattr(content, 'read') else 'n/a'}")
    lines.append("")
    if crashes:
        lines.append("## Lint crashes")
        lines.append("")
        for c in crashes[:50]:
            lines.append(f"- {c}")
        if len(crashes) > 50:
            lines.append(f"- ... and {len(crashes) - 50} more")
        lines.append("")

    REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Wrote {REPORT_PATH}", file=sys.stderr)


if __name__ == "__main__":
    main()
