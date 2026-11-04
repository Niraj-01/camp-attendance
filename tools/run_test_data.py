"""Run the whole camp in test_data/ through the real API and score it against truth.csv.

Run: python tools/run_test_data.py     (after tools/make_test_data.py)
Uses its own database in test_data/run/, wiped each time. Exits non-zero if a check fails.
"""
import csv
import os
import shutil
import sys
import time
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT / "test_data"
RUN = OUT / "run"
if RUN.exists():
    shutil.rmtree(RUN)
RUN.mkdir(parents=True)
os.environ["CAMP_DATA"] = str(RUN)
os.environ["APP_PIN"] = "1234"

import pymupdf  # noqa: E402
from cryptography import x509  # noqa: E402
from cryptography.hazmat.primitives import hashes, serialization  # noqa: E402
from cryptography.hazmat.primitives.asymmetric import rsa  # noqa: E402
from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: E402
from cryptography.x509.oid import NameOID  # noqa: E402
from docx import Document  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from sqlmodel import select  # noqa: E402

from backend.app import app  # noqa: E402
from backend.config import AUTO_ACCEPT, AUTO_MARGIN, OUTPUT_DIR  # noqa: E402
from backend.db import Attendance, Cadet, Match, Photo, get_session  # noqa: E402

failures = []


def check(ok, label, detail=""):
    print(f"  {'PASS' if ok else 'FAIL'}  {label}{(': ' + str(detail)) if detail != '' else ''}")
    if not ok:
        failures.append(label)


def section(title):
    print(f"\n== {title}")


truth = {r["regimental_no"]: r for r in csv.DictReader(open(OUT / "truth.csv"))}
client = TestClient(app)

section("PIN gate")
check(client.get("/api/stats").status_code == 401, "API refused without PIN")
client.post("/api/login", data={"pin": "1234"})
check(client.get("/api/stats").status_code == 200, "API open after PIN")

section("Master import")
t = time.time()
m = client.post("/api/ingest/master", json={"folder": str(OUT / "master")}).json()
took = time.time() - t
print(f"  {m['total']} PDFs in {took:.0f}s ({took / m['total']:.2f}s each, ~{took / m['total'] * 3000 / 60:.0f} min for 3000)")
problems = {p["file"]: p["issue"] for p in m["problems"]}
for f, why in problems.items():
    print(f"    reported: {f}: {why}")
for f in ("EDGE_scanned.pdf", "EDGE_not_a_form.pdf", "EDGE_corrupt.pdf", "EDGE_no_photo.pdf", "EDGE_no_face.pdf"):
    check(f in problems, f"{f} reported as a problem")
with get_session() as s:
    cadets = {c.regimental_no: c for c in s.exec(select(Cadet)).all()}
check(all(r in cadets for r in truth), "every real form imported", f"{sum(r in cadets for r in truth)}/{len(truth)}")
wrong_fields = Counter()
for regt, row in truth.items():
    c = cadets.get(regt)
    for field in ("name", "father_name", "school", "dob", "gender", "wing", "study_in"):
        if c and getattr(c, field) != row[field]:
            wrong_fields[field] += 1
check(not wrong_fields, "all fields read correctly", dict(wrong_fields) or "")
missing_face = [r for r in truth if r in cadets and not cadets[r].face_embedding]
print(f"  info  forms where no face was found in a real photo: {len(missing_face)}")
ied = sorted(c.embedding_quality for c in cadets.values() if c.embedding_quality)
print(f"  info  eye distance in form photos: min {ied[0]:.0f}, median {ied[len(ied) // 2]:.0f} px")


def expected(path: str) -> list[str]:
    """Filenames carry the answer, e.g. MH..0012.jpg, GROUP_a_b_c.jpg, OTHERSCHOOL_a.jpg."""
    return [p for p in Path(path).stem.split("_") if p.startswith("MH2026")]


