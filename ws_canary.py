"""The canary set: record, fit and audit only the Writing Spaces chapters
`canary.yaml` names, one for each feature that has broken a run before, and
compare the audit with the last canary run's.

A corpus run takes twenty-odd minutes; these take a few. Run them first:
a change that breaks a held table, a hung list item or a drop cap shows here,
by name, before it costs a corpus run to find.

    python ws_canary.py --originals-root "<folder holding writingspacesN>" --out <dir>
    python ws_canary.py ... --audit-only        # the galleys as they stand

Each run keeps the last one's report as `previous.json` beside its own and
lists what changed (fidelity_audit.compare_reports). It exits 1 when a
canary is flagged (a new critical finding, two page starts lost, a fit that
stopped on an error, tags that changed) or a step failed, so a script can
stop there.

The pipeline is the one a corpus run uses, chapter by chapter: line_lock,
render, table_lock (it reads the rendered Typst), layout_fit. It needs the
same environment: Pandoc, Typst's font paths.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent
ISSUES = ROOT / "content" / "journals" / "writing-spaces" / "issues"
CANARY = ROOT / "content" / "journals" / "writing-spaces" / "canary.yaml"


def load(path: Path = CANARY) -> list:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or []


def issue_dir(volume: int) -> Path:
    return next(ISSUES.glob(f"v{volume}-n1-*"))


def check(canaries: list) -> list:
    """Problems with the list itself: a chapter that is not there, or a name
    the lock scripts' --only (a substring match) would also find in another
    chapter of its issue."""
    out = []
    for c in canaries:
        try:
            issue = issue_dir(c["volume"])
        except StopIteration:
            out.append(f"no volume {c['volume']}")
            continue
        names = [a.name for a in (issue / "articles").iterdir() if (a / "article.md").exists()]
        if c["chapter"] not in names:
            out.append(f"v{c['volume']}: no chapter {c['chapter']}")
        elif sum(c["chapter"] in n for n in names) > 1:
            out.append(f"v{c['volume']}: {c['chapter']} names more than one chapter")
    return out


def _run(cmd: list, log) -> bool:
    p = subprocess.run([str(x) for x in cmd], cwd=ROOT, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    log(" ".join(str(x) for x in cmd[1:3]) + f" ... exit {p.returncode}")
    for line in (p.stdout + p.stderr).strip().splitlines()[-3:]:
        log("    " + line)
    return p.returncode == 0


def _render(article: Path) -> None:
    import conversion
    conversion.render_pdf(article, "writing-spaces")
    if (article / "teacher-resources.pdf").exists() or conversion.read_article_metadata(article)[0].get("teacher-resources"):
        conversion.render_pdf(article, "writing-spaces", part="teacher")


def lock(volume: int, chapters: list, originals: Path, workers: int, log=print) -> list:
    """Record, render, hold tables and fit one volume's canaries; the
    steps that failed."""
    issue, py, failed = issue_dir(volume), sys.executable, []
    for ch in chapters:
        if not _run([py, "line_lock.py", issue, "--originals", originals, "--only", ch], log):
            failed.append(f"line_lock {ch}")
    for ch in chapters:
        try:
            _render(issue / "articles" / ch)
        except Exception as exc:
            failed.append(f"render {ch}: {str(exc).splitlines()[0][:200] if str(exc) else exc!r}")
            log(f"render {ch} failed: {exc!s:.300}")
    only = ",".join(chapters)
    if not _run([py, "table_lock.py", issue, "--originals", originals, "--only", only], log):
        failed.append(f"table_lock v{volume}")
    if not _run([py, "layout_fit.py", issue, "--originals", originals, "--only", only,
                 "--rounds", "10", "--workers", str(workers)], log):
        failed.append(f"layout_fit v{volume}")
    return failed


def _audit_job(args):
    volume, chapter, feature, originals = args
    import fidelity_audit as fa
    try:
        got = fa.audit_article(issue_dir(volume) / "articles" / chapter, Path(originals))
    except Exception as exc:
        got = [{"name": chapter, "error": repr(exc), "critical": 0, "major": 0, "minor": 0, "findings": []}]
    for g in got:
        g["volume"], g["feature"] = volume, feature
    return got


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Lock, fit and audit the canary chapters.")
    ap.add_argument("--originals-root", type=Path, required=True, help="holds the writingspacesN folders")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--list", type=Path, default=CANARY)
    ap.add_argument("--audit-only", action="store_true", help="audit the galleys as they stand")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args(argv)
    sys.path.insert(0, str(ROOT))
    import fidelity_audit as fa

    canaries = load(args.list)
    problems = check(canaries)
    if problems:
        print("the canary list:", *problems, sep="\n  ")
        return 1
    t0 = time.time()
    failed = []
    if not args.audit_only:
        by_vol: dict = {}
        for c in canaries:
            by_vol.setdefault(c["volume"], []).append(c["chapter"])
        for vol, chapters in sorted(by_vol.items()):
            print(f"v{vol}: locking {', '.join(chapters)}", flush=True)
            failed += lock(vol, chapters, args.originals_root / f"writingspaces{vol}", args.workers)
        print(f"locked in {time.time() - t0:.0f}s", flush=True)
    jobs = [(c["volume"], c["chapter"], c.get("feature", ""), str(args.originals_root / f"writingspaces{c['volume']}"))
            for c in canaries]
    results = []
    with ProcessPoolExecutor(max(1, args.workers)) as ex:
        for got in ex.map(_audit_job, jobs):
            results.extend(got)
    args.out.mkdir(parents=True, exist_ok=True)
    prev_path = args.out / "report.json"
    cmp = None
    if prev_path.exists():
        shutil.copyfile(prev_path, args.out / "previous.json")
        cmp = fa.compare_reports(json.loads(prev_path.read_text(encoding="utf-8")), results)
    report = fa.write_report(results, args.out, cmp=cmp)

    print(f"\n{'canary':58s} {'crit':>4s} {'maj':>4s}  starts")
    for g in results:
        ps = g.get("page_starts") or ["?", "?"]
        print(f"{('v' + str(g['volume']) + ' ' + g['name'])[:58]:58s} {g['critical']:4d} {g['major']:4d}  "
              f"{ps[0]}/{ps[1]}  {g.get('feature', '') if '(teacher' not in g['name'] else ''}")
    flagged = cmp["flagged"] if cmp else []
    if cmp:
        print("\nsince the last canary run: " + "; ".join(
            f"{k.replace('_', ' ')} {a} -> {b}" for k, (a, b) in cmp["totals"].items()))
    for r in flagged:
        print(f"  FLAG v{r['volume']} {r['name']}: {'; '.join(r['flags'])}")
    fit_errors = [g for g in results if (g.get("fit") or {}).get("error")]
    for g in fit_errors:
        print(f"  FIT ERROR v{g['volume']} {g['name']}: {g['fit']['error']}")
    for f in failed:
        print(f"  FAILED {f}")
    print(f"{report}  ({time.time() - t0:.0f}s)")
    return 1 if flagged or fit_errors or failed else 0


if __name__ == "__main__":
    sys.exit(main())
