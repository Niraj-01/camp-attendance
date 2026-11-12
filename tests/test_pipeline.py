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
from backend.demo import SCHOOLS, make_pdf  # noqa: E402
from backend.config import BATCH_DIR, MASTER_DIR  # noqa: E402
from backend.db import Attendance, Cadet, Match, Photo, get_session  # noqa: E402
from backend.exports import certificate, excel, sign, word  # noqa: E402
from sqlmodel import select  # noqa: E402

SAMPLES = Path(insightface.__file__).parent / "data" / "images"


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
    print("certs:", certificate.generate_all())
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


def test_certificate_template_is_intact():
    """The official design stays exactly in place: 7 x 10.5 in, with its lines where printed."""
    from backend.config import CERT_TEMPLATE
    page = pymupdf.open(CERT_TEMPLATE)[0]
    assert (page.rect.width, page.rect.height) == (504, 756)
    words = {w[4]: w for w in page.get_text("words")}
    for word, y in (("Regimental", 294), ("Participated", 503), ("Satisfactory/Good/Very", 589), ("Dated", 697),
                    ("Commandant/CO", 653)):
        assert word in words and abs((words[word][1] + words[word][3]) / 2 - y) < 8, (word, words.get(word))
    # What the camp settings fill in must not be left in the design.
    assert not {"BHUSAWAL", "OCT", "2026", "18/2026-27/"} & set(words)


def test_certificate_fields_stay_on_their_lines():
    from backend.exports.certificate import FIELDS, render
    long = "VERY LONG INSTITUTE NAME " * 8
    c = Cadet(regimental_no="LONG-1", name=long, father_name=long, school=long, unit=long)
    page = pymupdf.open(render(c, "18/2026-27/0001", "Good"))[0]
    for word in page.get_text("words"):
        if word[4] in ("VERY", "INSTITUTE") and word[1] > 280:
            assert word[2] <= max(f[1] for f in FIELDS.values()) + 1, word


def test_camp_settings_reach_everything():
    from fastapi.testclient import TestClient
    from backend import app as web
    from backend.config import CAMP, CAMP_FILE
    from backend.exports.certificate import file_name
    client = TestClient(web.app)
    before = dict(CAMP)
    form = {**client.get("/api/settings").json(), "name": "Annual Training Camp", "number": "7", "unit": "19 MAH BN",
            "place": "nashik", "start": "2026-12-03", "end": "2026-12-12", "report_time": "08:30",
            "cert_date": "2026-12-14", "serial_prefix": "19/2026-27", "first_serial": 50, "default_rank": "SGT"}

    with get_session() as s:
        cadet = Cadet(regimental_no="SETTINGS1", name="SETTINGS CADET", school="S")
        s.add(cadet)
        s.commit()
        s.refresh(cadet)
        cid = cadet.id
        s.add(Attendance(cadet_id=cid, status="completed", check_in_time=datetime(2026, 12, 3), check_out_time=datetime(2026, 12, 12)))
        s.commit()
    try:
        old_path, _ = certificate.generate_one(cid)
        for bad, why in (({"end": "2026-12-01"}, "before"), ({"place": " "}, "empty"), ({"start": ""}, "date"), ({"first_serial": 0}, "1 or more")):
            r = client.post("/api/settings", json={**form, **bad})
            assert r.status_code == 422 and why in r.json()["detail"], r.text
        assert CAMP["place"] == before["place"], "a rejected form must not change anything"

        r = client.post("/api/settings", json=form).json()
        assert r["camp"]["place"] == "NASHIK" and r["camp"]["from"] == "03 DEC 2026" and r["camp"]["serial_prefix"] == "19/2026-27/"
        assert r["cleared"] >= 1 and not Path(old_path).exists(), "stale certificates must not be left to sign"
        assert CAMP_FILE.exists() and client.get("/api/settings").json()["start"] == "2026-12-03"

        path, name = certificate.generate_one(cid)
        with get_session() as s:
            att = s.get(Attendance, cid)
            assert att.serial_no.startswith("19/2026-27/") and name == file_name(s.get(Cadet, cid))
            assert s.get(Cadet, cid).unit == ""
        text = pymupdf.open(path)[0].get_text()
        for expected in ("NASHIK", "03 DEC 2026", "12 DEC 2026", "14 DEC 2026", "19 MAH BN", "SGT"):
            assert expected in text, expected
        assert "BHUSAWAL" not in text and "OCT" not in text

        assert ingest_batch.in_camp_dates(datetime(2026, 12, 5)) and not ingest_batch.in_camp_dates(datetime(2026, 10, 25))
        assert client.get("/api/settings/preview").headers["content-type"] == "application/pdf"
        assert "ANNUAL TRAINING CAMP-7 AT NASHIK" in " ".join(p.text for p in __import__("docx").Document(word.export()).paragraphs)
    finally:
        CAMP.clear()
        CAMP.update(before)
        CAMP_FILE.unlink(missing_ok=True)
        with get_session() as s:
            s.delete(s.get(Attendance, cid))
            s.delete(s.get(Cadet, cid))
            s.commit()


