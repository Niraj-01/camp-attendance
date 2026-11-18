"""The CO's signature image, printed on certificates when chosen.

A photo or scan of a signature on white paper works: the paper becomes see-through and the image is
trimmed to the ink, so it sits cleanly over the certificate's background.
"""
import io
import os
from pathlib import Path

from PIL import Image, ImageChops, ImageOps

PAPER = 185         # lighter than this is paper, not ink
MAX_WIDTH = 900


def _pdf_page(data: bytes) -> Image.Image:
    """First page of a PDF, rendered at 300 dpi on white."""
    import pymupdf
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pix = doc[0].get_pixmap(dpi=300, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def save(data: bytes, out: Path) -> None:
    """Raises ValueError if the file is not an image or PDF, or has no visible ink."""
    try:
        img = _pdf_page(data) if data[:5] == b"%PDF-" else ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
    except Exception:
        raise ValueError("Could not read that file. Upload a clear PNG or PDF of the signature.")
    if img.mode in ("RGBA", "LA", "P"):
        # Transparent PNGs: put the ink on white so see-through areas count as paper.
        rgba = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB")
    rgba = img.convert("RGBA")
    gray = img.convert("L")
    # Darker ink is more solid; paper and its shadows fade out.
    ink = gray.point(lambda v: 0 if v >= PAPER else min(255, int((PAPER - v) * 255 / (PAPER - 60))))
    alpha = ImageChops.darker(ink, rgba.getchannel("A"))
    box = alpha.point(lambda v: 255 if v > 40 else 0).getbbox()
    if not box:
        raise ValueError("No signature found in that image. Sign in dark ink on white paper and try again.")
    pad = 6
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, img.width), min(box[3] + pad, img.height))
    # The ink keeps its own colour (blue or black), deepened slightly so it prints well.
    rgb = ImageOps.autocontrast(img.convert("RGB"), cutoff=1)
    out_img = rgb.convert("RGBA")
    out_img.putalpha(alpha)
    out_img = out_img.crop(box)
    if out_img.width > MAX_WIDTH:
        out_img = out_img.resize((MAX_WIDTH, round(out_img.height * MAX_WIDTH / out_img.width)), Image.LANCZOS)
    tmp = out.with_suffix(".tmp.png")
    out_img.save(tmp, "PNG")
    os.replace(tmp, out)
