"""Build a realistic test camp in test_data/ from the public LFW face benchmark.

LFW has several different photos of each person, so the form photo and the "phone" photo are
really different pictures. Names, schools and enrollment numbers are invented. LFW is adults
photographed by the press, so it exercises the system but does not calibrate it for cadets.

  curl -L -o lfw-funneled.tgz https://ndownloader.figshare.com/files/5976015 && tar xzf lfw-funneled.tgz
  python tools/make_test_data.py <path to lfw_funneled> [--cadets 300] [--strangers 40]

Writes master/ (PDFs), batches/ (photos), capture/ (photos for the desk) and truth.csv.
Photo filenames carry the expected answer; the matcher only ever sees the pixels.
"""
import argparse
import csv
import random
import shutil
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
import pymupdf  # noqa: E402
from PIL import Image  # noqa: E402

from backend.demo import make_pdf  # noqa: E402

OUT = ROOT / "test_data"
SCHOOLS = ["ZP HIGH SCHOOL BHUSAWAL", "NEW ENGLISH SCHOOL JALGAON", "SHIVAJI VIDYALAYA NASHIK",
           "M J COLLEGE JALGAON", "SARASWATI HIGH SCHOOL DHULE", "NUTAN MARATHA COLLEGE JALGAON"]
FIRST = ["AARAV", "ISHA", "ROHAN", "SNEHA", "OM", "PRIYA", "VEDANT", "ANUSHKA", "TEJAS", "RUTUJA",
         "SAHIL", "POOJA", "KUNAL", "NEHA", "ATHARV", "SAYALI", "YASH", "MRUNAL", "PRANAV", "GAURI"]
FATHER = ["SANJAY", "RAJESH", "VIVEK", "ANIL", "SURESH", "MAHESH", "DILIP", "PRAKASH", "NITIN", "SUNIL"]
LAST = ["PATIL", "DESHMUKH", "KULKARNI", "JADHAV", "PAWAR", "SHINDE", "CHAUDHARI", "BADHE", "MORE",
        "WAGH", "SONAWANE", "MAHAJAN", "BHOSALE", "GAIKWAD", "NIKAM"]
ARRIVE = datetime(2026, 10, 22, 8, 0)
DEPART = datetime(2026, 10, 31, 15, 0)


def passport(img: np.ndarray) -> np.ndarray:
    """Centre crop to passport proportions without stretching the face."""
    h, w = img.shape[:2]
    cw = int(h * 276 / 354)
    x = (w - cw) // 2
    return img[:, x:x + cw]