def test_new_camp_starts_from_zero():
    from fastapi.testclient import TestClient
    from unittest import mock
    from backend import app as web, new_camp
    from backend.config import CAMP, DATA
    client = TestClient(web.app)
    with get_session() as s:
        s.add(Cadet(regimental_no="OLDCAMP1", name="OLD CAMP CADET"))
        s.commit()
    (MASTER_DIR / "old_form.pdf").write_bytes(b"old")
    cadets = client.get("/api/stats").json()["cadets"]
    assert cadets >= 1

    assert client.post("/api/camp/new", json={"confirm": "yes"}).status_code == 422
    assert client.get("/api/stats").json()["cadets"] == cadets

    # A file open in Excel stops the move part way: everything must go back as it was.
    real, calls = new_camp.os.replace, []
    def fail_third(src, dst):
        calls.append(src)
        if len(calls) == 3:
            raise PermissionError("in use")
        real(src, dst)
    before = sorted((DATA / "archive").iterdir()) if (DATA / "archive").exists() else []
    with mock.patch.object(new_camp.os, "replace", fail_third):
        assert client.post("/api/camp/new", json={"confirm": "new camp"}).status_code == 409
    stats = client.get("/api/stats").json()
    assert stats["cadets"] == cadets and (MASTER_DIR / "old_form.pdf").exists()
    assert (sorted((DATA / "archive").iterdir()) if (DATA / "archive").exists() else []) == before

    place = CAMP["place"]
    r = client.post("/api/camp/new", json={"confirm": "NEW CAMP"})
    assert r.status_code == 200, r.text
    stats = client.get("/api/stats").json()
    assert (stats["cadets"], stats["checked_in"], stats["checked_out"], stats["photos"], stats["pending_review"]) == (0, 0, 0, 0, 0)
    assert stats["camp"]["place"] == place, "settings carry over"
    assert not list(MASTER_DIR.iterdir()) and client.get("/api/schools/progress").json() == []
    archive = Path(r.json()["archive"])
    assert (archive / "camp.db").exists() and (archive / "master" / "old_form.pdf").exists()
    with get_session() as s:    # the new camp works
        s.add(Cadet(regimental_no="NEWCAMP1", name="NEW CAMP CADET"))
        s.commit()
    assert client.get("/api/stats").json()["cadets"] == 1


def test_wrong_clock_is_not_recorded():
    """A phone with a wrong date can't create a check-in or negative days."""
    with get_session() as s:
        c = Cadet(regimental_no="CLOCKTEST", name="CLOCK TEST")
        s.add(c)
        s.commit()
        s.refresh(c)
        m = Match(photo_id=0, face_index=0, cadet_id=c.id, status="confirmed")
        new_photo = lambda kind, when: Photo(file_path=f"{kind}{when}", batch_type=kind, exif_time=when)

        p = new_photo("arrival", datetime(2026, 1, 1))
        ingest_batch.apply_match(s, m, p)
        assert s.get(Attendance, c.id) is None and "outside the camp dates" in p.warning

        ingest_batch.apply_match(s, m, new_photo("arrival", datetime(2026, 10, 25, 9, 0)))
        s.flush()
        p = new_photo("departure", datetime(2026, 10, 24, 9, 0))
        ingest_batch.apply_match(s, m, p)
        att = s.get(Attendance, c.id)
        assert att.check_out_time is None and "before check-in" in p.warning and att.days_present == 1
        s.rollback()


