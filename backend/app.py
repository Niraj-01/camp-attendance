"""FastAPI app. Run: uvicorn backend.app:app --port 8000, then open http://localhost:8000"""
import hashlib
import hmac
import json
import os
import threading
import zipfile
import re
from datetime import date, datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import func, select

from . import faces, ingest_batch, ingest_master, manual_form, new_camp
from .config import (ARCHIVE_DIR, BATCH_DIR, CAMP, CAPTURE_DIR, MASTER_DIR, OUTPUT_DIR, RANKS, SIGNATURE_PATH,
                     save_camp)
from .db import Attendance, Cadet, Match, Photo, get_session, init_db
from .exports import certificate, excel, sign, word
from .exports import signature as signature_file
from .matcher import Gallery

app = FastAPI(title="Cadet Camp Attendance")
init_db()
STATIC = Path(__file__).parent / "static"

# Set APP_PIN whenever the app is reachable by anyone other than this laptop.
APP_PIN = os.environ.get("APP_PIN", "")
_PIN_TOKEN = hmac.new(APP_PIN.encode(), b"camp-attendance", hashlib.sha256).hexdigest()
OPEN_PATHS = {"/login.html", "/api/login"}


@app.middleware("http")
async def pin_gate(request: Request, call_next):
    if not APP_PIN or request.url.path in OPEN_PATHS or request.url.path.startswith("/assets/"):
        return await call_next(request)
    if hmac.compare_digest(request.cookies.get("camp_pin", ""), _PIN_TOKEN):
        return await call_next(request)
    if request.url.path.startswith(("/api/", "/files/")):
        return JSONResponse({"detail": "PIN required"}, status_code=401)
    return RedirectResponse("/login.html")


