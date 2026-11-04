"""Batch folder of phone photos -> faces -> matches -> attendance.

Usage: python -m backend.ingest_batch <folder> <arrival|departure> [school]
"""
import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

from PIL import Image
from sqlmodel import Session, select

from . import faces
from .config import CAMP, CROP_DIR
from .db import Attendance, Cadet, Match, Photo, get_session, init_db, to_blob
from .matcher import Gallery, match

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".heic", ".webp"}
WHATSAPP_RE = re.compile(r"^IMG-\d{8}-WA\d+", re.I)
EXIF_IFD, DATETIME_ORIGINAL, DATETIME = 0x8769, 36867, 306


def exif_time(path: Path) -> datetime | None:
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            raw = ex.get_ifd(EXIF_IFD).get(DATETIME_ORIGINAL) or ex.get(DATETIME)
        return datetime.strptime(str(raw).strip("\x00 "), "%Y:%m:%d %H:%M:%S") if raw else None
    except Exception:
        return None


def in_camp_dates(t: datetime) -> bool:
    """A day of slack either side, for cadets reporting early or leaving late."""
    start = datetime.strptime(CAMP["from"], "%d %b %Y") - timedelta(days=1)
    end = datetime.strptime(CAMP["to"], "%d %b %Y") + timedelta(days=2)
    return start <= t < end


def photo_time(p: Photo) -> tuple[datetime, str]:
    # At the desk the laptop's clock is a better witness than a phone with a wrong date.
    if p.exif_time and (not p.live or in_camp_dates(p.exif_time)):
        return p.exif_time, "exif"
    if p.live:
        return p.file_time or p.processed_at, "live"     # captured at the desk just now
    return p.file_time or p.processed_at, "file"


def apply_match(s: Session, m: Match, photo: Photo) -> None:
    """Record a confirmed/auto match: earliest arrival, latest departure."""
    if m.cadet_id is None:
        return
    att = s.get(Attendance, m.cadet_id) or Attendance(cadet_id=m.cadet_id)
    t, src = photo_time(photo)
    # A wrong phone clock must not become an attendance record; the warning reaches Exceptions.
    problem = ""
    if src == "exif" and not in_camp_dates(t):
        problem = f"photo time {t:%d %b %Y %H:%M} is outside the camp dates; check the phone clock. Time not recorded"
    elif photo.batch_type == "departure" and att.check_in_time and t < att.check_in_time:
        problem = f"departure time {t:%d %b %H:%M} is before check-in; check the phone clock. Time not recorded"
    elif photo.batch_type == "arrival" and att.check_out_time and t > att.check_out_time:
        problem = f"arrival time {t:%d %b %H:%M} is after check-out; check the phone clock. Time not recorded"
    if problem:
        photo.warning = problem
        s.add(photo)
        return
    if photo.batch_type == "arrival":
        if att.check_in_time is None or t < att.check_in_time:
            att.check_in_time, att.check_in_time_source = t, src
            # The arrival phone photo becomes the reference for departure (phone vs phone).
            cadet = s.get(Cadet, m.cadet_id)
            if m.embedding:
                cadet.arrival_embedding = m.embedding
                s.add(cadet)
    else:
        if att.check_out_time is None or t > att.check_out_time:
            att.check_out_time, att.check_out_time_source = t, src
    s.add(att)


def ingest_photo(s: Session, gallery: Gallery, path: Path, batch_type: str, school: str) -> dict:
    if s.exec(select(Photo).where(Photo.file_path == str(path))).first():
        return {"file": path.name, "skipped": "already processed"}

    photo = Photo(file_path=str(path), batch_type=batch_type, school=school,
                  exif_time=exif_time(path),
                  file_time=datetime.fromtimestamp(path.stat().st_mtime))
    if not photo.exif_time:
        photo.warning = "no EXIF time; using file time"
        if WHATSAPP_RE.match(path.name):
            photo.warning = "WhatsApp photo (no EXIF, compressed); resend original"
    img = faces.load_image(path)
    if img is None:
        photo.warning = "could not read image"
        s.add(photo)
        s.commit()
        return {"file": path.name, "faces": 0, "warning": photo.warning}

    img = faces.shrink(img)
    matches = analyze(s, gallery, img, photo, auto_apply=True)
    summary = {"file": path.name, "faces": len(matches), "auto": 0, "review": 0, "unknown": 0,
               "warning": photo.warning}
    for m in matches:
        summary[m.status] += 1
    return summary


def analyze(s: Session, gallery: Gallery, img, photo: Photo, auto_apply: bool) -> list[Match]:
    """Detect and match every face in `img`. With auto_apply=False (live desk), confident
    matches are stored as "suggested" and only recorded when the operator confirms."""
    found = faces.detect(img)
    photo.face_count = len(found)
    s.add(photo)
    s.commit()

    taken: set[int] = set()     # one cadet can't appear twice in the same photo
    matches = []
    for i, f in enumerate(found):
        r = match(gallery, f.embedding, photo.school, exclude=taken)
        crop_path = CROP_DIR / f"{photo.id}_{i}.jpg"
        faces.save_jpg(faces.crop(img, f.bbox), crop_path)
        status = r.status if auto_apply or r.status != "auto" else "suggested"
        m = Match(photo_id=photo.id, face_index=i, crop_path=str(crop_path),
                  embedding=to_blob(f.embedding), cadet_id=r.cadet_id,
                  score=round(r.score, 4), second_score=round(r.second_score, 4),
                  candidates=json.dumps(r.candidates), other_school=r.other_school,
                  status=status)
        s.add(m)
        if r.status == "auto":
            taken.add(r.cadet_id)
            if auto_apply:
                apply_match(s, m, photo)
        matches.append(m)
    s.commit()
    for m in matches:
        s.refresh(m)
    return matches


def ingest_folder(folder: Path, batch_type: str, school: str = "") -> dict:
    assert batch_type in ("arrival", "departure")
    init_db()
    paths = sorted(p for p in Path(folder).rglob("*") if p.suffix.lower() in IMAGE_EXT)
    totals = {"photos": len(paths), "faces": 0, "auto": 0, "review": 0, "unknown": 0, "warnings": []}
    with get_session() as s:
        gallery = Gallery.load(s, batch_type)
        for p in paths:
            r = ingest_photo(s, gallery, p, batch_type, school.upper())
            for k in ("faces", "auto", "review", "unknown"):
                totals[k] += r.get(k, 0)
            if r.get("warning"):
                totals["warnings"].append(f"{r['file']}: {r['warning']}")
    return totals


if __name__ == "__main__":
    folder, kind = Path(sys.argv[1]), sys.argv[2]
    print(ingest_folder(folder, kind, sys.argv[3] if len(sys.argv) > 3 else ""))
