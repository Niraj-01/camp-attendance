"""Check whether the photo inside an application PDF is good enough for auto-matching.

Usage: python tools/check_photo.py form.pdf [more.pdf ...]
Eye distance: 60+ px good, 35-60 adequate, 20-35 borderline, under 20 not usable.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import pymupdf  # noqa: E402

from backend import faces  # noqa: E402

for pdf in sys.argv[1:]:
    print(pdf)
    with pymupdf.open(pdf) as doc:
        for pno, page in enumerate(doc):
            images = page.get_images(full=True)
            if not images and pno == 0:
                print("  no embedded images on page 1 (scanned form?), rendering at 300 DPI")
                img = faces.load_image(page.get_pixmap(dpi=300).tobytes("jpg"))
                for f in faces.detect(img):
                    print(f"   face width {f.width:.0f} px, eye distance {f.ied:.0f} px, det score {f.det_score:.2f}")
            for im in images:
                info = doc.extract_image(im[0])
                arr = faces.load_image(info["image"])
                if arr is None:
                    continue
                print(f"  page {pno + 1}: image {info['width']}x{info['height']} px, "
                      f"{len(info['image']) // 1024} KB, {info['ext']}")
                for f in faces.detect(arr):
                    print(f"   face width {f.width:.0f} px, eye distance {f.ied:.0f} px, det score {f.det_score:.2f}")
