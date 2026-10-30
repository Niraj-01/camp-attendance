"""End-to-end smoke test on synthetic data: fake NIS PDFs built from InsightFace's sample
group photo, an arrival batch, a departure batch, then all exports and a test signature.

Run: python -m pytest tests -s   (or: python tests/test_pipeline.py)
Real threshold tuning still needs real PDFs + real phone photos.
"""
import os
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np

TMP = Path(tempfile.mkdtemp(prefix="camp_test_"))
os.environ["CAMP_DATA"] = str(TMP)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import insightface  # noqa: E402
import pymupdf  # noqa: E402
from PIL import Image  # noqa: E402

from backend import faces, ingest_batch, ingest_master  # noqa: E402
from backend.config import BATCH_DIR, MASTER_DIR  # noqa: E402
from backend.db import Attendance, Cadet, Match, get_session  # noqa: E402
from backend.exports import certificate, excel, sign, word  # noqa: E402
from sqlmodel import select  # noqa: E402

SAMPLES = Path(insightface.__file__).parent / "data" / "images"
SCHOOLS = ["ZP HIGH SCHOOL BHUSAWAL", "NEW ENGLISH SCHOOL JALGAON"]


def make_pdf(path: Path, i: int, photo: np.ndarray, school: str):
    """Mimic the NIS layout: header, photo top-left, NCC logo second, label: value text."""
    ok, jpg = cv2.imencode(".jpg", cv2.resize(photo, (276, 354)), [cv2.IMWRITE_JPEG_QUALITY, 70])
    logo = np.full((120, 120, 3), (40, 40, 160), np.uint8)
    _, logo_png = cv2.imencode(".png", logo)
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(40, 60, 178, 237), stream=jpg.tobytes())
    page.insert_image(pymupdf.Rect(480, 40, 540, 100), stream=logo_png.tobytes())
    lines = ["NCC Enrollment Form - 18 Mah BN Jalgaon",
             f"Enrollment Number: MH2026JDIA443{i:04d}",
             f"Full Name: Test Cadet {chr(65 + i)}",
             "Father's Name:",                    # value on the next line, as Chrome tables print
             f"Father {chr(65 + i)}",
             "Gender: Male", "Date of Birth: 01/01/2011",
             f"Institute(NCC): {school}", "Wing: Junior Division", "Study in: 9th",
             "Bank Account: 000000 (must not be imported)"]
    page.insert_text((200, 80), "\n".join(lines), fontsize=10)
    doc.save(path)


def save_with_exif(img: np.ndarray, path: Path, when: datetime):
    pil = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    exif = Image.Exif()
    exif.get_ifd(0x8769)[36867] = when.strftime("%Y:%m:%d %H:%M:%S")
    pil.save(path, exif=exif, quality=92)