def phone(img: np.ndarray, rng: random.Random) -> np.ndarray:
    """Upscale and vary the exposure, like a different camera in different light."""
    big = cv2.resize(img, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
    return cv2.convertScaleAbs(big, alpha=rng.uniform(0.8, 1.15), beta=rng.uniform(-15, 15))


def save(img: np.ndarray, path: Path, when: datetime | None):
    path.parent.mkdir(parents=True, exist_ok=True)
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    if when:
        exif.get_ifd(0x8769)[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    pil.save(path, exif=exif, quality=90)


def edge_case_forms(folder: Path, sample: np.ndarray):
    """Forms the import must report as problems without crashing."""
    # Scanned: the whole page is an image, so there is no text layer to read.
    src = pymupdf.open(folder / "form_0000.pdf")
    pix = src[0].get_pixmap(dpi=150)
    doc = pymupdf.open()
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=pix)
    doc.save(folder / "EDGE_scanned.pdf")

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 80), "Enrollment Number: MH2026EDGE0001\nFull Name: NO PHOTO CADET\n"
                                         f"Institute(NCC): {SCHOOLS[0]}", fontsize=10)
    doc.save(folder / "EDGE_no_photo.pdf")

    make_pdf(folder / "EDGE_no_face.pdf", 9001, np.full((354, 276, 3), 210, np.uint8), SCHOOLS[0],
             "NO FACE CADET", "SOME FATHER")
    make_pdf(folder / "EDGE_blurred.pdf", 9002, cv2.GaussianBlur(sample, (0, 0), 25), SCHOOLS[0],
             "BLURRED CADET", "SOME FATHER")

    doc = pymupdf.open()
    doc.new_page().insert_text((72, 80), "This PDF is some other document.", fontsize=10)
    doc.save(folder / "EDGE_not_a_form.pdf")

    (folder / "EDGE_corrupt.pdf").write_bytes(b"%PDF-1.4 this file was cut off during copying")
    shutil.copy(folder / "form_0001.pdf", folder / "EDGE_duplicate_of_0001.pdf")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lfw", type=Path)
    ap.add_argument("--cadets", type=int, default=300)
    ap.add_argument("--strangers", type=int, default=40)
    ap.add_argument("--seed", type=int, default=7)
    args = ap.parse_args()
    rng = random.Random(args.seed)

    people = {p.name: sorted(p.glob("*.jpg")) for p in args.lfw.iterdir() if p.is_dir()}
    repeat = sorted(n for n, photos in people.items() if len(photos) >= 2)
    single = sorted(n for n, photos in people.items() if len(photos) == 1)
    rng.shuffle(repeat)
    rng.shuffle(single)
    if len(repeat) < args.cadets:
        sys.exit(f"only {len(repeat)} people have 2+ photos")

    if OUT.exists():
        shutil.rmtree(OUT)
    master, arrival, departure, capture = OUT / "master", OUT / "batches/arrival", OUT / "batches/departure", OUT / "capture"
    master.mkdir(parents=True)

    def read(p):
        return cv2.imread(str(p))

    rows, first_photo = [], None
    capture_every = 10      # every 10th cadet comes through the live desk rather than a batch
    for i, person in enumerate(repeat[:args.cadets]):
        photos = people[person][:]
        rng.shuffle(photos)
        school = SCHOOLS[i % len(SCHOOLS)]
        name = f"{FIRST[i % len(FIRST)]} {FATHER[i % len(FATHER)]} {LAST[i % len(LAST)]}"
        father = f"{FATHER[i % len(FATHER)]} {LAST[i % len(LAST)]}"
        regt = f"MH2026JDIA443{i:04d}"
        form_img = passport(read(photos[0]))
        first_photo = first_photo if first_photo is not None else form_img
        make_pdf(master / f"form_{i:04d}.pdf", i, form_img, school, name, father)

        arrive = phone(read(photos[1]), rng)
        depart = phone(read(photos[2 % len(photos)]), rng)
        when = ARRIVE + timedelta(minutes=rng.randint(0, 240))
        out_when = DEPART + timedelta(minutes=rng.randint(0, 120))
        slug = "".join(c if c.isalnum() else "_" for c in school)
        if i % capture_every == 0:
            save(arrive, capture / "arrival" / f"{regt}.jpg", None)
            save(depart, capture / "departure" / f"{regt}.jpg", None)
        else:
            save(arrive, arrival / slug / f"{regt}.jpg", when)
            save(depart, departure / f"{regt}.jpg", out_when)
        rows.append(dict(regimental_no=regt, name=name, father_name=father, school=school,
                         dob="01/01/2011", gender="Male", wing="Junior Division", study_in="9th",
                         via="capture" if i % capture_every == 0 else "batch"))
    edge_case_forms(master, first_photo)

    # People with no form at all: these must never be recorded as a cadet.
    for j, person in enumerate(single[:args.strangers]):
        img = phone(read(people[person][0]), rng)
        slug = "".join(c if c.isalnum() else "_" for c in SCHOOLS[j % len(SCHOOLS)])
        save(img, arrival / slug / f"STRANGER_{j:03d}.jpg", ARRIVE + timedelta(minutes=j))

    # Awkward photos in the first school's batch.
    slug = "".join(c if c.isalnum() else "_" for c in SCHOOLS[0])
    blank = np.full((960, 1280, 3), 200, np.uint8)
    save(blank, arrival / slug / "EDGE_no_face.jpg", ARRIVE)
    (arrival / slug / "EDGE_corrupt.jpg").write_bytes(b"\xff\xd8\xff not really a jpeg")
    # Forwarded over WhatsApp: no EXIF time and a WA filename.
    wa = phone(read(people[repeat[args.cadets]][0]), rng)
    save(wa, arrival / slug / "IMG-20261022-WA0007.jpg", None)
    # Cadet from another school standing in this school's queue (index 1 is the next school).
    other = phone(read(people[repeat[1]][1]), rng)
    save(other, arrival / slug / "OTHERSCHOOL_MH2026JDIA4430001.jpg", ARRIVE + timedelta(minutes=5))
    # Three cadets of this school in one frame (indices 6, 12, 18 are all school 0).
    trio = [cv2.resize(read(people[repeat[k]][1]), (500, 500)) for k in (6, 12, 18)]
    save(np.hstack(trio), arrival / slug / "GROUP_MH2026JDIA4430006_MH2026JDIA4430012_MH2026JDIA4430018.jpg",
         ARRIVE + timedelta(minutes=9))
    # Phone with a wrong clock: the departure photo claims a time before the cadet arrived.
    wrong = phone(read(people[repeat[7]][1]), rng)
    save(wrong, departure / "WRONGCLOCK_MH2026JDIA4430007.jpg", datetime(2026, 1, 1, 0, 0))

    with open(OUT / "truth.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} cadets, {sum(1 for _ in master.glob('*.pdf'))} PDFs, "
          f"{sum(1 for _ in (OUT / 'batches').rglob('*.jpg'))} batch photos, "
          f"{sum(1 for _ in capture.rglob('*.jpg'))} desk photos -> {OUT}")


if __name__ == "__main__":
    main()
