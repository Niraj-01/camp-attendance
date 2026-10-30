"""FastAPI app. Run: uvicorn backend.app:app --port 8000, then open http://localhost:8000"""
import json
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import func, select

from . import ingest_batch, ingest_master
from .config import BATCH_DIR, CAMP, MASTER_DIR
from .db import Attendance, Cadet, Match, Photo, get_session, init_db
from .exports import certificate, excel, sign, word

app = FastAPI(title="Cadet Camp Attendance")
init_db()
STATIC = Path(__file__).parent / "static"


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
            "pending_review": count(select(func.count()).select_from(Match).where(Match.status.in_(["review", "unknown"]))),
        }


@app.get("/api/schools")
def schools():
    with get_session() as s:
        return [r[0] for r in s.exec(select(Cadet.school, func.count()).group_by(Cadet.school)).all()]


@app.post("/api/ingest/master")
def ingest_master_route(req: MasterReq):
    return ingest_master.ingest_folder(Path(req.folder))


@app.post("/api/ingest/batch")
def ingest_batch_route(req: BatchReq):
    if req.batch_type not in ("arrival", "departure"):
        raise HTTPException(400, "batch_type must be arrival or departure")
    folder = Path(req.folder)
    if not folder.is_absolute():
        folder = BATCH_DIR / folder
    return ingest_batch.ingest_folder(folder, req.batch_type, req.school)


def _cadet_card(c: Cadet | None, score=None):
    if not c:
        return None
    return {"id": c.id, "regimental_no": c.regimental_no, "name": c.name, "school": c.school,
            "score": score, "photo": f"/files/cadet/{c.id}" if c.photo_path else None}


@app.get("/api/review")
def review_queue(limit: int = 50):
    with get_session() as s:
        rows = s.exec(select(Match, Photo).join(Photo)
                      .where(Match.status.in_(["review", "unknown"]))
                      .order_by(Match.id).limit(limit)).all()
        out = []
        for m, p in rows:
            cands = [_cadet_card(s.get(Cadet, c["cadet_id"]), c["score"]) for c in json.loads(m.candidates)]
            out.append({"id": m.id, "status": m.status, "score": m.score, "other_school": m.other_school,
                        "batch_type": p.batch_type, "school": p.school, "file": Path(p.file_path).name,
                        "crop": f"/files/crop/{m.id}", "candidates": [c for c in cands if c]})
        return out


@app.get("/api/cadets/search")
def search(q: str):
    with get_session() as s:
        like = f"%{q.upper()}%"
        rows = s.exec(select(Cadet).where((Cadet.name.like(like)) | (Cadet.regimental_no.like(like))).limit(20)).all()
        return [_cadet_card(c) for c in rows]


@app.post("/api/review/{match_id}")
def review(match_id: int, req: ReviewReq):
    with get_session() as s:
        m = s.get(Match, match_id)
        if not m:
            raise HTTPException(404)
        m.reviewed_by = req.reviewed_by
        if req.action == "confirm":
            if not req.cadet_id or not s.get(Cadet, req.cadet_id):
                raise HTTPException(400, "cadet_id required")
            m.cadet_id, m.status = req.cadet_id, "confirmed"
            ingest_batch.apply_match(s, m, s.get(Photo, m.photo_id))
        elif req.action in ("reject", "unknown"):
            m.status = "rejected" if req.action == "reject" else "flagged"
        else:
            raise HTTPException(400, "bad action")
        s.add(m)
        s.commit()
        return {"ok": True}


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
