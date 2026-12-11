"""GROBID client for high-fidelity scholarly PDF ingest.

GROBID is a Java service that parses scholarly PDFs and emits TEI-XML
with real structure — title, authors with affiliations, abstract,
sections with headings, bibliography with per-field metadata. For a
"author lost the Word source and we only have the galley" recovery
job this is the right tool: the geometry-based pdfplumber path we
already have can tell "11pt bold centered" from "10pt roman left"
but cannot say "the first is an H1 and the second is body," so an
editor has to fix the structure on the way through.

The server is optional. Reachable → use it. Unreachable → the caller
falls back to the pdfplumber path, which is what runs on Fly where
no GROBID is deployed. The URL comes from GRAPHION_GROBID_URL, with
http://localhost:8070 as a sensible default for a workstation docker
container.

GROBID itself is a long-running process (~1GB RAM, first request slow
while the models warm up, subsequent requests fast). A full PDF takes
several seconds; the 600s client timeout handles the warmup case.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional


DEFAULT_URL = "http://localhost:8070"


def _requests():
    import requests
    return requests


def grobid_url() -> str:
    """Effective GROBID URL. Env var wins; default points at the usual
    docker-on-localhost port."""
    return (os.environ.get("GRAPHION_GROBID_URL") or DEFAULT_URL).rstrip("/")


def available(url: Optional[str] = None, timeout: float = 2.0) -> bool:
    """Probe the service. True iff /api/isalive answers 200 inside `timeout`
    seconds. Swallows every exception because this gates optional behaviour
    — a network error here means "GROBID is not available," not "fail the
    whole upload."
    """
    base = (url or grobid_url()).rstrip("/")
    try:
        r = _requests().get(f"{base}/api/isalive", timeout=timeout)
        return r.status_code == 200
    except Exception:
        return False


def extract_tei(
    pdf_path: Path,
    url: Optional[str] = None,
    consolidate_header: int = 1,
    consolidate_citations: int = 0,
    tei_coordinates: Optional[list] = None,
    timeout: float = 600.0,
) -> str:
    """POST a PDF to /api/processFulltextDocument, return the TEI string.

    `consolidate_header=1` has GROBID enrich author / title metadata by
    cross-checking Crossref. That costs a few extra seconds but materially
    improves accuracy on anything published. `consolidate_citations=0` leaves
    the references as-parsed; set to 1 if you want each reference reconciled
    to its Crossref record (slow).

    `tei_coordinates` is a list of element names that GROBID should stamp
    with `coords="page,x,y,w,h;..."` attributes on the returned TEI, so the
    caller can crop figures (or other regions) out of the page raster at
    those coordinates. Defaults to `["figure"]`, which is what the figure
    extraction path needs; pass `[]` (NOT `None`) to opt out, or a longer
    list — e.g. `["figure", "formula", "biblStruct"]` — if you need more.

    `coordsPrintFigure` in GROBID's standard docker image has the
    coordinate flag enabled by default, so this should just work. A
    stripped-down GROBID that starts with the flag off will quietly omit
    the attribute: nothing errors, you just get no coords. If figures
    stop extracting, that is the first thing to check.

    Raises RuntimeError on any non-200 so the caller can fall back cleanly.
    """
    base = (url or grobid_url()).rstrip("/")
    data = {
        "consolidateHeader": str(consolidate_header),
        "consolidateCitations": str(consolidate_citations),
        "segmentSentences": "0",
        "includeRawAffiliations": "1",
    }
    coords_list = ["figure"] if tei_coordinates is None else list(tei_coordinates)
    if coords_list:
        # GROBID's form accepts a comma-joined list under `teiCoordinates`.
        data["teiCoordinates"] = ",".join(coords_list)
    with open(pdf_path, "rb") as fh:
        r = _requests().post(
            f"{base}/api/processFulltextDocument",
            files={"input": (Path(pdf_path).name, fh, "application/pdf")},
            data=data,
            timeout=timeout,
        )
    if r.status_code != 200:
        snippet = (r.text or "")[:400]
        raise RuntimeError(f"GROBID returned {r.status_code}: {snippet}")
    return r.text


__all__ = ["grobid_url", "available", "extract_tei", "DEFAULT_URL"]