@app.middleware("http")
async def always_fresh_pages(request: Request, call_next):
    """Make browsers check for a new version, so nobody is left on an old page after an update."""
    response = await call_next(request)
    path = request.url.path
    if path == "/" or path.endswith(".html") or path.startswith("/assets/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.post("/api/login")
def login(request: Request, pin: str = Form(...)):
    if not APP_PIN or not hmac.compare_digest(pin, APP_PIN):
        return RedirectResponse("/login.html?wrong=1", status_code=303)
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie("camp_pin", _PIN_TOKEN, max_age=12 * 3600, httponly=True, samesite="lax",
                    secure=request.headers.get("x-forwarded-proto", request.url.scheme) == "https")
    return resp

PENDING = ["suggested", "review", "unknown"]

# Embeddings are loaded once per batch type and reloaded only when they change
# (master import, or a confirmed arrival that sets the departure reference).
_galleries: dict[str, Gallery] = {}
_gallery_lock = threading.Lock()


def gallery(s, batch_type: str) -> Gallery:
    with _gallery_lock:
        if batch_type not in _galleries:
            _galleries[batch_type] = Gallery.load(s, batch_type)
        return _galleries[batch_type]


def invalidate_galleries():
    with _gallery_lock:
        _galleries.clear()


_excel_lock = threading.Lock()


def refresh_excel() -> dict:
    """Rewrite attendance.xlsx so it always reflects the latest confirmations."""
    with _excel_lock:
        try:
            return {"ok": True, "path": str(excel.export())}
        except PermissionError:
            return {"ok": False, "error": "attendance.xlsx is open in Excel; close it and the next "
                                          "confirmation will update it (nothing is lost, it is in the database)"}


class MasterReq(BaseModel):
    folder: str = str(MASTER_DIR)


class BatchReq(BaseModel):
    folder: str
    batch_type: str
    school: str = ""


class ReviewReq(BaseModel):
    action: str                 # confirm / reject / unknown
    cadet_id: int | None = None
    reviewed_by: str = ""


class SignReq(BaseModel):
    mode: str                   # token / pfx
    path: str                   # PKCS#11 DLL or .pfx file
    secret: str                 # token PIN or pfx password
    token_label: str | None = None


@app.get("/api/stats")
def stats():
    with get_session() as s:
        count = lambda q: s.exec(q).one()
        return {
            "camp": CAMP,
            "cadets": count(select(func.count()).select_from(Cadet)),
            "no_face": count(select(func.count()).select_from(Cadet).where(Cadet.face_embedding == None)),  # noqa: E711
            "photos": count(select(func.count()).select_from(Photo)),
            "checked_in": count(select(func.count()).select_from(Attendance).where(Attendance.check_in_time != None)),  # noqa: E711
            "checked_out": count(select(func.count()).select_from(Attendance).where(Attendance.check_out_time != None)),  # noqa: E711
            "pending_review": count(select(func.count()).select_from(Match).where(Match.status.in_(PENDING))),
        }


def _iso(shown: str) -> str:
    return datetime.strptime(shown, "%d %b %Y").date().isoformat() if shown else ""


def _shown(iso: str, label: str) -> str:
    try:
        return date.fromisoformat(iso).strftime("%d %b %Y").upper()
    except ValueError:
        raise HTTPException(422, f"{label}: please choose a date")


class CampSettings(BaseModel):
    name: str
    number: str
    unit: str
    place: str
    start: str
    end: str
    report_time: str = ""
    depart_time: str = ""
    cert_date: str = ""
    serial_prefix: str
    first_serial: int = 1
    default_rank: str
    default_conduct: str


# Changing any of these makes a certificate already generated out of date.
ON_CERTIFICATE = ("number", "unit", "place", "from", "to", "cert_date", "serial_prefix", "default_rank", "default_conduct")


@app.get("/api/settings")
def get_settings():
    return {**CAMP, "start": _iso(CAMP["from"]), "end": _iso(CAMP["to"]), "cert_date": _iso(CAMP["cert_date"])}


@app.post("/api/settings")
def set_settings(req: CampSettings):
    labels = {"name": "Camp name", "number": "Camp number", "unit": "Unit", "place": "Place",
              "serial_prefix": "Serial prefix", "default_rank": "Rank"}
    for key, label in labels.items():
        if not getattr(req, key).strip():
            raise HTTPException(422, f"{label} cannot be empty")
    values = {
        "name": req.name.strip(), "number": req.number.strip().upper(), "unit": req.unit.strip().upper(),
        "place": req.place.strip().upper(), "from": _shown(req.start, "First day"), "to": _shown(req.end, "Last day"),
        "report_time": req.report_time, "depart_time": req.depart_time,
        "cert_date": _shown(req.cert_date, "Certificate date") if req.cert_date else "",
        "serial_prefix": req.serial_prefix.strip().rstrip("/") + "/", "first_serial": req.first_serial,
        "default_rank": req.default_rank.strip().upper(), "default_conduct": req.default_conduct,
    }
    if req.end < req.start:
        raise HTTPException(422, "The last day cannot be before the first day")
    if req.first_serial < 1:
        raise HTTPException(422, "First serial number must be 1 or more")
    if len(values["number"]) > 5:
        raise HTTPException(422, "Camp number must fit its space on the certificate: 5 characters at most")
    if values["default_rank"] not in RANKS:
        raise HTTPException(422, f"Rank must be one of: {', '.join(RANKS)}")
    if req.default_conduct not in certificate.CONDUCT:
        raise HTTPException(422, f"Conduct must be one of: {', '.join(certificate.CONDUCT)}")
    for label, value in (("Reporting time", req.report_time), ("Departure time", req.depart_time)):
        if value and not re.fullmatch(r"\d\d:\d\d", value):
            raise HTTPException(422, f"{label}: please choose a time")
    changed = any(values[k] != CAMP[k] for k in ON_CERTIFICATE)
    save_camp(values)
    return {"camp": CAMP, **(certificate.discard_unsigned() if changed else {"cleared": 0, "signed": 0})}


class NewCampReq(BaseModel):
    confirm: str


@app.post("/api/camp/new")
def start_new_camp(req: NewCampReq):
    if req.confirm.strip().upper() != "NEW CAMP":
        raise HTTPException(422, "Type NEW CAMP to confirm")
    try:
        with _excel_lock:
            excel.export()      # so the archive holds an up-to-date attendance sheet
            folder = new_camp.archive_camp()
    except OSError:
        raise HTTPException(409, "A camp file is open in another program, such as Excel or a PDF viewer. "
                                 "Close it and try again. Nothing was changed.")
    invalidate_galleries()
    return {"archive": str(folder)}


def _archive(name: str) -> Path:
    if not re.fullmatch(r"\d{8}_\d{6}", name) or not (ARCHIVE_DIR / name).is_dir():
        raise HTTPException(404, "No such camp in the archive")
    return ARCHIVE_DIR / name


@app.get("/api/archives")
def archives():
    """Earlier camps set aside by Start new camp, newest first."""
    return [new_camp.describe(f) for f in sorted(ARCHIVE_DIR.glob("*_*"), reverse=True)
            if re.fullmatch(r"\d{8}_\d{6}", f.name) and f.is_dir()]


@app.get("/api/archives/{name}/{kind}")
def archive_download(name: str, kind: str):
    folder = _archive(name)
    label = new_camp.describe(folder)["file_label"]
    if kind == "excel":
        path = folder / "outputs" / "attendance.xlsx"
        if not path.exists():
            raise HTTPException(404, "This camp has no attendance sheet")
        return FileResponse(path, filename=f"attendance_{label}.xlsx")
    if kind == "certificates":
        path = OUTPUT_DIR / f"certificates_{label}.zip"
        with zipfile.ZipFile(path, "w") as z:
            for pdf in (folder / "outputs" / "certificates").glob("*.pdf"):
                z.write(pdf, pdf.name)
        return FileResponse(path, filename=path.name)
    raise HTTPException(404)


@app.get("/api/signature")
def signature_image():
    if not SIGNATURE_PATH.exists():
        raise HTTPException(404, "No signature uploaded")
    return FileResponse(SIGNATURE_PATH, media_type="image/png", headers={"Cache-Control": "no-store"})


@app.post("/api/signature")
def upload_signature(image: UploadFile = File(...)):
    """Signature photographed or scanned on white paper: the paper is made see-through."""
    try:
        signature_file.save(image.file.read(), SIGNATURE_PATH)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True, **certificate.discard_unsigned()}


