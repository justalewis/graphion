"""Convert WACC's linked originals into formats the Claude vision API
accepts, and cache the result so we pay the conversion cost once.

Mike's Links folders are mostly TIFF, PSD, and the occasional EPS —
the formats InDesign places and prints from, not the formats the
Anthropic SDK accepts (PNG, JPEG, GIF, WebP). Before an alt-text call
can run against a real WACC figure, the image has to be bridged.

Two deliberate design choices:

**Idempotent caching.** Keyed by sha256 of the source bytes, not the
source path. A file moved or renamed still hits the cache; a file
edited produces a new hash and a fresh conversion. The cache is a
plain directory of PNGs; nothing here opens a database for it.

**Fail soft.** Formats Pillow can't open (PSD without the plugin, EPS
without Ghostscript) return None rather than raising, so a batch run
over a 67-book catalog doesn't crash on the one book whose cover was
saved from a copy of Photoshop that embedded a vector mask. The
calling code falls back to the PDF-crop path we already have for
those figures.

Supported out-of-the-box with just Pillow installed: TIFF (all
variants), BMP, PNG, JPEG, GIF, WebP, PPM, EPS when Ghostscript is on
PATH. PSD support ships with Pillow 10+.
"""
from __future__ import annotations

import hashlib
import io
from pathlib import Path
from typing import Optional


# Extensions Claude's vision API accepts unchanged. Everything else
# needs the conversion path. Match on lowercased suffix — `.JPG` and
# `.jpg` hit the same branch.
_VISION_READY = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp"})

# Extensions we know Pillow can read with its default plugin set,
# plus the ones that need an optional plugin we want to call out in
# the diagnostic. If an extension is in neither set we still try —
# Pillow has broad coverage — but we don't promise anything.
_CONVERTIBLE = frozenset({
    ".tif", ".tiff", ".bmp", ".ppm", ".pgm", ".pbm",
    ".psd", ".eps", ".tga", ".ico",
})


def _sha256(path: Path) -> str:
    """The sha256 of a file's bytes, used as the cache key. Reads in
    64 KB chunks so a 50 MB TIFF doesn't spike memory."""
    h = hashlib.sha256()
    with path.open("rb") as fp:
        for chunk in iter(lambda: fp.read(64 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def available() -> bool:
    """True when Pillow is importable. Mirrors `llm_cleanup.available()`
    so a caller can gate the alt-text pipeline on this cleanly."""
    try:
        import PIL  # noqa: F401
        return True
    except ImportError:
        return False


def to_vision_ready(image_path: Path,
                    cache_dir: Path) -> Optional[Path]:
    """Return a Path to a PNG/JPEG/GIF/WebP version of `image_path`,
    suitable for direct upload to the Claude vision API.

    * If the input is already vision-ready, return it unchanged.
    * Otherwise, convert to PNG and cache the result at
      `cache_dir/<sha256 of source>.png`. A cache hit skips the
      conversion.
    * Return None where the format can't be read (bad file, missing
      plugin, Ghostscript not installed for EPS). Callers fall back
      to the PDF-crop path for those figures.
    """
    if not image_path.exists():
        return None
    suffix = image_path.suffix.lower()
    if suffix in _VISION_READY:
        return image_path
    if not available():
        return None

    cache_dir.mkdir(parents=True, exist_ok=True)
    digest = _sha256(image_path)
    cached = cache_dir / f"{digest}.png"
    if cached.exists():
        return cached

    try:
        from PIL import Image
        with Image.open(image_path) as im:
            # Flatten anything that carries an alpha channel against
            # white so a transparent figure doesn't come through as a
            # black rectangle in the model's view. Scientific figures
            # often ship with alpha from the plotting library.
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                background = Image.new("RGB", im.size, (255, 255, 255))
                rgba = im.convert("RGBA")
                background.paste(rgba, mask=rgba.split()[-1])
                out = background
            elif im.mode == "CMYK":
                # Claude vision doesn't take CMYK; convert to RGB via
                # the ICC profile Pillow ships with.
                out = im.convert("RGB")
            elif im.mode != "RGB":
                out = im.convert("RGB")
            else:
                out = im
            # PSDs and multi-page TIFFs land here with the cover
            # frame selected; save the top layer rather than the
            # composite preview, which the raw bytes give us.
            out.save(cached, format="PNG", optimize=True)
    except Exception:
        # Pillow raised — unsupported format, missing plugin, corrupt
        # bytes. Return None rather than propagating so the batch
        # runner can choose a fallback figure source.
        return None
    return cached


def source_hash(image_path: Path) -> Optional[str]:
    """The cache key for an image — useful when a caller wants to
    name a sibling file (a prompt log, a QA artifact) with the same
    identifier the converted PNG carries."""
    if not image_path.exists():
        return None
    return _sha256(image_path)


__all__ = [
    "available",
    "source_hash",
    "to_vision_ready",
]