def test_pipeline():
    group = faces.load_image(SAMPLES / "t1.jpg")
    found = faces.detect(group)
    assert len(found) >= 4, "sample group photo should have several faces"

    # Master: one PDF per face; leave the last face out to act as an unknown visitor.
    enrolled = found[:-1]
    for i, f in enumerate(enrolled):
        make_pdf(MASTER_DIR / f"form_{i}.pdf", i, faces.crop(group, f.bbox, pad=0.6), SCHOOLS[i % 2])
    m = ingest_master.ingest_folder()
    print("master:", m)
    assert m["added"] == len(enrolled), m

    with get_session() as s:
        c = s.exec(select(Cadet)).first()
        assert c.unit.startswith("18 MAH BN")
        assert c.father_name.startswith("FATHER"), c.father_name
        assert c.face_embedding and c.embedding_quality > 0

    _capture_desk(group, enrolled[0], found[-1])

    # Arrival: one group photo (upscaled like a phone shot) for school 0, plus a WhatsApp file.
    arr = BATCH_DIR / "arrival_school0"
    arr.mkdir()
    big = cv2.resize(group, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    save_with_exif(big, arr / "IMG_0001.jpg", datetime(2026, 10, 22, 9, 15))
    shutil.copy(SAMPLES / "Tom_Hanks_54745.png", arr / "IMG-20261022-WA0001.jpg")
    a = ingest_batch.ingest_folder(arr, "arrival", SCHOOLS[0])
    print("arrival:", a)

    with get_session() as s:
        # Hand-confirm anything sent to review with the top candidate (simulates the officer).
        for mt in s.exec(select(Match).where(Match.status == "review")).all():
            mt.status = "confirmed"
            ingest_batch.apply_match(s, mt, s.get(ingest_batch.Photo, mt.photo_id))
            s.add(mt)
        s.commit()
        checked_in = s.exec(select(Attendance).where(Attendance.check_in_time != None)).all()  # noqa: E711
        assert len(checked_in) == len(enrolled), f"{len(checked_in)} of {len(enrolled)} checked in"
        assert all(x.check_in_time == datetime(2026, 10, 22, 9, 15) for x in checked_in)
        assert sum(1 for c in s.exec(select(Cadet)).all() if c.arrival_embedding) == len(enrolled)

    # Departure: mirrored, darker photo nine days later, matched against the arrival photos.
    dep = BATCH_DIR / "departure_all"
    dep.mkdir()
    darker = cv2.convertScaleAbs(cv2.flip(big, 1), alpha=0.8, beta=-10)
    save_with_exif(darker, dep / "IMG_0900.jpg", datetime(2026, 10, 31, 16, 0))
    d = ingest_batch.ingest_folder(dep, "departure")
    print("departure:", d)
    assert d["auto"] >= len(enrolled) - 1, d

    with get_session() as s:
        done = [x for x in s.exec(select(Attendance)).all() if x.status == "completed"]
        assert done and all(x.days_present == 10 for x in done)

    print("word:", word.export())
    print("excel:", excel.export())
    print("certs:", certificate.generate())
    signer = _test_signer()
    print("sign:", sign.sign_all(signer, location="BHUSAWAL"))
    with get_session() as s:
        att = s.exec(select(Attendance).where(Attendance.signed_at != None)).first()  # noqa: E711
        assert att and pymupdf.open(att.certificate_path).get_sigflags() > 0
    print("output in", TMP)


def _capture_desk(group, cadet_face, stranger_face):
    """Webcam/phone flow: capture -> suggestion -> operator confirms -> time + Excel."""
    from fastapi.testclient import TestClient
    from openpyxl import load_workbook
    from backend.app import app
    from backend.config import OUTPUT_DIR

    client = TestClient(app)
    shot = lambda f: cv2.imencode(".jpg", cv2.resize(faces.crop(group, f.bbox, pad=1.0), None, fx=3, fy=3))[1].tobytes()

    r = client.post("/api/capture", files={"image": ("cam.jpg", shot(cadet_face), "image/jpeg")},
                    data={"batch_type": "arrival", "school": SCHOOLS[0]}).json()
    assert len(r["faces"]) == 1, r
    face = r["faces"][0]
    assert face["status"] == "suggested", face
    top = face["candidates"][0]
    assert top["regimental_no"].endswith("0000") and top["checked_in"] is None
    with get_session() as s:      # nothing recorded until the operator clicks
        assert s.get(Attendance, top["id"]) is None

    d = client.post(f"/api/review/{face['id']}", json={"action": "confirm", "cadet_id": top["id"]}).json()
    assert d["recorded"] and d["excel"]["ok"], d
    assert client.post(f"/api/review/{face['id']}", json={"action": "confirm", "cadet_id": top["id"]}).status_code == 409
    with get_session() as s:
        att = s.get(Attendance, top["id"])
        assert att.check_in_time_source == "live"
    ws = load_workbook(OUTPUT_DIR / "attendance.xlsx")["Attendance"]
    row = next(r for r in ws.iter_rows(values_only=True) if r[1] == top["regimental_no"])
    assert row[9] and "file time" not in row[9], row

    r = client.post("/api/capture", files={"image": ("cam.jpg", shot(stranger_face), "image/jpeg")},
                    data={"batch_type": "arrival", "school": ""}).json()
    assert r["faces"][0]["status"] == "unknown", r
    assert client.post(f"/api/review/{r['faces'][0]['id']}", json={"action": "unknown"}).json()["ok"]

    blank = cv2.imencode(".jpg", np.full((480, 640, 3), 200, np.uint8))[1].tobytes()
    assert client.post("/api/capture", files={"image": ("x.jpg", blank, "image/jpeg")}).json()["faces"] == []
    print("capture desk: ok")


def _test_signer():
    """Self-signed certificate standing in for the CO's DSC."""
    from datetime import timedelta
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives.serialization import pkcs12
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TEST CO 18 MAH BN")])
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(datetime.now() - timedelta(days=1))
            .not_valid_after(datetime.now() + timedelta(days=30))
            .sign(key, hashes.SHA256()))
    pfx = TMP / "test_co.pfx"
    pfx.write_bytes(pkcs12.serialize_key_and_certificates(
        b"co", key, cert, None, serialization.BestAvailableEncryption(b"test")))
    return sign.pkcs12_signer(str(pfx), "test")


if __name__ == "__main__":
    test_pipeline()
