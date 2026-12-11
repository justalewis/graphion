"""Generate a Graphion template bundle from a TemplateSpec + a starter.

Phase 0 of the "new-layout dialogue" workstream (Tier 2): the Generator
takes a YAML spec and a named starter directory under starter-templates/
and emits a concrete template bundle at the destination path. The output
is a plain `article.typ` / `article.css` / Lua / CSL set of files, hand-
editable like any journal template — the spec YAML is NOT re-read at
render time. It is copied alongside as `template-spec.yaml` so a later
re-extraction can diff against it.

Design points worth preserving:

  * **Seed, not source of truth.** The Generator runs once per journal
    (per sample design); from then on the produced files are the
    authoritative version. Re-running the Generator on the same journal
    writes to a side directory rather than overwriting, so a human can
    diff and merge.
  * **Jinja for the files that vary, copy for the files that don't.**
    A file with a `.jinja` suffix is rendered through Jinja with `spec`
    bound to the spec dict; the output path strips the suffix. Every
    other file is copied verbatim. Pandoc's own `.j2` files (which use
    `$...$` not `{{ ... }}`) therefore pass through untouched.
  * **No starter-side logic beyond substitution.** The Jinja templates
    stay as close to the original Typst/CSS as possible — the
    parameterisation touches only the values the spec cares about and
    leaves every structural decision (show rules, state machinery,
    conditional blocks on YAML variables) in the starter.

Command-line entry point lets you dry-run from a shell:

    python template_generator.py starter-templates/_examples/lics-matching.yaml \
        /tmp/lics-generated/

The programmatic entry point is `generate(spec_path, dest_dir, starter_root=None)`.
"""
from __future__ import annotations

import argparse
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


REPO_ROOT = Path(__file__).resolve().parent
STARTER_ROOT = REPO_ROOT / "starter-templates"

# Files under the starter directory that are managed by the Generator itself
# (examples, docs). Not copied to the output bundle.
_STARTER_META_PREFIXES = ("_",)


class GeneratorError(Exception):
    """Raised for user-facing problems — a bad spec, a missing starter, a
    Jinja compile error. The CLI catches this and prints the message
    cleanly; library callers get a typed exception."""


@dataclass
class GenerateResult:
    """What the Generator did.

    `dest_dir` is where the bundle landed.
    `rendered` is the list of files that Jinja processed.
    `copied` is the list of files copied verbatim.
    `spec_path_in_bundle` is where the spec YAML was written beside the
    bundle for reference; `None` if the caller opted out.
    """
    dest_dir: Path
    rendered: List[Path]
    copied: List[Path]
    spec_path_in_bundle: Optional[Path]


def _load_spec(spec_path: Path) -> Dict[str, Any]:
    if not spec_path.exists():
        raise GeneratorError(f"Spec file not found: {spec_path}")
    try:
        with spec_path.open(encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except yaml.YAMLError as exc:
        raise GeneratorError(f"Spec YAML is invalid: {exc}") from exc
    if not isinstance(data, dict):
        raise GeneratorError(f"Spec must be a mapping; got {type(data).__name__}")
    for required in ("spec_version", "starter"):
        if required not in data:
            raise GeneratorError(f"Spec is missing required field: {required!r}")
    return data


def _resolve_starter_dir(starter_name: str, starter_root: Optional[Path] = None) -> Path:
    root = starter_root or STARTER_ROOT
    candidate = root / starter_name
    if not candidate.is_dir():
        raise GeneratorError(
            f"Starter {starter_name!r} not found under {root}. "
            f"Available: {sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith(_STARTER_META_PREFIXES))}"
        )
    return candidate


def _jinja_env(starter_dir: Path):
    # Imported lazily so the module imports clean in environments without
    # Jinja (e.g. a stripped-down test container).
    import jinja2
    return jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(starter_dir)),
        # keep_trailing_newline so Pandoc's `$body$` doesn't end up on the
        # same visible line as the preceding render. Typst is whitespace-
        # tolerant but a visible gap between generated-prologue and body
        # content helps a human reading the output file afterwards.
        keep_trailing_newline=True,
        # autoescape off: this is Typst / CSS / Lua output, not HTML. A
        # raw `<` in a value is a `<` in Typst, not HTML to escape.
        autoescape=False,
        # StrictUndefined so a typo in the spec fails loudly at generation
        # time rather than emitting an empty string into the Typst file.
        undefined=jinja2.StrictUndefined,
    )