@app.delete("/api/signature")
def delete_signature():
    SIGNATURE_PATH.unlink(missing_ok=True)
    return {"ok": True, **certificate.discard_unsigned()}


@app.get("/api/settings/preview")
def certificate_preview(signature: bool = False):
    """A sample certificate with the saved camp details. Nothing is recorded."""
    sample = Cadet(regimental_no="MH2026SAMPLE0001", name="SAMPLE CADET NAME", father_name="SAMPLE FATHER NAME",
                   school="SAMPLE SCHOOL NAME")
    path = OUTPUT_DIR / "certificate_preview.pdf"
    serial = f"{CAMP['serial_prefix']}{int(CAMP['first_serial']):04d}"
    try:
        certificate.render(sample, serial, CAMP["default_conduct"], path, signature=signature)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return FileResponse(path, media_type="application/pdf", headers={"Cache-Control": "no-store"})


@app.get("/api/schools")
def schools():
    with get_session() as s:
        return [r[0] for r in s.exec(select(Cadet.school, func.count()).group_by(Cadet.school)).all()]


@app.get("/api/schools/progress")
def school_progress():
    with get_session() as s:
        atts = {a.cadet_id: a for a in s.exec(select(Attendance)).all()}
        out: dict[str, dict] = {}
        for cadet_id, school in s.exec(select(Cadet.id, Cadet.school)).all():
            row = out.setdefault(school, {"school": school, "enrolled": 0, "reported": 0, "departed": 0})
            att = atts.get(cadet_id)
            row["enrolled"] += 1
            row["reported"] += bool(att and att.check_in_time)
            row["departed"] += bool(att and att.check_out_time)
        return sorted(out.values(), key=lambda r: r["school"])


@app.post("/api/ingest/master")
def ingest_master_route(req: MasterReq):
    result = ingest_master.ingest_folder(Path(req.folder))
    invalidate_galleries()
    return result


@app.post("/api/master/upload")
def upload_master(files: list[UploadFile] = File(...)):
    """Application PDFs uploaded from the browser go into data/master/uploads/<time>/."""
    folder = MASTER_DIR / "uploads" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    folder.mkdir(parents=True)
    for f in files:
        name = Path(f.filename or "form.pdf").name
        if name.lower().endswith(".pdf"):
            (folder / name).write_bytes(f.file.read())
    result = ingest_master.ingest_folder(folder)
    invalidate_galleries()
    return result