def score(batch_type: str, live: bool):
    """Score the main face of each photo: LFW pictures often have people in the background."""
    ids = {c.id: c.regimental_no for c in cadets.values()}
    out, wrong = Counter(), []
    with get_session() as s:
        for m, p in s.exec(select(Match, Photo).join(Photo).where(Photo.batch_type == batch_type, Photo.live == live)).all():
            name = Path(p.file_path).name
            want = expected(name)
            if name.startswith("WRONGCLOCK") or (m.face_index > 0 and not name.startswith("GROUP")):
                continue
            got = ids.get(m.cadet_id)
            kind = "stranger" if name.startswith("STRANGER") or name.startswith("IMG-") else "cadet"
            if m.status in ("auto", "suggested"):
                ok = got in want
                out[f"{kind}: accepted {'correctly' if ok else 'WRONGLY'}"] += 1
                if not ok:
                    wrong.append((name, got, m.score, m.second_score))
            elif m.status == "review":
                in_top = any(ids.get(c["cadet_id"]) in want for c in __import__("json").loads(m.candidates))
                out[f"{kind}: sent to review{' (right cadet in top 3)' if in_top else ''}"] += 1
            else:
                out[f"{kind}: not in master list"] += 1
    return out, wrong


section("Arrival batches (one per school)")
school_of = {"".join(c if c.isalnum() else "_" for c in s): s for s in {r["school"] for r in truth.values()}}
t = time.time()
warnings = []
n = 0
for folder in sorted((OUT / "batches/arrival").iterdir()):
    r = client.post("/api/ingest/batch", json={"folder": str(folder), "batch_type": "arrival",
                                               "school": school_of[folder.name]})
    check(r.status_code == 200, f"batch {folder.name}", "" if r.status_code == 200 else r.text[:200])
    if r.status_code == 200:
        warnings += r.json()["warnings"]
        n += r.json()["photos"]
print(f"  {n} photos in {time.time() - t:.0f}s")
for w in warnings:
    print(f"    warning: {w}")
check(any("WhatsApp" in w for w in warnings), "WhatsApp photo flagged")
check(any("could not read" in w for w in warnings), "corrupt photo flagged")
arrival_score, arrival_wrong = score("arrival", False)
for k, v in sorted(arrival_score.items()):
    print(f"    {k}: {v}")
for w in arrival_wrong:
    print(f"    WRONG: {w}")
check(not [w for w in arrival_wrong], "no cadet or stranger auto-accepted wrongly", len(arrival_wrong))

section("Group photo and other-school cadet")
with get_session() as s:
    rows = s.exec(select(Match, Photo).join(Photo)).all()
    ids = {c.id: c.regimental_no for c in cadets.values()}
    group = [m for m, p in rows if Path(p.file_path).name.startswith("GROUP")]
    want = expected(next(p.file_path for _, p in rows if Path(p.file_path).name.startswith("GROUP")))
    print(f"    group: {[(ids.get(m.cadet_id), m.status, round(m.score, 2)) for m in group]}")
    check(len(group) == 3, "all 3 faces found in group photo", len(group))
    other = [m for m, p in rows if Path(p.file_path).name.startswith("OTHERSCHOOL") and m.face_index == 0]
    print(f"    other school: {[(ids.get(m.cadet_id), m.status, m.other_school, round(m.score, 2)) for m in other]}")
    check(other and other[0].status == "review" and other[0].other_school and ids.get(other[0].cadet_id) == "MH2026JDIA4430001",
          "other-school cadet found and sent to review")

section("Capture desk (the live flow)")
desk = Counter()
desk_wrong = []
t = time.time()
photos = sorted((OUT / "capture/arrival").glob("*.jpg"))
for path in photos:
    regt = path.stem
    r = client.post("/api/capture", files={"image": (path.name, path.read_bytes(), "image/jpeg")},
                    data={"batch_type": "arrival", "school": truth[regt]["school"]}).json()
    if not r["faces"]:
        desk["no face found"] += 1
        continue
    face = r["faces"][0]
    top = face["candidates"][0] if face["candidates"] else None
    if face["status"] == "suggested":
        right = top["regimental_no"] == regt
        desk[f"match found, {'right' if right else 'WRONG'} cadet"] += 1
        if not right:
            desk_wrong.append((regt, top["regimental_no"], face["score"]))
    else:
        desk[face["status"]] += 1
    # The operator picks the true cadet: from the card, else by searching.
    found = client.get("/api/cadets/search", params={"q": regt}).json()[0]
    d = client.post(f"/api/review/{face['id']}", json={"action": "confirm", "cadet_id": found["id"], "reviewed_by": "test"}).json()
    if not d.get("excel", {}).get("ok"):
        desk["excel update failed"] += 1
print(f"  {len(photos)} captures, {(time.time() - t) / max(len(photos), 1):.2f}s each including the Excel rewrite")
for k, v in sorted(desk.items()):
    print(f"    {k}: {v}")
