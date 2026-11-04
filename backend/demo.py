"""Dummy data for the hosted demo: fake NIS forms built from InsightFace's sample photo.

Usage: python -m backend.demo      (does nothing if cadets already exist)
Never put real cadet data on a public demo.
"""
from pathlib import Path

import cv2
import insightface
import numpy as np
import pymupdf
from sqlmodel import func, select

from . import faces, ingest_master
from .config import MASTER_DIR
from .db import Cadet, get_session, init_db

SAMPLE_GROUP = Path(insightface.__file__).parent / "data" / "images" / "t1.jpg"
SCHOOLS = ["ZP HIGH SCHOOL BHUSAWAL", "NEW ENGLISH SCHOOL JALGAON"]
NAMES = [("AARAV PATIL", "SANJAY PATIL"), ("ISHA DESHMUKH", "RAJESH DESHMUKH"),
         ("ROHAN KULKARNI", "VIVEK KULKARNI"), ("SNEHA JADHAV", "ANIL JADHAV"),
         ("OM PAWAR", "SURESH PAWAR"), ("PRIYA SHINDE", "MAHESH SHINDE")]


def make_pdf(path: Path, i: int, photo: np.ndarray, school: str, name=None, father=None):
    """Mimic the NIS layout: header, photo top-left, NCC logo second, label: value text."""
    _, jpg = cv2.imencode(".jpg", cv2.resize(photo, (276, 354)), [cv2.IMWRITE_JPEG_QUALITY, 70])
    _, logo_png = cv2.imencode(".png", np.full((120, 120, 3), (40, 40, 160), np.uint8))
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(40, 60, 178, 237), stream=jpg.tobytes())
    page.insert_image(pymupdf.Rect(480, 40, 540, 100), stream=logo_png.tobytes())
    lines = ["NCC Enrollment Form - 18 Mah BN Jalgaon",
             f"Enrollment Number: MH2026JDIA443{i:04d}",
             f"Full Name: {name or f'Test Cadet {chr(65 + i)}'}",
             "Father's Name:",                    # value on the next line, as Chrome tables print
             father or f"Father {chr(65 + i)}",
             "Gender: Male", "Date of Birth: 01/01/2011",
             f"Institute(NCC): {school}", "Wing: Junior Division", "Study in: 9th",
             "Bank Account: 000000 (must not be imported)"]
    page.insert_text((200, 80), "\n".join(lines), fontsize=10)
    doc.save(path)


def seed() -> dict:
    init_db()
    with get_session() as s:
        if s.exec(select(func.count()).select_from(Cadet)).one():
            return {"skipped": "cadets already present"}
    group = faces.load_image(SAMPLE_GROUP)
    folder = MASTER_DIR / "demo"
    folder.mkdir(exist_ok=True)
    for i, f in enumerate(faces.detect(group)[:len(NAMES)]):
        name, father = NAMES[i]
        make_pdf(folder / f"demo_form_{i}.pdf", i, faces.crop(group, f.bbox, pad=0.6),
                 SCHOOLS[i % 2], name, father)
    return ingest_master.ingest_folder(folder)


if __name__ == "__main__":
    print(seed())
