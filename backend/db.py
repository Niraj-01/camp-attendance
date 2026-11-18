from datetime import datetime
from typing import Optional

import numpy as np
from pydantic import NaiveDatetime  # camp times are local wall-clock, like EXIF
from sqlmodel import Field, Session, SQLModel, create_engine

from .config import DB_PATH

engine = create_engine(f"sqlite:///{DB_PATH}", connect_args={"check_same_thread": False})


class Cadet(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    regimental_no: str = Field(index=True, unique=True)   # Enrollment Number until the camp says otherwise
    rank: str = ""                               # blank means the camp's default rank
    name: str
    father_name: str = ""
    dob: str = ""
    gender: str = ""
    school: str = Field(default="", index=True)
    unit: str = ""
    wing: str = ""
    study_in: str = ""
    mobile: str = ""
    source_pdf: str = ""
    photo_path: str = ""
    face_embedding: Optional[bytes] = None       # from the PDF photo
    embedding_quality: Optional[float] = None    # inter-eye distance in px
    arrival_embedding: Optional[bytes] = None    # from the arrival phone photo, used for departure


class Photo(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    file_path: str = Field(unique=True)
    batch_type: str                     # arrival / departure
    school: str = ""
    exif_time: Optional[NaiveDatetime] = None
    file_time: Optional[NaiveDatetime] = None
    face_count: int = 0
    warning: str = ""
    live: bool = False                  # taken at the capture desk (webcam / phone upload)
    processed_at: NaiveDatetime = Field(default_factory=datetime.now)


class Match(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    photo_id: int = Field(foreign_key="photo.id", index=True)
    face_index: int
    crop_path: str = ""
    embedding: Optional[bytes] = None
    cadet_id: Optional[int] = Field(default=None, foreign_key="cadet.id")
    score: float = 0.0
    second_score: float = 0.0
    candidates: str = "[]"              # JSON list of {cadet_id, score} for the review screen
    other_school: bool = False
    # auto / suggested (live, awaiting click) / accepted (suggestion clicked) / review / unknown /
    # confirmed (officer chose the cadet) / rejected / flagged
    status: str = Field(default="review", index=True)
    reviewed_by: str = ""


class Attendance(SQLModel, table=True):
    cadet_id: int = Field(primary_key=True, foreign_key="cadet.id")
    check_in_time: Optional[NaiveDatetime] = None
    check_in_time_source: str = ""      # exif / file / manual
    check_out_time: Optional[NaiveDatetime] = None
    check_out_time_source: str = ""
    certificate_path: str = ""
    serial_no: str = ""
    conduct: str = ""
    with_signature: bool = False        # the signature image is printed on the certificate
    signed_at: Optional[NaiveDatetime] = None    # unused: digital (DSC) signing was removed

    @property
    def days_present(self) -> int:
        if not self.check_in_time:
            return 0
        end = self.check_out_time or self.check_in_time
        return (end.date() - self.check_in_time.date()).days + 1

    @property
    def status(self) -> str:
        if not self.check_in_time:
            return "not reported"
        return "completed" if self.check_out_time else "not checked out"


def init_db():
    SQLModel.metadata.create_all(engine)
    # Add columns introduced after a camp database was first created.
    with engine.begin() as conn:
        for table in SQLModel.metadata.sorted_tables:
            have = {r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table.name})")}
            for col in table.columns:
                if col.name not in have:
                    ddl = col.type.compile(engine.dialect)
                    default = " DEFAULT 0" if ddl in ("BOOLEAN", "INTEGER", "FLOAT") else \
                              " DEFAULT ''" if ddl.startswith("VARCHAR") else ""
                    conn.exec_driver_sql(f"ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}{default}")


def get_session() -> Session:
    return Session(engine)


def to_blob(vec: np.ndarray) -> bytes:
    return np.asarray(vec, dtype=np.float32).tobytes()


def from_blob(blob: bytes) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32)