@app.post("/api/cadets")
def add_cadet(image: UploadFile = File(...), name: str = Form(...), school: str = Form(""),
              regimental_no: str = Form(""), father_name: str = Form(""), reason: str = Form(""),
              rank: str = Form(""), dob: str = Form(""), gender: str = Form(""), mobile: str = Form(""),
              study_in: str = Form(""), wing: str = Form(""), unit: str = Form("")):
    """Add a cadet by hand with a photo (missing from the master folder, or for a demo).
    A details form is made for them, and they get a certificate like everyone else."""
    rank = rank.strip().upper()
    if rank and rank not in RANKS:
        raise HTTPException(422, f"Rank must be one of: {', '.join(RANKS)}")
    if not name.strip():
        raise HTTPException(422, "Full name cannot be empty")
    if dob:
        try:
            dob = date.fromisoformat(dob).strftime("%d/%m/%Y")
        except ValueError:
            raise HTTPException(422, "Date of birth: please choose a date")
    mobile = re.sub(r"[^\d+]", "", mobile)
    with get_session() as s:
        regimental_no = regimental_no.strip().upper()
        if not regimental_no:
            n = s.exec(select(func.count()).select_from(Cadet).where(Cadet.regimental_no.like("MANUAL-%"))).one()
            regimental_no = f"MANUAL-{n + 1:04d}"
        if s.exec(select(Cadet).where(Cadet.regimental_no == regimental_no)).first():
            raise HTTPException(409, f"{regimental_no} already exists")
        cadet = Cadet(regimental_no=regimental_no, rank=rank, name=name.strip().upper(),
                      school=school.strip().upper(), father_name=father_name.strip().upper(),
                      dob=dob, gender=gender.strip(), mobile=mobile, study_in=study_in.strip(),
                      wing=wing.strip(), unit=unit.strip().upper())
        note = ingest_master.attach_face(cadet, image.file.read())
        if not cadet.face_embedding:
            raise HTTPException(400, f"{note}; use a clear, front-facing photo")
        cadet.source_pdf = str(manual_form.make_form(cadet, reason.strip()))
        s.add(cadet)
        s.commit()
        s.refresh(cadet)
        invalidate_galleries()
        return {"note": note, "cadet": _cadet_card(cadet, s=s), "form": f"/api/cadets/{cadet.id}/form"}


@app.get("/api/cadets/{cadet_id}/form")
def cadet_form(cadet_id: int):
    with get_session() as s:
        c = s.get(Cadet, cadet_id)
        if not c or not c.source_pdf.lower().endswith(".pdf") or not Path(c.source_pdf).exists():
            raise HTTPException(404, "No form for this cadet")
        return FileResponse(c.source_pdf, filename=Path(c.source_pdf).name, media_type="application/pdf")


@app.post("/api/batch/upload")
def upload_batch(files: list[UploadFile] = File(...), batch_type: str = Form(...), school: str = Form(""),
                 folder: str = Form("")):
    """A folder of phone photos chosen with Browse: copied into data/batches/, then processed."""
    if batch_type not in ("arrival", "departure"):
        raise HTTPException(400, "batch_type must be arrival or departure")
    label = re.sub(r"[^A-Za-z0-9_-]+", "_", folder or school or "photos").strip("_")[:40] or "photos"
    dest = BATCH_DIR / f"{label}_{batch_type}_{datetime.now():%Y%m%d_%H%M%S}"
    dest.mkdir(parents=True)
    saved = 0
    for f in files:
        name = Path(f.filename or "").name
        if Path(name).suffix.lower() in ingest_batch.IMAGE_EXT:
            (dest / name).write_bytes(f.file.read())
            saved += 1
    if not saved:
        dest.rmdir()
        raise HTTPException(400, "No photos found in that folder (JPG, PNG or HEIC)")
    result = ingest_batch.ingest_folder(dest, batch_type, school)
    invalidate_galleries()
    refresh_excel()
    return result


@app.post("/api/ingest/batch")
def ingest_batch_route(req: BatchReq):
    if req.batch_type not in ("arrival", "departure"):
        raise HTTPException(400, "batch_type must be arrival or departure")
    folder = Path(req.folder)
    if not folder.is_absolute():
        folder = BATCH_DIR / folder
    result = ingest_batch.ingest_folder(folder, req.batch_type, req.school)
    invalidate_galleries()
    refresh_excel()
    return result


