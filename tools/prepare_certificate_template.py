"""Turn the designer's certificate PDF into backend/templates/certificate_blank.pdf.

Usage: python tools/prepare_certificate_template.py "CAMP CERTIFICATE 121.pdf"
Trims the sheet to the 7 x 10.5 in border, which drops the size note, and covers the dots after
the serial prefix. Prints the conduct word positions for CONDUCT in exports/certificate.py.
"""
import sys
from pathlib import Path

import pymupdf

OUT = Path(__file__).resolve().parent.parent / "backend" / "templates" / "certificate_blank.pdf"
BORDER = pymupdf.Rect(46.9, 60.8, 550.9, 816.8)     # the outer red border: 504 x 756 pt


def conduct_words(page):
    """Split the Hindi and English conduct lines at their slashes, using glyph positions."""
    out = {}
    for block in page.get_text("rawdict")["blocks"]:
        for line in block.get("lines", []):
            for span in line["spans"]:
                chars = span["chars"]
                text = "".join(c["c"] for c in chars)
                if text.count("/") < 2 or "Camp Commandant" in text or "18/2026" in text:
                    continue
                cuts = [i for i, c in enumerate(text) if c == "/"]
                if "conduct" in text:       # His/ Her ... Satisfactory/Good/Very Good
                    cuts = [i for i in cuts if i > text.index("been")]
                    start = text.index("been") + 5
                else:                       # the Hindi line, four words with slashes between
                    start = text.rfind(" ", 0, cuts[0] - 1) + 1
                ends = text.find(" ", cuts[-1] + 2)
                parts = [(start, cuts[0])]
                parts += [(a + 1, b) for a, b in zip(cuts, cuts[1:])]
                parts.append((cuts[-1] + 1, ends if ends > 0 and "conduct" not in text else len(chars)))
                for a, b in parts:
                    picked = [c for c in chars[a:b] if c["c"].strip()]
                    x0, x1 = picked[0]["bbox"][0], picked[-1]["bbox"][2]
                    y = (picked[0]["bbox"][1] + picked[0]["bbox"][3]) / 2
                    out.setdefault(y, []).append((round(x0 - BORDER.x0, 1), round(x1 - BORDER.x0, 1), round(y - BORDER.y0, 1)))
    return out


src = pymupdf.open(sys.argv[1])
page = src[0]
for key, value in conduct_words(page).items():
    print(key, value)
for word in ("Exemplary",):
    print(word, [[round(v, 1) for v in (r.x0 - BORDER.x0, r.x1 - BORDER.x0, (r.y0 + r.y1) / 2 - BORDER.y0)] for r in page.search_for(word)])
# Cover the dots rather than redact them: redaction rewrites the page's text and scrambles the
# custom-font lines. The trim to BORDER below takes the size note off the sheet.
for r in page.search_for(".............."):
    page.draw_rect(r + (-0.5, -0.5, 1, 0.5), color=None, fill=(1, 1, 1), overlay=True)

doc = pymupdf.open()
new = doc.new_page(width=BORDER.width, height=BORDER.height)
new.show_pdf_page(new.rect, src, 0, clip=BORDER)
OUT.parent.mkdir(exist_ok=True)
doc.save(OUT, garbage=3, deflate=True)
print(OUT, f"{new.rect.width / 72:.2f} x {new.rect.height / 72:.2f} in, {OUT.stat().st_size // 1024} KB")
