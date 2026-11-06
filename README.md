---
title: Cadet Camp Attendance
emoji: 🎖️
colorFrom: blue
colorTo: green
sdk: docker
app_port: 7860
pinned: false
short_description: Face-matched check-in for NCC camps (demo data only)
---

# Cadet Camp Attendance

Offline tool for an NCC camp. It matches phone photos of arriving and departing cadets
to the photos in their NIS application PDFs, then exports a Word roll, an Excel attendance
sheet and certificates signed with the CO's DSC. Everything runs locally on one laptop.

## Hosted demo

`Dockerfile` runs the app on Hugging Face Spaces (or any Docker host) with dummy cadets
seeded at startup (`backend/demo.py`). Set the `APP_PIN` secret: every page asks for it.
Never upload real cadet data to the demo; the camp itself runs locally.

## Run

- Windows (camp laptop): install Python 3.14 from python.org, ticking "Add Python to PATH". Then
  double-click `check_laptop.bat`, which sets everything up and tests it on made-up data. After
  that, `start.bat` runs the app. The first run needs internet once, to install packages and
  download the face model (~280 MB, into `%USERPROFILE%\.insightface`).
- macOS/Linux (dev): `./start.sh`, then open http://localhost:8000

## Building the Windows installer

`tools/build_installer.sh` (macOS, needs `brew install makensis`) builds `dist/CampAttendance-Setup.exe`,
which bundles Python, every package and the face model, so the camp laptop needs no internet. It
installs to `C:\CampAttendance`. Reinstalling or uninstalling leaves the `data` folder alone.

## Before each camp

Fill in the **Camp settings** tab: name, number, unit, place, dates, times, certificate date,
serial prefix, first serial, rank and default conduct. Use **Preview certificate** to check them.
They are saved in `data/camp_settings.json`. Changing them removes unsigned certificates, so
generate those again; signed ones keep their old details. **Start new camp**, on the same tab, moves
the list, attendance and files into `data/archive/` so all counts return to 0. The battalion name and printed sentences
are part of the design: a new design PDF goes through `tools/prepare_certificate_template.py`.

## Camp-day workflow

1. **Before camp**: copy all application PDFs into `data/master/`, then click **Import PDFs**.
   Check `problems` in the result for forms with no photo or a photo too small to match.
2. **Arrival**: copy one school's phone photos (originals over USB, never WhatsApp) into
   `data/batches/<name>/`. Choose *arrival* and the school, then click **Process**.
3. **Review** tab: for each face that wasn't matched automatically, click the right cadet,
   search by name, or mark it as not in the master list or not a cadet.
4. **Departure**: same as arrival with *departure*. The cadet's arrival photo is the reference,
   so this is phone-vs-phone matching.
5. **Export** tab: Word roll, Excel sheet, certificates, then **Sign all** with the USB token.

CLI equivalents:

```
python -m backend.ingest_master data/master
python -m backend.ingest_master --dump form.pdf          # see raw text + parsed fields
python -m backend.ingest_batch data/batches/zp_arrival arrival "ZP HIGH SCHOOL BHUSAWAL"
python tools/prepare_certificate_template.py design.pdf  # rebuild the blank certificate
python tools/check_photo.py form.pdf                     # PDF photo quality (eye distance)
```

## Matching rules (`backend/config.py`)

- Search the batch's school first, then all cadets if nothing there is close.
- Auto-accept if score ≥ `AUTO_ACCEPT` (0.45) **and** ahead of 2nd best by `AUTO_MARGIN` (0.08)
  **and** same school. Everything else goes to review; below `REVIEW_FLOOR` it's "unknown".
- Earliest arrival and latest departure win; one cadet is matched at most once per photo.
- Time comes from EXIF `DateTimeOriginal`, else file time (marked "(file time)" in Excel).

Thresholds are initial values. Tune them on real PDFs and real phone photos.

## Layout

```
backend/
  config.py          paths, thresholds, camp setting defaults
  db.py              SQLite tables: cadet, photo, match, attendance
  faces.py           InsightFace buffalo_l: detect + embed
  ingest_master.py   PDFs -> cadets (LABELS maps form labels to fields)
  ingest_batch.py    photos -> faces -> matches -> attendance
  matcher.py         cosine search, school filter, thresholds
  app.py             FastAPI routes + static UI
  static/index.html  Dashboard / Review / Export
  exports/           word.py, excel.py, certificate.py, sign.py
  templates/         certificate_blank.pdf goes here
tests/test_pipeline.py  end-to-end test on synthetic PDFs (python -m pytest tests -s)
data/                   master/, batches/, outputs/, camp.db (gitignored)
```

## Pending on camp inputs

- `backend/ingest_master.py` `LABELS`: confirm against a real NIS PDF (`--dump`).
- Token driver DLL path (see `exports/sign.py`); test with the real token before camp.
- Regt No. is the Enrollment Number for now.

Licence: InsightFace pretrained weights are for non-commercial use.