def _hm(t):
    return t.strftime("%d %b %H:%M") if t else None


def _cadet_card(c: Cadet | None, score=None, s=None):
    if not c:
        return None
    att = s.get(Attendance, c.id) if s else None
    return {"id": c.id, "regimental_no": c.regimental_no, "name": c.name, "school": c.school,
            "father_name": c.father_name, "score": score,
            "photo": f"/files/cadet/{c.id}" if c.photo_path else None,
            "checked_in": _hm(att.check_in_time) if att else None,
            "checked_out": _hm(att.check_out_time) if att else None}


def _match_out(s, m: Match, p: Photo):
    cands = [_cadet_card(s.get(Cadet, c["cadet_id"]), c["score"], s) for c in json.loads(m.candidates)]
    return {"id": m.id, "status": m.status, "score": m.score, "other_school": m.other_school,
            "batch_type": p.batch_type, "school": p.school, "file": Path(p.file_path).name,
            "time": _hm(ingest_batch.photo_time(p)[0]),
            "crop": f"/files/crop/{m.id}", "candidates": [c for c in cands if c]}


@app.post("/api/capture")
def capture(image: UploadFile = File(...), batch_type: str = Form("arrival"), school: str = Form("")):
    """One photo from the webcam or a phone: save it, find faces, match, return suggestions.
    Nothing is recorded until the operator confirms a match."""
    if batch_type not in ("arrival", "departure"):
        raise HTTPException(400, "batch_type must be arrival or departure")
    data = image.file.read()
    img = faces.load_image(data)
    if img is None:
        raise HTTPException(400, "could not read the image")
    now = datetime.now()
    day = CAPTURE_DIR / now.strftime("%Y-%m-%d")
    day.mkdir(exist_ok=True)
    path = day / f"{now:%H%M%S_%f}_{batch_type}.jpg"
    path.write_bytes(data)

    with get_session() as s:
        photo = Photo(file_path=str(path), batch_type=batch_type, school=school.upper(),
                      exif_time=ingest_batch.exif_time(path), file_time=now, live=True)
        matches = ingest_batch.analyze(s, gallery(s, batch_type), faces.shrink(img), photo,
                                       auto_apply=False)
        return {"photo_id": photo.id, "time": _hm(ingest_batch.photo_time(photo)[0]),
                "faces": [_match_out(s, m, photo) for m in matches]}


@app.get("/api/review")
def review_queue(limit: int = 50):
    with get_session() as s:
        rows = s.exec(select(Match, Photo).join(Photo)
                      .where(Match.status.in_(PENDING))
                      .order_by(Match.id).limit(limit)).all()
        return [_match_out(s, m, p) for m, p in rows]


@app.get("/api/cadets/search")
def search(q: str):
    with get_session() as s:
        like = f"%{q.upper()}%"
        rows = s.exec(select(Cadet).where((Cadet.name.like(like)) | (Cadet.regimental_no.like(like))).limit(20)).all()
        return [_cadet_card(c, s=s) for c in rows]


@app.post("/api/review/{match_id}")
def review(match_id: int, req: ReviewReq):
    with get_session() as s:
        m = s.get(Match, match_id)
        if not m:
            raise HTTPException(404)
        if m.status in ("confirmed", "accepted", "auto"):
            raise HTTPException(409, "this face was already recorded")
        m.reviewed_by = req.reviewed_by
        photo = s.get(Photo, m.photo_id)
        if req.action == "confirm":
            cadet = s.get(Cadet, req.cadet_id) if req.cadet_id else None
            if not cadet:
                raise HTTPException(400, "cadet_id required")
            # Clicking the system's own suggestion is routine; only overrides are exceptions.
            routine = m.status == "suggested" and m.cadet_id == cadet.id
            m.cadet_id, m.status = cadet.id, "accepted" if routine else "confirmed"
            ingest_batch.apply_match(s, m, photo)
        elif req.action in ("reject", "unknown"):
            m.status = "rejected" if req.action == "reject" else "flagged"
        else:
            raise HTTPException(400, "bad action")
        s.add(m)
        s.commit()
        if req.action != "confirm":
            return {"ok": True}
        invalidate_galleries()
        att = s.get(Attendance, cadet.id)
        recorded = (att.check_in_time if photo.batch_type == "arrival" else att.check_out_time) if att else None
        return {"ok": True, "cadet": _cadet_card(cadet, s=s), "recorded": _hm(recorded),
                "warning": photo.warning, "excel": refresh_excel()}


