"""Master folder: NIS application PDFs -> cadet rows with photo + face embedding.

Usage: python -m backend.ingest_master [folder]
"""
import re
import sys
from pathlib import Path

import pymupdf
from sqlmodel import select

from . import faces
from .config import MASTER_DIR, PHOTO_DIR, RANKS
from .db import Cadet, get_session, init_db, to_blob

# Form label -> Cadet field. Labels are matched case-insensitively at the start of a line.
# Finalise against the real NIS sample: run `python -m backend.ingest_master --dump file.pdf`.
LABELS = {
    "enrollment number": "regimental_no",
    "enrolment number": "regimental_no",
    "full name": "name",
    "rank:": "rank",          # forms made for cadets added by hand (manual_form.py)
    "father's name": "father_name",
    "fathers name": "father_name",
    "date of birth": "dob",
    "gender": "gender",
    "institute(ncc)": "school",
    "institute (ncc)": "school",
    "wing": "wing",
    "study in": "study_in",
    "mobile number": "mobile",
    "mobile no": "mobile",
}
UNIT_RE = re.compile(r"\b\d+\s*mah\s*(?:bn|btn|battalion)[^\n]*", re.I)
MIN_PHOTO_PX = 80     # skip logos/icons smaller than this


def parse_fields(text: str) -> dict:
    """Handles both `Label: value` on one line and label / value on consecutive lines."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    out = {}
    for i, line in enumerate(lines):
        low = line.lower()
        for label, field in LABELS.items():
            if field in out or not low.startswith(label):
                continue
            raw = line[len(label):]
            rest = raw.lstrip(" :-\t")
            if not rest and "-" not in raw and i + 1 < len(lines):   # "Label: -" means blank
                rest = lines[i + 1].lstrip(" :-\t")
                if any(rest.lower().startswith(l) for l in LABELS):
                    rest = ""   # next line is another label, so this field is blank
            out[field] = rest.strip()
    if out.get("rank", "").upper() not in RANKS:
        out.pop("rank", None)
    else:
        out["rank"] = out["rank"].upper()
    m = UNIT_RE.search(text)
    out["unit"] = m.group(0).strip().upper() if m else ""    # blank follows the camp settings
    return out


def extract_photo(doc: pymupdf.Document) -> bytes | None:
    """First reasonably sized image on page 1 (the NCC logo comes second and is skipped)."""
    page = doc[0]
    for img in page.get_images(full=True):
        info = doc.extract_image(img[0])
        if info and min(info["width"], info["height"]) >= MIN_PHOTO_PX:
            return info["image"]
    # Scanned form with no embedded image: render the page and let the detector find the face.
    return page.get_pixmap(dpi=300).tobytes("jpg")


def ingest_pdf(path: Path) -> tuple[Cadet | None, str]:
    with pymupdf.open(path) as doc:
        fields = parse_fields(doc[0].get_text())
        photo = extract_photo(doc)
    if not fields.get("regimental_no") or not fields.get("name"):
        return None, "missing enrollment number or name"

    cadet = Cadet(**{k: v.upper() if k in ("name", "father_name", "school") else v
                     for k, v in fields.items()}, source_pdf=str(path))
    return cadet, attach_face(cadet, photo)


def attach_face(cadet: Cadet, photo: bytes | None) -> str:
    """Detect the largest face in `photo` and store its crop + embedding on the cadet."""
    img = faces.load_image(photo) if photo else None
    if img is None:
        return "no photo"
    img = faces.shrink(img)
    found = faces.detect(img)
    if not found:
        return "no face in photo"
    f = found[0]
    photo_path = PHOTO_DIR / f"{re.sub(r'[^A-Za-z0-9_-]', '_', cadet.regimental_no)}.jpg"
    faces.save_jpg(faces.crop(img, f.bbox, pad=0.6), photo_path)
    cadet.photo_path = str(photo_path)
    cadet.face_embedding = to_blob(f.embedding)
    cadet.embedding_quality = round(f.ied, 1)
    return f"photo too small (eye distance {f.ied:.0f}px)" if f.ied < 20 else "ok"


def ingest_folder(folder: Path = MASTER_DIR) -> dict:
    init_db()
    pdfs = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() == ".pdf")
    stats = {"total": len(pdfs), "added": 0, "updated": 0, "problems": []}
    with get_session() as s:
        for i, path in enumerate(pdfs, 1):
            try:
                cadet, note = ingest_pdf(path)
            except Exception as e:
                cadet, note = None, f"error: {e}"
            if note != "ok":
                stats["problems"].append({"file": path.name, "issue": note})
            if cadet is None:
                continue
            existing = s.exec(select(Cadet).where(Cadet.regimental_no == cadet.regimental_no)).first()
            if existing:
                data = cadet.model_dump(exclude={"id", "arrival_embedding"})
                for k, v in data.items():
                    setattr(existing, k, v)
                stats["updated"] += 1
            else:
                s.add(cadet)
                stats["added"] += 1
            if i % 100 == 0:
                s.commit()
                print(f"  {i}/{len(pdfs)}")
        s.commit()
    return stats


def dump(path: str):
    """Print raw text, parsed fields and images of one PDF, for tuning LABELS."""
    with pymupdf.open(path) as doc:
        text = doc[0].get_text()
        print(text, "\n---- parsed ----")
        for k, v in parse_fields(text).items():
            print(f"{k:15} {v}")
        for img in doc[0].get_images(full=True):
            info = doc.extract_image(img[0])
            print(f"image {info['width']}x{info['height']} {info['ext']} {len(info['image']) // 1024} KB")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--dump":
        dump(sys.argv[2])
    else:
        print(ingest_folder(Path(sys.argv[1]) if len(sys.argv) > 1 else MASTER_DIR))