def test_client_requests():
    """Hand-added cadet with a form, rank, certificates from arrival, signature image, serial order,
    photo folder upload and the previous camps list."""
    from fastapi.testclient import TestClient
    from backend import app as web
    from backend.config import SIGNATURE_PATH
    from backend.exports.certificate import SIGNATURE_BOX
    from backend.exports.sign import STAMP_BOX_BELOW
    client = TestClient(web.app)
    group = faces.load_image(SAMPLES / "t1.jpg")
    found = faces.detect(group)
    jpg = lambda i: cv2.imencode(".jpg", faces.crop(group, found[i].bbox, pad=0.6))[1].tobytes()

    # Add by hand with every detail; the rank must be one of the list.
    details = {"name": "hand added", "father_name": "his father", "school": "hand school", "rank": "SGT",
               "dob": "2010-05-04", "gender": "Male", "mobile": "98765 43210", "study_in": "9th",
               "wing": "Junior Division", "reason": "Late enrolment: came on day 2"}
    assert client.post("/api/cadets", data={**details, "rank": "MAJOR"},
                       files={"image": ("a.jpg", jpg(0), "image/jpeg")}).status_code == 422
    r = client.post("/api/cadets", data=details, files={"image": ("a.jpg", jpg(0), "image/jpeg")})
    assert r.status_code == 200, r.text
    cid, regt = r.json()["cadet"]["id"], r.json()["cadet"]["regimental_no"]
    assert regt.startswith("MANUAL-")
    form = client.get(r.json()["form"])
    assert form.headers["content-type"] == "application/pdf"
    text = pymupdf.open(stream=form.content)[0].get_text()
    for expected in ("HAND ADDED", "HIS FATHER", "Rank: SGT", "04/05/2010", "9876543210", "Late enrolment"):
        assert expected in text, expected
    # Importing the master folder again reads the form back without losing anything.
    ingest_master.ingest_folder()
    with get_session() as s:
        c = s.get(Cadet, cid)
        assert (c.rank, c.father_name, c.wing, c.mobile, c.study_in) == ("SGT", "HIS FATHER", "Junior Division", "9876543210", "9th")

    # A certificate on any day after arrival, with the cadet's own rank; none before arrival.
    assert client.get(f"/api/certificates/{cid}/download").status_code == 409
    other = client.post("/api/cadets", data={"name": "second hand", "father_name": "f", "school": "hand school"},
                        files={"image": ("b.jpg", jpg(1), "image/jpeg")}).json()["cadet"]["id"]
    with get_session() as s:      # the second cadet arrived first
        s.add(Attendance(cadet_id=cid, check_in_time=datetime(2026, 10, 23, 9)))
        s.add(Attendance(cadet_id=other, check_in_time=datetime(2026, 10, 22, 9)))
        s.commit()
    page = pymupdf.open(stream=client.get(f"/api/certificates/{cid}/download").content)[0]
    assert "SGT" in page.get_text()
    in_box = lambda page: [i for i in page.get_image_info() if pymupdf.Rect(SIGNATURE_BOX).contains(pymupdf.Rect(i["bbox"]))]
    assert not in_box(page)
    page = pymupdf.open(stream=client.get(f"/api/certificates/{cid}/download?rank=JUO").content)[0]
    assert "JUO" in page.get_text()
    assert client.get(f"/api/certificates/{cid}/download?rank=COL").status_code == 409

    # Signature image: needed before printing it, white paper removed, placed above Camp Commandant/CO.
    assert client.get(f"/api/certificates/{cid}/download?signature=true").status_code == 409
    paper = np.full((300, 800, 3), 235, np.uint8)
    cv2.putText(paper, "Signed", (60, 200), cv2.FONT_HERSHEY_SCRIPT_COMPLEX, 4, (120, 30, 20), 6)
    r = client.post("/api/signature", files={"image": ("s.jpg", cv2.imencode(".jpg", paper)[1].tobytes(), "image/jpeg")})
    assert r.status_code == 200, r.text
    sig = Image.open(SIGNATURE_PATH)
    assert sig.mode == "RGBA" and sig.getpixel((0, 0))[3] == 0 and sig.width < 800, "paper made see-through and trimmed"
    blank = cv2.imencode(".jpg", np.full((100, 100, 3), 250, np.uint8))[1].tobytes()
    assert client.post("/api/signature", files={"image": ("w.jpg", blank, "image/jpeg")}).status_code == 400
    page = pymupdf.open(stream=client.get(f"/api/certificates/{cid}/download?signature=true").content)[0]
    assert len(in_box(page)) == 1
    with get_session() as s:
        assert s.get(Attendance, cid).with_signature
    sign.sign_all(_test_signer())
    with get_session() as s:
        signed = pymupdf.open(s.get(Attendance, cid).certificate_path)
        widget = next(signed[0].widgets())
        assert abs(widget.rect.y1 - (756 - STAMP_BOX_BELOW[1])) < 1, "DSC stamp sits below the signature image"
    assert client.get(f"/api/certificates/{cid}/download?rank=CDT").status_code == 409, "signed: rank fixed"
    assert client.delete("/api/signature").json()["ok"] and not SIGNATURE_PATH.exists()

    # Generate all: the cadet who arrived first gets the lower new serial.
    with get_session() as s:
        s.add(Cadet(regimental_no="LATE1", name="LATE ARRIVAL"))
        s.add(Cadet(regimental_no="EARLY1", name="EARLY ARRIVAL"))
        s.commit()
        late = s.exec(select(Cadet).where(Cadet.regimental_no == "LATE1")).one().id
        early = s.exec(select(Cadet).where(Cadet.regimental_no == "EARLY1")).one().id
        s.add(Attendance(cadet_id=late, check_in_time=datetime(2026, 10, 25, 9)))
        s.add(Attendance(cadet_id=early, check_in_time=datetime(2026, 10, 21, 9)))
        s.commit()
    r = client.post("/api/certificates/generate").json()
    assert r["generated"] >= 3 and "not_reported" in r
    with get_session() as s:
        serial = lambda i: int(s.get(Attendance, i).serial_no.rsplit("/", 1)[-1])
        assert serial(early) < serial(late) and serial(other) < serial(late)
    assert client.post("/api/certificates/generate?signature=true").status_code == 409
    row = next(c for c in client.get("/api/certificates/candidates?q=HAND ADDED").json() if c["id"] == cid)
    assert row["ready"] and row["rank"] == "JUO" and row["manual_form"]

    # Settings: rank from the list only.
    settings = client.get("/api/settings").json()
    assert client.post("/api/settings", json={**settings, "default_rank": "MAJOR"}).status_code == 422

    # Browse for a folder of photos: only the photos are kept, then matched.
    r = client.post("/api/batch/upload", data={"batch_type": "arrival", "school": "", "folder": "Day 1 / phone"},
                    files=[("files", ("p1.jpg", jpg(2), "image/jpeg")), ("files", ("notes.txt", b"x", "text/plain"))])
    assert r.status_code == 200 and r.json()["photos"] == 1, r.text
    assert any(d.name.startswith("Day_1_phone_arrival_") for d in BATCH_DIR.iterdir())
    assert client.post("/api/batch/upload", data={"batch_type": "arrival"},
                       files=[("files", ("notes.txt", b"x", "text/plain"))]).status_code == 400

    # Reset: the old camp shows under Previous camps with its sheet and certificates.
    assert client.post("/api/camp/new", json={"confirm": "NEW CAMP"}).status_code == 200
    camps = client.get("/api/archives").json()
    latest = camps[0]
    assert latest["cadets"] >= 4 and latest["certificates"] >= 3 and latest["has_excel"], latest
    xlsx = client.get(f"/api/archives/{latest['id']}/excel")
    assert xlsx.status_code == 200 and xlsx.content[:2] == b"PK"
    import io, zipfile, openpyxl
    sheet = openpyxl.load_workbook(io.BytesIO(xlsx.content))["Attendance"]
    head = [c.value for c in sheet[1]]
    assert "Rank" in head and "Certificate serial" in head
    certs = zipfile.ZipFile(io.BytesIO(client.get(f"/api/archives/{latest['id']}/certificates").content))
    assert len(certs.namelist()) >= 3
    assert client.get("/api/archives/..%2F..%2Fetc/excel").status_code == 404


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