@app.post("/api/export/{kind}")
def export(kind: str):
    if kind == "word":
        return {"path": str(word.export())}
    if kind == "excel":
        return {"path": str(excel.export())}
    if kind == "certificates":
        return generate_certificates()
    raise HTTPException(404)


@app.post("/api/certificates/generate")
def generate_certificates(signature: bool = False):
    try:
        return certificate.generate_all(signature)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.get("/api/certificates/candidates")
def certificate_candidates(q: str = "", limit: int = 50):
    """Cadets for the individual-certificate picker, in order of arrival; not reported last."""
    with get_session() as s:
        query = select(Cadet, Attendance).join(Attendance, isouter=True)
        if q.strip():
            like = f"%{q.strip().upper()}%"
            query = query.where(Cadet.name.like(like) | Cadet.regimental_no.like(like) | Cadet.school.like(like))
        query = query.order_by(Attendance.check_in_time.is_(None), Attendance.check_in_time, Cadet.name).limit(limit)
        return [{"id": c.id, "name": c.name, "regimental_no": c.regimental_no, "school": c.school,
                 "rank": certificate.rank_of(c), "manual_form": c.source_pdf.startswith(str(manual_form.FORM_DIR)),
                 "checked_in": _hm(a.check_in_time) if a else None,
                 "checked_out": _hm(a.check_out_time) if a else None,
                 "ready": bool(a and a.check_in_time),
                 "conduct": (a.conduct if a else "") or CAMP["default_conduct"],
                 "serial_no": a.serial_no if a else "",
                 "signed": bool(a and a.signed_at)} for c, a in s.exec(query).all()]


@app.get("/api/certificates/{cadet_id}/download")
def certificate_one(cadet_id: int, conduct: str | None = None, rank: str | None = None, signature: bool = False):
    try:
        path, name = certificate.generate_one(cadet_id, conduct, rank, signature)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return FileResponse(path, filename=name, media_type="application/pdf")


@app.get("/api/download/{kind}")
def download(kind: str):
    """Build a report and hand it to the browser, so it also works from another device."""
    if kind == "excel":
        refresh_excel()     # if the sheet is open in Excel, serve the last saved copy
        path = OUTPUT_DIR / "attendance.xlsx"
        if not path.exists():
            raise HTTPException(404, "No Excel sheet yet")
    elif kind == "word":
        path = word.export()
    elif kind == "certificates":
        with get_session() as s:
            pdfs = [Path(a.certificate_path) for a in s.exec(select(Attendance)).all() if a.certificate_path]
        path = OUTPUT_DIR / "certificates.zip"
        with zipfile.ZipFile(path, "w") as z:
            for pdf in pdfs:
                if pdf.exists():
                    z.write(pdf, pdf.name)
    else:
        raise HTTPException(404)
    return FileResponse(path, filename=Path(path).name)


@app.post("/api/sign")
def sign_route(req: SignReq):
    if req.mode == "pfx":
        return sign.sign_all(sign.pkcs12_signer(req.path, req.secret), location=CAMP["place"])
    session, signer = sign.open_token(req.path, req.secret, req.token_label)
    try:
        return sign.sign_all(signer, location=CAMP["place"])
    finally:
        session.close()


@app.get("/files/crop/{match_id}")
def crop_file(match_id: int):
    with get_session() as s:
        m = s.get(Match, match_id)
        if not m or not Path(m.crop_path).exists():
            raise HTTPException(404)
        return FileResponse(m.crop_path)


@app.get("/files/cadet/{cadet_id}")
def cadet_photo(cadet_id: int):
    with get_session() as s:
        c = s.get(Cadet, cadet_id)
        if not c or not Path(c.photo_path).exists():
            raise HTTPException(404)
        return FileResponse(c.photo_path)


app.mount("/", StaticFiles(directory=STATIC, html=True), name="static")
