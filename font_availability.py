"""Check a TemplateSpec's font stacks against what the Fly container ships.

The spec carries three font stacks — ``fonts.body``, ``fonts.display``,
``fonts.dropcap`` — and Typst picks the first family it can find in each
stack at render time. If none of the names resolve the galley falls back
to Typst's built-in default (Linux Libertine), which is visibly wrong
for every journal that cares enough to pick a face.

This module reports, per stack, the first name that will resolve on the
production image and any names before it that will miss. When nothing in
the stack resolves, we also suggest a bundled face that's typographically
close — Garamond → EB Garamond, Didot → GFS Didot, Arial → Liberation
Sans — so the editor can patch the stack without having to know what the
container ships.

The list of bundled fonts mirrors the apt packages in the Dockerfile;
nothing probes the container at runtime because the review UI runs on
the developer's machine, not on Fly. ``bundled_fonts`` is exposed so
tests and future deploy targets can override it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence


# Font families the Dockerfile installs via apt. Grouped by apt package
# so an edit to the Dockerfile has one obvious mirror here.
#
# Each inner list uses the family name Typst sees (what `fc-list` returns
# as the "family" column), not the apt package name. A tool version bump
# can add or rename families, so a periodic cross-check against
# `apt-get install -s <pkg>` + `fc-list` keeps this honest. Last reviewed
# against Debian bookworm images.
BUNDLED_FONTS_BY_PACKAGE: Dict[str, List[str]] = {
    "fonts-ebgaramond": [
        "EB Garamond",
        "EB Garamond 08",
        "EB Garamond 12",
        "EB Garamond SC",
        "EB Garamond SC 08",
        "EB Garamond SC 12",
        "EB Garamond Initials",
        "EB Garamond Initials F1",
        "EB Garamond Initials F2",
    ],
    "fonts-gfs-didot": [
        "GFS Didot",
        "GFS Didot Classic",
    ],
    "fonts-dejavu": [
        "DejaVu Sans",
        "DejaVu Sans Condensed",
        "DejaVu Sans Light",
        "DejaVu Sans Mono",
        "DejaVu Serif",
        "DejaVu Serif Condensed",
    ],
    "fonts-liberation": [
        "Liberation Sans",
        "Liberation Serif",
        "Liberation Mono",
    ],
}


def _flatten_bundled() -> List[str]:
    """One flat list, ordered so the bundled set is easy to render in
    help text ("…the container ships EB Garamond, GFS Didot, DejaVu…")."""
    out: List[str] = []
    for family_list in BUNDLED_FONTS_BY_PACKAGE.values():
        out.extend(family_list)
    return out


BUNDLED_FONTS: List[str] = _flatten_bundled()


# CSS generic family names. Typst treats these as a fallback hint
# through the backing font-config layer rather than as a real family, so
# they aren't a "missing font" and shouldn't trigger a warning. The CSS
# extractor already strips these before writing the spec, but a hand-
# edited spec can slip one through.
GENERIC_NAMES: frozenset = frozenset({
    "serif", "sans-serif", "sans serif", "monospace", "mono",
    "cursive", "fantasy", "system-ui", "ui-serif", "ui-sans-serif",
    "ui-monospace", "ui-rounded", "math", "emoji",
})


# Common proprietary / platform-licensed faces → the bundled face that's
# closest in texture. The point is to give the editor an actionable
# suggestion ("try X") that will render on Fly, not to claim a perfect
# visual match — a Garamond is a Garamond is a Garamond, but Minion Pro
# has a tighter spur than EB Garamond and a working designer will want
# to know. Keys are normalized (lowercase, stripped) and the first-match
# wins so a stack of three equivalents only produces one suggestion.
SUGGESTIONS: Dict[str, str] = {
    # --- Serifs in the Garamond / humanist family ---
    "minion pro": "EB Garamond",
    "minion": "EB Garamond",
    "adobe garamond pro": "EB Garamond",
    "adobe garamond": "EB Garamond",
    "garamond premier pro": "EB Garamond",
    "garamond premier": "EB Garamond",
    "garamond": "EB Garamond",
    "sabon": "EB Garamond",
    "sabon next": "EB Garamond",
    "palatino": "EB Garamond",
    "palatino linotype": "EB Garamond",
    "book antiqua": "EB Garamond",
    "baskerville": "EB Garamond",
    "itc new baskerville": "EB Garamond",
    "hoefler text": "EB Garamond",
    "chaparral pro": "EB Garamond",
    "chaparral": "EB Garamond",

    # --- Didone / high-contrast display ---
    "didot": "GFS Didot",
    "linotype didot": "GFS Didot",
    "hfj didot": "GFS Didot",
    "bodoni": "GFS Didot",
    "bodoni 72": "GFS Didot",
    "bauer bodoni": "GFS Didot",
    "itc bodoni": "GFS Didot",

    # --- Transitional serifs mapping to Liberation Serif ---
    "times": "Liberation Serif",
    "times new roman": "Liberation Serif",
    "times roman": "Liberation Serif",
    "nimbus roman": "Liberation Serif",
    "stix two text": "Liberation Serif",
    "georgia": "Liberation Serif",

    # --- Grotesques and humanist sans → Liberation Sans ---
    "arial": "Liberation Sans",
    "arial narrow": "Liberation Sans",
    "helvetica": "Liberation Sans",
    "helvetica neue": "Liberation Sans",
    "nimbus sans": "Liberation Sans",
    "nimbus sans l": "Liberation Sans",
    "frutiger": "Liberation Sans",
    "myriad pro": "Liberation Sans",
    "myriad": "Liberation Sans",
    "calibri": "Liberation Sans",
    "trebuchet ms": "Liberation Sans",
    "verdana": "DejaVu Sans",
    "tahoma": "DejaVu Sans",
    "lucida grande": "DejaVu Sans",
    "lucida sans unicode": "DejaVu Sans",
    "segoe ui": "DejaVu Sans",
    "san francisco": "DejaVu Sans",
    "sf pro text": "DejaVu Sans",
    "open sans": "DejaVu Sans",
    "source sans pro": "DejaVu Sans",
    "source sans": "DejaVu Sans",
    "noto sans": "DejaVu Sans",

    # --- Monospaced ---
    "courier": "Liberation Mono",
    "courier new": "Liberation Mono",
    "consolas": "DejaVu Sans Mono",
    "monaco": "DejaVu Sans Mono",
    "menlo": "DejaVu Sans Mono",
    "source code pro": "DejaVu Sans Mono",
}


def _normalize(name: str) -> str:
    """Lowercase, strip quotes, collapse internal whitespace.

    Font names in the wild show up as ``"Minion Pro"``, ``Minion   Pro``,
    and ``'Minion Pro'`` — all three should hit the same key."""
    s = str(name).strip().strip('"').strip("'").strip()
    return " ".join(s.lower().split())


def _build_available_set(bundled: Iterable[str]) -> frozenset:
    return frozenset(_normalize(f) for f in bundled)


def suggest_for(name: str) -> Optional[str]:
    """Return a bundled replacement for a missing proprietary face, or
    None if we don't recognise it. Public so a caller can surface the
    suggestion wherever the missing name appears, not only through a
    `check_*` report."""
    return SUGGESTIONS.get(_normalize(name))


@dataclass
class StackReport:
    """How a single role's font stack fares on the target container."""
    role: str
    stack: List[str] = field(default_factory=list)
    first_match: Optional[str] = None
    """The first family in the stack that resolves on the target. ``None``
    when nothing in the stack resolves (Typst will fall back to its
    built-in default)."""
    missing_before_match: List[str] = field(default_factory=list)
    """Names earlier in the stack that don't resolve. Non-fatal — the
    stack still renders — but worth flagging when a well-known
    proprietary name sits first so the editor knows what they're
    actually seeing."""
    unresolved: List[str] = field(default_factory=list)
    """Names after the first-match that also don't resolve. Only set
    when `first_match` is None (then this holds the whole stack); when
    there IS a match, trailing fallbacks don't matter and this stays
    empty so the UI can show a quieter "all set" state."""
    suggestion: Optional[str] = None
    """A bundled face suggested as a stand-in, surfaced when `first_match`
    is None and at least one missing name has a known replacement."""

    @property
    def status(self) -> str:
        """One of 'ok', 'fallback', 'missing' — picked by the template to
        colour the row.

        * ``ok``       — first family resolves, no shadowed proprietary
                         names before it.
        * ``fallback`` — a bundled family further down the stack resolves
                         but a proprietary name sits earlier (the
                         galley renders, but not with the designer's
                         first choice).
        * ``missing``  — nothing in the stack resolves; Typst falls back
                         to its built-in default.
        """
        if self.first_match is None:
            return "missing"
        if self.missing_before_match:
            return "fallback"
        return "ok"