def _iter_starter_files(starter_dir: Path):
    """Yield every file under the starter, excluding the manager-side files."""
    for p in sorted(starter_dir.rglob("*")):
        if not p.is_file():
            continue
        rel_parts = p.relative_to(starter_dir).parts
        if any(part.startswith(_STARTER_META_PREFIXES) for part in rel_parts):
            continue
        yield p


def _output_rel_path(rel: Path) -> Path:
    """`article.typ.jinja` → `article.typ`; anything else returns unchanged.
    The `.jinja` suffix is the marker that says "Jinja this file"; every
    other suffix (including `.j2`, Pandoc's own) is literal."""
    if rel.suffix == ".jinja":
        return rel.with_suffix("")
    return rel


def generate(
    spec_path: Path,
    dest_dir: Path,
    starter_root: Optional[Path] = None,
    keep_spec_beside_bundle: bool = True,
    overwrite: bool = False,
) -> GenerateResult:
    """Render the bundle described by `spec_path` into `dest_dir`.

    If `dest_dir` already exists and has files in it, `overwrite=False`
    (the default) raises rather than clobber. Pass `overwrite=True` to
    replace — useful for the test harness, not for day-to-day use.
    """
    spec_path = Path(spec_path).resolve()
    dest_dir = Path(dest_dir).resolve()

    spec = _load_spec(spec_path)
    starter_dir = _resolve_starter_dir(spec["starter"], starter_root)

    if dest_dir.exists() and any(dest_dir.iterdir()):
        if not overwrite:
            raise GeneratorError(
                f"Destination {dest_dir} already has files. Pass overwrite=True "
                f"or remove the directory first."
            )
    dest_dir.mkdir(parents=True, exist_ok=True)

    env = _jinja_env(starter_dir)

    rendered: List[Path] = []
    copied: List[Path] = []
    for src in _iter_starter_files(starter_dir):
        rel = src.relative_to(starter_dir)
        out_rel = _output_rel_path(rel)
        out_abs = dest_dir / out_rel
        out_abs.parent.mkdir(parents=True, exist_ok=True)

        if rel.suffix == ".jinja":
            template = env.get_template(str(rel).replace("\\", "/"))
            text = template.render(
                spec=spec,
                spec_source=str(spec_path.name),
            )
            out_abs.write_text(text, encoding="utf-8")
            rendered.append(out_rel)
        else:
            shutil.copy2(src, out_abs)
            copied.append(out_rel)

    spec_path_in_bundle: Optional[Path] = None
    if keep_spec_beside_bundle:
        spec_path_in_bundle = dest_dir / "template-spec.yaml"
        shutil.copy2(spec_path, spec_path_in_bundle)

    return GenerateResult(
        dest_dir=dest_dir,
        rendered=rendered,
        copied=copied,
        spec_path_in_bundle=spec_path_in_bundle,
    )


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Render a Graphion template bundle from a TemplateSpec YAML.",
    )
    parser.add_argument("spec", type=Path, help="Path to the TemplateSpec YAML file.")
    parser.add_argument("dest", type=Path, help="Destination directory for the bundle.")
    parser.add_argument(
        "--overwrite", action="store_true",
        help="Overwrite the destination directory if it already has files.",
    )
    parser.add_argument(
        "--starter-root", type=Path, default=None,
        help="Override the starter-templates root (default: the directory beside this script).",
    )
    args = parser.parse_args(argv)

    try:
        result = generate(
            args.spec, args.dest,
            starter_root=args.starter_root,
            overwrite=args.overwrite,
        )
    except GeneratorError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote bundle to {result.dest_dir}")
    print(f"  rendered: {len(result.rendered)}")
    for p in result.rendered:
        print(f"    {p}")
    print(f"  copied:   {len(result.copied)}")
    for p in result.copied:
        print(f"    {p}")
    if result.spec_path_in_bundle:
        print(f"  spec saved beside bundle at {result.spec_path_in_bundle.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
