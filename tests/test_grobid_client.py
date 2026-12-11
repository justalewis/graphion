"""Tests for the GROBID client wrapper.

Focused on the one shape change that matters here: `extract_tei` now
requests `teiCoordinates=figure` by default so GROBID stamps `coords=`
attributes on `<figure>` elements for the crop path to use. No live
service is required — the POST is intercepted via a fake `requests`
module injected into `grobid_client._requests`.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import grobid_client


class _FakeResponse:
    def __init__(self, status_code=200, text="<TEI/>"):
        self.status_code = status_code
        self.text = text


class _FakeRequests:
    def __init__(self):
        self.last_post = None

    def post(self, url, files=None, data=None, timeout=None):
        self.last_post = {"url": url, "files": files, "data": data,
                          "timeout": timeout}
        return _FakeResponse()


@pytest.fixture
def fake_requests(monkeypatch, tmp_path):
    fr = _FakeRequests()
    monkeypatch.setattr(grobid_client, "_requests", lambda: fr)
    # Give `open(pdf_path, "rb")` something real to read.
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 stub\n")
    return fr, pdf


def test_extract_tei_defaults_request_figure_coords(fake_requests):
    fr, pdf = fake_requests
    grobid_client.extract_tei(pdf, url="http://example/")
    assert fr.last_post["data"]["teiCoordinates"] == "figure"


def test_extract_tei_custom_coord_list(fake_requests):
    fr, pdf = fake_requests
    grobid_client.extract_tei(
        pdf, url="http://example/",
        tei_coordinates=["figure", "formula"],
    )
    assert fr.last_post["data"]["teiCoordinates"] == "figure,formula"


def test_extract_tei_empty_coord_list_omits_the_key(fake_requests):
    fr, pdf = fake_requests
    grobid_client.extract_tei(pdf, url="http://example/", tei_coordinates=[])
    assert "teiCoordinates" not in fr.last_post["data"]


def test_extract_tei_raises_on_non_200(monkeypatch, tmp_path):
    class Boom:
        def post(self, *a, **kw):
            return _FakeResponse(status_code=500, text="kaboom")
    monkeypatch.setattr(grobid_client, "_requests", lambda: Boom())
    pdf = tmp_path / "x.pdf"
    pdf.write_bytes(b"%PDF-1.4 stub\n")
    with pytest.raises(RuntimeError):
        grobid_client.extract_tei(pdf, url="http://example/")
