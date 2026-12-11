"""Server-side state + helpers for the "start a new layout from an IDML"
dialogue (Tier 2 Phase 1B).

The dialogue is a four-step wizard: upload → review → preview → save.
Each step mutates files under a per-session staging directory keyed by a
short random token:

    content/_idml_staging/<token>/
        source.idml          original uploaded IDML (bytes)
        reference.pdf        optional user-provided PDF (side-by-side ref)
        draft-spec.yaml      the TemplateSpec the user is editing
        name.txt             draft journal / layout name
        bundle/              output of template_generator against the spec
        canary/              working dir for preview renders
            article.md       copy of canary-article/article.md
            article.pdf      produced render, served as the preview

A staging dir is cheap (a few KB of YAML plus a tens-of-MB IDML upload
plus a one-off PDF), so there's no background cleanup here. The
expectation is: `save` promotes a staging dir into a real journal
template bundle; abandoned sessions sit until someone manually sweeps.
A follow-up can add a cron-style cleanup if that becomes a nuisance.

Nothing in this module touches request state directly — the Flask
routes pass `app.config['CONTENT_DIR']` or similar through — so the
helpers are testable without a request context.
"""
from __future__ import annotations

import secrets
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Optional

import yaml


REPO_ROOT = Path(__file__).resolve().parent
CANARY_SRC = REPO_ROOT / "canary-article" / "article.md"


def _staging_root(content_dir: Path) -> Path:
    """`_idml_staging/` under the CONTENT_DIR. Prefixed with `_` so it
    sorts above the journals and so the journal picker's existing
    is-collection check never mistakes it for a real journal."""
    root = Path(content_dir) / "_idml_staging"
    root.mkdir(parents=True, exist_ok=True)
    return root


def new_token(content_dir: Path) -> str:
    """Mint a fresh short token and create its staging directory."""
    while True:
        t = secrets.token_urlsafe(8)
        if not (_staging_root(content_dir) / t).exists():
            break
    (_staging_root(content_dir) / t).mkdir()
    return t


def staging_dir(content_dir: Path, token: str) -> Path:
    """Return the staging dir for a token, verifying it exists. Raises
    FileNotFoundError on an unknown token — the route catches this as a
    404 so a stale link lands cleanly rather than 500ing."""
    d = _staging_root(content_dir) / token
    if not d.is_dir():
        raise FileNotFoundError(f"No staging dir for token {token!r}")
    # Belt-and-braces: a URL-smuggled "../.." should not escape the root.
    if _staging_root(content_dir).resolve() not in d.resolve().parents \
       and d.resolve() != (_staging_root(content_dir) / token).resolve():
        raise FileNotFoundError(f"Staging token {token!r} resolves outside the root")
    return d


def write_draft_spec(staging: Path, spec: Dict[str, Any]) -> None:
    (staging / "draft-spec.yaml").write_text(
        yaml.safe_dump(spec, allow_unicode=True, sort_keys=False, default_flow_style=False),
        encoding="utf-8",
    )