check(not desk_wrong, "desk never suggested the wrong cadet", desk_wrong or "")
check(desk["excel update failed"] == 0, "Excel updated on every confirmation")
ws = load_workbook(OUTPUT_DIR / "attendance.xlsx")["Attendance"]
xl = {r[1]: r for r in ws.iter_rows(min_row=2, values_only=True)}
done = [p.stem for p in photos if xl.get(p.stem) and xl[p.stem][9]]
check(len(done) == len(photos), "desk check-ins are in the Excel sheet", f"{len(done)}/{len(photos)}")

section("Officer clears the review queue")
review_right = review_rejected = 0
with get_session() as s:
    ids = {c.id: c.regimental_no for c in cadets.values()}
queue = client.get("/api/review", params={"limit": 5000}).json()


def is_background(match_id: int, file: str) -> bool:
    """Someone behind the cadet in an LFW picture, whom an officer would reject."""
    with get_session() as s:
        return s.get(Match, match_id).face_index > 0 and not file.startswith("GROUP")


for item in queue:
    want = [] if is_background(item["id"], item["file"]) else expected(item["file"])
    pick = next((c for c in item["candidates"] if c["regimental_no"] in want), None)
    if pick is None and want and not item["file"].startswith("GROUP"):
        pick = client.get("/api/cadets/search", params={"q": want[0]}).json()[0]
    if pick:
        client.post(f"/api/review/{item['id']}", json={"action": "confirm", "cadet_id": pick["id"], "reviewed_by": "test"})
        review_right += 1
    else:
        client.post(f"/api/review/{item['id']}", json={"action": "reject", "reviewed_by": "test"})
        review_rejected += 1
print(f"  {len(queue)} items: {review_right} confirmed, {review_rejected} rejected")
check(client.get("/api/stats").json()["pending_review"] == 0, "review queue empty")

section("Departure")
t = time.time()
d = client.post("/api/ingest/batch", json={"folder": str(OUT / "batches/departure"), "batch_type": "departure", "school": ""}).json()
print(f"  {d['photos']} photos in {time.time() - t:.0f}s")
check(any("WRONGCLOCK" in w and "outside the camp dates" in w for w in d["warnings"]), "wrong-clock photo flagged")
with get_session() as s:
    a = s.get(Attendance, cadets["MH2026JDIA4430007"].id)
    check(a.check_out_time and a.check_out_time.year == 2026 and a.check_out_time.month == 10,
          "wrong clock did not change the cadet's check-out", a.check_out_time)
departure_score, departure_wrong = score("departure", False)
for k, v in sorted(departure_score.items()):
    print(f"    {k}: {v}")
for w in departure_wrong:
    print(f"    WRONG: {w}")
check(not departure_wrong, "no departure auto-accepted wrongly", len(departure_wrong))
for path in sorted((OUT / "capture/departure").glob("*.jpg")):
    regt = path.stem
    r = client.post("/api/capture", files={"image": (path.name, path.read_bytes(), "image/jpeg")}, data={"batch_type": "departure"}).json()
    if r["faces"]:
        found = client.get("/api/cadets/search", params={"q": regt}).json()[0]
        client.post(f"/api/review/{r['faces'][0]['id']}", json={"action": "confirm", "cadet_id": found["id"]})
for item in client.get("/api/review", params={"limit": 5000}).json():
    want = [] if is_background(item["id"], item["file"]) else expected(item["file"])
    if want:
        pick = client.get("/api/cadets/search", params={"q": want[0]}).json()[0]
        client.post(f"/api/review/{item['id']}", json={"action": "confirm", "cadet_id": pick["id"]})
    else:
        client.post(f"/api/review/{item['id']}", json={"action": "reject"})

section("Attendance sanity")
with get_session() as s:
    atts = s.exec(select(Attendance)).all()
ids = {c.id: c.regimental_no for c in cadets.values()}
bad_days = [(ids[a.cadet_id], a.days_present, str(a.check_in_time), str(a.check_out_time)) for a in atts if a.check_in_time and a.days_present < 1]
for b in bad_days[:5]:
    print(f"    bad days: {b}")
check(not bad_days, "nobody has zero or negative days", len(bad_days))
print(f"  info  checked in {sum(1 for a in atts if a.check_in_time)}, completed {sum(1 for a in atts if a.status == 'completed')} of {len(cadets)} imported")
stray = [ids[a.cadet_id] for a in atts if ids[a.cadet_id] not in truth]
print(f"  info  edge-case cadets recorded by mistake: {stray or 'none'}")

