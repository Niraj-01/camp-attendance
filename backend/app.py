"""FastAPI app. Run: uvicorn backend.app:app --port 8000, then open http://localhost:8000"""
import json
import threading
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import func, select

from . import faces, ingest_batch, ingest_master
from .config import BATCH_DIR, CAMP, CAPTURE_DIR, MASTER_DIR
from .db import Attendance, Cadet, Match, Photo, get_session, init_db
from .exports import certificate, excel, sign, word
from .matcher import Gallery

app = FastAPI(title="Cadet Camp Attendance")
init_db()
STATIC = Path(__file__).parent / "static"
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


@app.get("/api/schools")
def schools():
    with get_session() as s:
        return [r[0] for r in s.exec(select(Cadet.school, func.count()).group_by(Cadet.school)).all()]


@app.post("/api/ingest/master")
def ingest_master_route(req: MasterReq):
    result = ingest_master.ingest_folder(Path(req.folder))
    invalidate_galleries()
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
        if m.status in ("confirmed", "auto"):
            raise HTTPException(409, "this face was already recorded")
        m.reviewed_by = req.reviewed_by
        photo = s.get(Photo, m.photo_id)
        if req.action == "confirm":
            cadet = s.get(Cadet, req.cadet_id) if req.cadet_id else None
            if not cadet:
                raise HTTPException(400, "cadet_id required")
            m.cadet_id, m.status = cadet.id, "confirmed"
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
        return {"ok": True, "cadet": _cadet_card(cadet, s=s),
                "recorded": _hm(att.check_in_time if photo.batch_type == "arrival" else att.check_out_time),
                "excel": refresh_excel()}


@app.post("/api/export/{kind}")
def export(kind: str):
    if kind == "word":
        return {"path": str(word.export())}
    if kind == "excel":
        return {"path": str(excel.export())}
    if kind == "certificates":
        return certificate.generate()
    raise HTTPException(404)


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