def read_draft_spec(staging: Path) -> Dict[str, Any]:
    text = (staging / "draft-spec.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("draft-spec.yaml must be a mapping")
    return data


def write_confidence(staging: Path, confidence: Dict[str, str]) -> None:
    """Persist the per-field confidence dict alongside the draft spec.

    Separate file because the confidence data isn't part of the spec —
    it guides the review UI and is discarded at save time."""
    (staging / "confidence.yaml").write_text(
        yaml.safe_dump(dict(confidence), allow_unicode=True, sort_keys=False,
                       default_flow_style=False),
        encoding="utf-8",
    )


def read_confidence(staging: Path) -> Dict[str, str]:
    """Load the confidence dict; return empty if absent (an older staging
    dir from before Phase 1B.5 or a hand-written spec with no extractor)."""
    p = staging / "confidence.yaml"
    if not p.exists():
        return {}
    data = yaml.safe_load(p.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items()}


def write_name(staging: Path, name: str) -> None:
    (staging / "name.txt").write_text(name.strip(), encoding="utf-8")


def read_name(staging: Path) -> str:
    p = staging / "name.txt"
    return p.read_text(encoding="utf-8").strip() if p.exists() else ""


# ---------- Preview rendering ----------

PREVIEW_SLUG_PREFIX = "_idml_preview_"
"""Journal slug used for preview renders. Not a real journal; the
render_pdf path accepts a template_dir_override so no scaffolding is
needed. Starts with `_` to stay clear of user journal slugs and to sort
above them in listings if it ever leaks there."""


@dataclass
class PreviewResult:
    pdf_path: Path
    log: str


def render_preview(staging: Path, template_dir_override: Path) -> PreviewResult:
    """Render the canary article against the staged bundle.

    Returns a PreviewResult with the path to the produced PDF. Raises
    on any render failure — the route catches and flashes the message
    so the user sees the Typst / Pandoc error inline rather than a
    bare 500.
    """
    # Lazy import so this module stays importable in test contexts that
    # don't have Pandoc / Typst available.
    import conversion

    canary_dir = staging / "canary"
    canary_dir.mkdir(exist_ok=True)
    (canary_dir / "assets").mkdir(exist_ok=True)
    shutil.copy2(CANARY_SRC, canary_dir / "article.md")

    pdf_path = conversion.render_pdf(
        canary_dir,
        PREVIEW_SLUG_PREFIX + staging.name,
        template_dir_override=template_dir_override,
    )

    return PreviewResult(
        pdf_path=pdf_path,
        log=f"Rendered canary against {template_dir_override} → {pdf_path}",
    )


def generate_bundle(staging: Path) -> Path:
    """Run the template Generator against draft-spec.yaml. Returns the
    bundle directory. Overwrites the previous bundle if any — the preview
    flow expects each render to reflect the current spec."""
    import template_generator

    bundle_dir = staging / "bundle"
    if bundle_dir.exists():
        shutil.rmtree(bundle_dir)
    bundle_dir.mkdir()
    result = template_generator.generate(
        staging / "draft-spec.yaml",
        bundle_dir,
        overwrite=True,
        keep_spec_beside_bundle=True,
    )
    return result.dest_dir


def promote_to_journal(
    staging: Path,
    slug: str,
    name: str,
    content_dir: Path,
    issn: Optional[str] = None,
    short_name: Optional[str] = None,
) -> Path:
    """Scaffold a new journal using the staged bundle as its template.

    Installs the generated bundle at content/journals/<slug>/template/
    first, then calls new_journal.scaffold(..., adopt_template=True) so
    scaffold writes the journals-table row and accepts the bundle we
    already laid down. Returns the path to the new template directory
    and deletes the staging directory.
    """
    import new_journal

    bundle_dir = staging / "bundle"
    if not bundle_dir.is_dir():
        raise FileNotFoundError(
            f"No generated bundle at {bundle_dir} — did preview run?"
        )

    template_path = Path(content_dir) / "journals" / slug / "template"
    template_path.parent.mkdir(parents=True, exist_ok=True)
    if template_path.exists():
        # The caller has validated the slug is free, but if a prior failed
        # promote left files behind, clear them. The scaffold's own
        # already-exists check in the journals table catches a real
        # collision before any of this runs.
        shutil.rmtree(template_path)
    shutil.copytree(bundle_dir, template_path)

    new_journal.scaffold(
        slug=slug,
        name=name,
        issn=issn,
        short_name=short_name,
        adopt_template=True,   # we just placed the bundle; don't re-copy
    )

    shutil.rmtree(staging)
    return template_path


__all__ = [
    "new_token",
    "staging_dir",
    "write_draft_spec",
    "read_draft_spec",
    "write_name",
    "read_name",
    "render_preview",
    "generate_bundle",
    "promote_to_journal",
    "PREVIEW_SLUG_PREFIX",
    "CANARY_SRC",
]
