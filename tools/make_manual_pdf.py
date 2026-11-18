"""Build dist/Camp-Attendance-User-Manual.pdf from docs/User-Manual.html.

Adds a cover page and the app's fonts, prints with headless Chrome, then stamps page numbers.
Publisher details come from installer/publisher.nsh; until they are filled in, the Support
section is left out. Run: .venv/bin/python tools/make_manual_pdf.py
"""
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pymupdf

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "docs" / "User-Manual.html"
OUT = ROOT / "dist" / "Camp-Attendance-User-Manual.pdf"
ASSETS = ROOT / "backend" / "static" / "assets"
CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
           "google-chrome", "chromium", "chrome"]


def publisher() -> dict:
    text = (ROOT / "installer" / "publisher.nsh").read_text("utf-8")
    vals = dict(re.findall(r'^!define (\w+)\s+"([^"]*)"', text, re.M))
    vals["filled"] = not any(v.startswith("CHANGE_ME") for v in vals.values())
    return vals


def chrome() -> str:
    for c in CHROMES:
        if Path(c).exists() or shutil.which(c):
            return c
    sys.exit("Google Chrome is needed to print the PDF.")


PRINT_CSS = """
@font-face { font-family:"Barlow Condensed"; font-weight:700; src:url(%(fonts)s/barlow-condensed-latin-700-normal.woff2); }
@font-face { font-family:"Barlow Condensed"; font-weight:600; src:url(%(fonts)s/barlow-condensed-latin-600-normal.woff2); }
@font-face { font-family:"Source Sans 3"; font-weight:400; src:url(%(fonts)s/source-sans-3-latin-400-normal.woff2); }
@font-face { font-family:"Source Sans 3"; font-weight:600; src:url(%(fonts)s/source-sans-3-latin-600-normal.woff2); }
@page { size: A4; margin: 20mm 18mm 22mm; }
@page :first { margin: 0; }
html { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
body { font-family: "Source Sans 3", "Segoe UI", sans-serif; font-size: 11pt; line-height: 1.5; }
h1, h2, h3 { font-family: "Barlow Condensed", sans-serif; letter-spacing: .01em; }
h2 { font-size: 20pt; margin-top: 26pt; border-bottom-color: #1f3864; }
h3 { font-size: 13.5pt; margin-top: 16pt; }
b, th { font-weight: 600; }
main > h1, main > .sub { display: none; }
p, li { max-width: none; }
table { font-size: 10pt; }
th { background: #e9eef6 !important; }
.tip { background: #eef2f8 !important; }
.note { background: #fff6e0 !important; }
nav.toc { break-after: page; background: none; padding: 0; }
nav.toc > b { display: block; font-family: "Barlow Condensed", sans-serif; font-size: 24pt; color: #1f3864;
              border-bottom: 2px solid #1f3864; padding-bottom: 6pt; margin-bottom: 14pt; }
nav.toc ol { columns: 1; font-size: 13pt; line-height: 2.1; padding-left: 22pt; }
nav.toc a { color: #1b2330; }
#trouble, #contact { break-before: page; }
.cover { height: 297mm; display: flex; flex-direction: column; break-after: page;
         background: linear-gradient(160deg, #1f3864 0%%, #14264a 100%%); color: #fff; }
.cover .flag { display: flex; height: 10mm; }
.cover .flag i { flex: 1; }
.cover .body { flex: 1; display: flex; flex-direction: column; justify-content: center; align-items: center;
               text-align: center; padding: 0 22mm; }
.cover img { width: 46mm; margin-bottom: 14mm; }
.cover .kicker { font-family: "Barlow Condensed"; font-weight: 600; letter-spacing: .3em; font-size: 13pt;
                 text-transform: uppercase; opacity: .8; }
.cover h1 { font-family: "Barlow Condensed"; font-weight: 700; font-size: 54pt; line-height: 1; margin: 6mm 0;
            color: #fff; letter-spacing: .02em; }
.cover .tag { font-size: 14pt; opacity: .9; max-width: 140mm; }
.cover .meta { padding: 0 22mm 16mm; display: flex; justify-content: space-between; font-size: 11pt; opacity: .85; }
"""

COVER = """
<section class="cover">
  <div class="flag"><i style="background:#e0251b"></i><i style="background:#1f3c88"></i><i style="background:#6cb6e6"></i></div>
  <div class="body">
    <img src="%(logo)s" alt="">
    <div class="kicker">NCC Camp Management</div>
    <h1>Camp Attendance</h1>
    <div style="font-family:'Barlow Condensed';font-weight:600;font-size:24pt;margin-bottom:8mm">User Manual</div>
    <div class="tag">Face-matched check-in, attendance reports and certificates for an NCC camp.
      Runs on one Windows laptop with no internet.</div>
  </div>
  <div class="meta"><span>%(left)s</span><span>%(right)s</span></div>
</section>
"""


def build_html(pub: dict) -> str:
    html = SRC.read_text("utf-8")
    if pub["filled"]:
        for key in ("PUBLISHER", "PUBLISHER_EMAIL", "PUBLISHER_PHONE", "APP_VERSION"):
            html = html.replace("{{%s}}" % key, pub.get(key, ""))
    else:
        html = re.sub(r'<h2 id="contact">.*?(?=<footer>)', "", html, flags=re.S)
        html = re.sub(r'\s*<li><a href="#contact">Support</a></li>', "", html)
    left = f"Version {pub.get('APP_VERSION', '')}"
    right = f"Prepared by {pub['PUBLISHER']}" if pub["filled"] else "Offline Windows application"
    css = PRINT_CSS % {"fonts": (ASSETS / "fonts").as_uri()}
    cover = COVER % {"logo": (ASSETS / "ncc-logo.png").as_uri(), "left": left, "right": right}
    html = html.replace("</style>", css + "</style>", 1)
    return html.replace("<main>", cover + "<main>", 1)


def number_pages(path: Path, out: Path):
    doc = pymupdf.open(path)
    for i, page in enumerate(doc):
        if i == 0:
            continue
        w, h = page.rect.width, page.rect.height
        page.draw_line((51, h - 44), (w - 51, h - 44), color=(0.82, 0.85, 0.9), width=0.6)
        page.insert_text((51, h - 30), "Camp Attendance · User Manual", fontsize=8.5, color=(0.35, 0.4, 0.47))
        label = f"Page {i + 1} of {len(doc)}"
        tw = pymupdf.get_text_length(label, fontsize=8.5)
        page.insert_text((w - 51 - tw, h - 30), label, fontsize=8.5, color=(0.35, 0.4, 0.47))
    doc.set_metadata({"title": "Camp Attendance: User Manual", "subject": "Setup and usage guide",
                      "author": doc.metadata.get("author") or ""})
    doc.save(out, garbage=3, deflate=True)


def main():
    pub = publisher()
    OUT.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        src, raw = Path(tmp) / "manual.html", Path(tmp) / "raw.pdf"
        src.write_text(build_html(pub), "utf-8")
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        "--allow-file-access-from-files", f"--print-to-pdf={raw}", src.as_uri()],
                       check=True, capture_output=True, timeout=120)
        number_pages(raw, OUT)
    if pub["filled"]:
        doc = pymupdf.open(OUT)
        doc.set_metadata({**doc.metadata, "author": pub["PUBLISHER"]})
        doc.saveIncr()
    print(f"Wrote {OUT}" + ("" if pub["filled"] else "  (Support section left out: fill in installer/publisher.nsh)"))


if __name__ == "__main__":
    main()