def check_stack(
    role: str,
    stack: Sequence[str],
    bundled: Optional[Iterable[str]] = None,
) -> StackReport:
    """Check one role's font stack. ``bundled`` defaults to the Fly
    container's installed fonts; pass your own set for tests or an
    alternate deploy target."""
    available = _build_available_set(bundled if bundled is not None else BUNDLED_FONTS)
    stack_list = [str(f) for f in stack]

    first_match: Optional[str] = None
    missing_before: List[str] = []
    for name in stack_list:
        norm = _normalize(name)
        if not norm or norm in GENERIC_NAMES:
            continue
        if norm in available:
            first_match = name
            break
        missing_before.append(name)

    unresolved: List[str] = []
    suggestion: Optional[str] = None
    if first_match is None:
        unresolved = list(missing_before)
        for name in unresolved:
            s = suggest_for(name)
            if s:
                suggestion = s
                break
        # Last-ditch: if no name had a known replacement, pick a
        # role-appropriate bundled default so the editor sees SOMETHING
        # to type in rather than a bare "fix this."
        if suggestion is None and unresolved:
            suggestion = _role_default(role)

    return StackReport(
        role=role,
        stack=stack_list,
        first_match=first_match,
        missing_before_match=missing_before if first_match is not None else [],
        unresolved=unresolved,
        suggestion=suggestion,
    )