section("Exports")
for kind in ("excel", "word"):
    check(client.post(f"/api/export/{kind}").status_code == 200, f"{kind} export")
wb = load_workbook(OUTPUT_DIR / "attendance.xlsx")
check(wb.sheetnames == ["Summary", "Attendance", "Exceptions"], "Excel sheets", wb.sheetnames)
summary = list(wb["Summary"].iter_rows(values_only=True))
print(f"    {summary[-1]}")
check(summary[-1][1] == len(cadets), "Summary total matches cadets", summary[-1][1])
doc = Document(OUTPUT_DIR / "reported_cadets.docx")
rolled = sum(len(t.rows) - 1 for t in doc.tables)
check(rolled == sum(1 for a in atts if a.check_in_time), "Word roll lists everyone who reported", rolled)
exceptions = Counter(str(r[0]).split(":")[0] for r in wb["Exceptions"].iter_rows(min_row=2, values_only=True))
print(f"    exceptions: {exceptions}")
with get_session() as s:
    routine = len(s.exec(select(Match).where(Match.status == "accepted")).all())
    by_hand = len(s.exec(select(Match).where(Match.status == "confirmed")).all())
print(f"  info  desk suggestions clicked (routine): {routine}, officer chose the cadet: {by_hand}")
check(exceptions["confirmed by hand"] == by_hand and routine > 0, "routine desk clicks stay out of Exceptions")

section("Certificates and signing")
t = time.time()
g = client.post("/api/export/certificates").json()
print(f"  {g['generated']} generated in {time.time() - t:.1f}s")
key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "TEST CO")])
cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number()).not_valid_before(datetime.now() - timedelta(days=1))
        .not_valid_after(datetime.now() + timedelta(days=30)).sign(key, hashes.SHA256()))
pfx = RUN / "test.pfx"
pfx.write_bytes(pkcs12.serialize_key_and_certificates(b"co", key, cert, None, serialization.BestAvailableEncryption(b"test")))
t = time.time()
r = client.post("/api/sign", json={"mode": "pfx", "path": str(pfx), "secret": "test"}).json()
took = time.time() - t
print(f"  {r['signed']} signed in {took:.1f}s, {len(r['failed'])} failed")
check(r["signed"] == g["generated"] and not r["failed"], "every certificate signed")
with get_session() as s:
    atts = s.exec(select(Attendance).where(Attendance.signed_at != None)).all()  # noqa: E711
    serials = [a.serial_no for a in atts]
check(len(set(serials)) == len(serials), "serial numbers unique")
check(all(pymupdf.open(a.certificate_path).get_sigflags() > 0 for a in atts), "signatures present in the PDFs")

section("Threshold check: arrival main faces, what each setting would have done")
with get_session() as s:
    rows = [(m, p) for m, p in s.exec(select(Match, Photo).join(Photo).where(Photo.batch_type == "arrival", Photo.live == False, Match.face_index == 0)).all()  # noqa: E712
            if not Path(p.file_path).name.startswith(("EDGE", "GROUP"))]
print("  accept  margin | cadets accepted | wrongly accepted | strangers accepted")
import json  # noqa: E402
ids = {c.id: c.regimental_no for c in cadets.values()}
for acc, mar in [(0.30, 0.05), (0.35, 0.08), (0.40, 0.08), (AUTO_ACCEPT, AUTO_MARGIN), (0.50, 0.08), (0.55, 0.10)]:
    ok = wrong = stranger = total = 0
    for m, p in rows:
        name = Path(p.file_path).name
        cands = json.loads(m.candidates)
        top = cands[0] if cands else None
        hit = top and top["score"] >= acc and top["score"] - (cands[1]["score"] if len(cands) > 1 else 0) >= mar
        if name.startswith(("STRANGER", "IMG-")):
            stranger += bool(hit)
            continue
        total += 1
        if hit:
            if ids.get(top["cadet_id"]) in expected(name):
                ok += 1
            else:
                wrong += 1
    print(f"   {acc:.2f}    {mar:.2f}  |   {ok}/{total} ({ok / max(total, 1):.0%})  |  {wrong}  |  {stranger}")

print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} CHECK(S) FAILED: ' + '; '.join(failures)}")
print(f"Outputs: {OUTPUT_DIR}")
sys.exit(1 if failures else 0)
