"""Turn the designer's certificate PDF into backend/templates/certificate_blank.pdf.

Usage: python tools/prepare_certificate_template.py "CAMP CERTIFICATE 121.pdf"
Trims the sheet to the 7 x 10.5 in border, which drops the size note, and takes out the text the
camp settings fill in: place, dates, serial prefix and camp number. Prints the conduct word
positions for CONDUCT in exports/certificate.py.
"""
import re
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


def blank_camp_text(doc, page):
    """Edit the content stream directly: a white cover would show over the watermark, and redaction
    rewrites the page's text and scrambles the custom-font lines."""
    span = next(s for b in page.get_text("rawdict")["blocks"] for l in b.get("lines", []) for s in l["spans"]
                if "Combined Annual" in "".join(c["c"] for c in s["chars"]))
    text = "".join(c["c"] for c in span["chars"])
    at = text.index("-121") + 1
    width = (span["chars"][at + 3]["bbox"][0] - span["chars"][at]["bbox"][0]) / span["size"] * 1000

    xref = page.get_contents()[0]
    data = doc.xref_stream(xref)
    first = next(m.group(1).decode() for m in re.finditer(rb"<([0-9a-f]+)>'", data)
                 if m.group(1).startswith(b"01d801e401f5"))     # "Par..." of the English sentence
    digits = first[at * 4:(at + 3) * 4]

    out, font, numbers = [], b"", 0
    for line in data.split(b"\r\n"):
        m = re.match(rb"/(F\d+) [\d.]+ Tf", line)
        if m:
            font = m.group(1)
        shown = re.fullmatch(rb"<([0-9a-f]+)>(Tj|')", line)
        if shown and font == b"F30":        # the Arial Bold text: place, dates, serial prefix
            continue
        elif shown:
            hexes = shown.group(1).decode()
            at_digits = next((i for i in range(0, len(hexes), 4) if hexes.startswith(digits, i)), None)
            if at_digits is not None:
                before, after = hexes[:at_digits], hexes[at_digits + len(digits):]
                # A gap of the same width keeps the rest of the sentence where the designer put it.
                line = (b"T*\r\n" if shown.group(2) == b"'" else b"") + \
                    f"[<{before}> {-width:.1f} <{after}>]TJ".encode()
                numbers += 1
        out.append(line)
    assert numbers == 2, f"expected the camp number in the Hindi and English lines, found {numbers}"
    doc.update_stream(xref, b"\r\n".join(out))


src = pymupdf.open(sys.argv[1])
page = src[0]
for key, value in conduct_words(page).items():
    print(key, value)
for word in ("Exemplary",):
    print(word, [[round(v, 1) for v in (r.x0 - BORDER.x0, r.x1 - BORDER.x0, (r.y0 + r.y1) / 2 - BORDER.y0)] for r in page.search_for(word)])
blank_camp_text(src, page)

doc = pymupdf.open()
new = doc.new_page(width=BORDER.width, height=BORDER.height)
new.show_pdf_page(new.rect, src, 0, clip=BORDER)
OUT.parent.mkdir(exist_ok=True)
doc.save(OUT, garbage=3, deflate=True)
print(OUT, f"{new.rect.width / 72:.2f} x {new.rect.height / 72:.2f} in, {OUT.stat().st_size // 1024} KB")
