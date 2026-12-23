"""Tests for image_normalize.py — the format bridge that turns the
TIFF/PSD/EPS files in Mike's Links folders into PNGs the Claude
vision API accepts."""
from __future__ import annotations

from pathlib import Path

import pytest

import image_normalize as inorm


# Skip the whole module if Pillow isn't installed — the module itself
# gates on `available()` and returns None, but exercising conversion
# obviously needs Pillow.
pil = pytest.importorskip("PIL.Image", reason="Pillow not installed")


def _write_png(path: Path, size=(32, 32), color=(255, 0, 0)) -> Path:
    im = pil.new("RGB", size, color)
    im.save(path, format="PNG")
    return path


def _write_tiff(path: Path, size=(32, 32), color=(0, 128, 0)) -> Path:
    im = pil.new("RGB", size, color)
    im.save(path, format="TIFF")
    return path


def _write_rgba_png(path: Path, size=(32, 32), color=(0, 0, 255, 128)) -> Path:
    im = pil.new("RGBA", size, color)
    im.save(path, format="PNG")
    return path


# ---------- Passthrough for formats already vision-ready -----------

def test_png_is_returned_unchanged(tmp_path):
    src = _write_png(tmp_path / "pic.png")
    out = inorm.to_vision_ready(src, tmp_path / "cache")
    assert out == src


def test_jpg_is_returned_unchanged(tmp_path):
    src = tmp_path / "pic.jpg"
    pil.new("RGB", (16, 16), (200, 200, 0)).save(src, format="JPEG")
    out = inorm.to_vision_ready(src, tmp_path / "cache")
    assert out == src


def test_case_insensitive_extension_passthrough(tmp_path):
    """.JPG (uppercase) should pass through same as .jpg."""
    src = tmp_path / "pic.JPG"
    pil.new("RGB", (16, 16), (200, 0, 200)).save(src, format="JPEG")
    out = inorm.to_vision_ready(src, tmp_path / "cache")
    assert out == src


# ---------- TIFF → PNG conversion ----------------------------------

def test_tiff_converts_to_cached_png(tmp_path):
    src = _write_tiff(tmp_path / "scan.tif")
    cache = tmp_path / "cache"
    out = inorm.to_vision_ready(src, cache)
    assert out is not None
    assert out.suffix == ".png"
    assert out.parent == cache
    # The cache key is the source's sha256; the file name is that
    # digest + ".png".
    assert out.stem == inorm._sha256(src)


def test_tiff_conversion_is_idempotent(tmp_path):
    src = _write_tiff(tmp_path / "scan.tif")
    cache = tmp_path / "cache"
    first = inorm.to_vision_ready(src, cache)
    assert first is not None
    mtime_first = first.stat().st_mtime
    # Second call hits the cache — same path, same mtime.
    second = inorm.to_vision_ready(src, cache)
    assert second == first
    assert second.stat().st_mtime == mtime_first


def test_tiff_variants_share_cache_when_bytes_identical(tmp_path):
    """Two TIFFs with identical bytes at different paths must share
    the cache entry — the key is content, not path."""
    src1 = _write_tiff(tmp_path / "a.tif")
    src2 = tmp_path / "b.tif"
    src2.write_bytes(src1.read_bytes())
    cache = tmp_path / "cache"
    out1 = inorm.to_vision_ready(src1, cache)
    out2 = inorm.to_vision_ready(src2, cache)
    assert out1 == out2


# ---------- Alpha / CMYK handling ---------------------------------

def test_rgba_is_flattened_to_white_rather_than_black(tmp_path):
    """A transparent figure must not come back as a black rectangle
    in the model's view — alpha should flatten against white."""
    # Use TIFF (not PNG) so the format isn't passthrough.
    src = tmp_path / "trans.tif"
    pil.new("RGBA", (16, 16), (0, 0, 0, 0)).save(src, format="TIFF")
    out = inorm.to_vision_ready(src, tmp_path / "cache")
    assert out is not None
    with pil.open(out) as im:
        assert im.mode == "RGB"
        # Center pixel should be white (background), not black.
        assert im.getpixel((8, 8)) == (255, 255, 255)


def test_cmyk_is_converted_to_rgb(tmp_path):
    src = tmp_path / "cmyk.tif"
    pil.new("CMYK", (16, 16), (0, 0, 0, 0)).save(src, format="TIFF")
    out = inorm.to_vision_ready(src, tmp_path / "cache")
    assert out is not None
    with pil.open(out) as im:
        assert im.mode == "RGB"


# ---------- Failure modes ------------------------------------------

def test_missing_file_returns_none(tmp_path):
    out = inorm.to_vision_ready(tmp_path / "ghost.tif", tmp_path / "cache")
    assert out is None


def test_corrupt_bytes_return_none(tmp_path):
    bad = tmp_path / "bad.tif"
    bad.write_bytes(b"not-really-a-tiff")
    out = inorm.to_vision_ready(bad, tmp_path / "cache")
    assert out is None


# ---------- source_hash helper -------------------------------------

def test_source_hash_matches_sha256(tmp_path):
    src = _write_png(tmp_path / "pic.png")
    assert inorm.source_hash(src) == inorm._sha256(src)


def test_source_hash_missing_file_returns_none(tmp_path):
    assert inorm.source_hash(tmp_path / "missing.png") is None