def _role_default(role: str) -> str:
    """Last-ditch replacement when no name in a stack has a known
    suggestion. Keyed by role because body-vs-display-vs-dropcap want
    different last-ditch defaults."""
    return {
        "body": "EB Garamond",
        "display": "GFS Didot",
        "dropcap": "EB Garamond",
    }.get(role, "EB Garamond")


def check_fonts(
    spec: Dict,
    bundled: Optional[Iterable[str]] = None,
) -> Dict[str, StackReport]:
    """Walk ``spec["fonts"]`` and return one report per role.

    An empty or missing ``fonts`` block returns an empty dict (no
    warnings to show — the confidence badges cover the "untouched
    default" case separately). A single role with an empty or
    non-list stack is skipped; one role missing its stack doesn't
    silence the others.
    """
    out: Dict[str, StackReport] = {}
    fonts = (spec or {}).get("fonts") if isinstance(spec, dict) else None
    if not isinstance(fonts, dict):
        return out
    for role, stack in fonts.items():
        if isinstance(stack, str):
            stack = [stack]
        if not isinstance(stack, list) or not stack:
            continue
        out[str(role)] = check_stack(str(role), stack, bundled=bundled)
    return out


def summarize(reports: Dict[str, StackReport]) -> Dict[str, int]:
    """Tally how many stacks fall into each status. Used by the UI to
    show a header line ("1 missing, 1 fallback, 1 ok")."""
    tally = {"ok": 0, "fallback": 0, "missing": 0}
    for r in reports.values():
        tally[r.status] = tally.get(r.status, 0) + 1
    return tally


__all__ = [
    "BUNDLED_FONTS",
    "BUNDLED_FONTS_BY_PACKAGE",
    "GENERIC_NAMES",
    "SUGGESTIONS",
    "StackReport",
    "check_fonts",
    "check_stack",
    "suggest_for",
    "summarize",
]
