"""Sign certificate PDFs with the CO's DSC on a USB token (PKCS#11), or a .pfx for testing.

One PKCS#11 session is opened per batch, so the token PIN is entered once.

Token driver DLLs on Windows (check the installed driver):
  ePass2003  C:\\Windows\\System32\\eps2003csp11.dll
  ProxKey    C:\\Windows\\System32\\SignatureP11.dll
  Watchdata  C:\\Windows\\System32\\Watchdata\\PROXKey CSP India V2.0\\wdpkcs.dll
"""
from datetime import datetime

from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.sign import fields, signers
from pyhanko.stamp import TextStampStyle
from sqlmodel import select

from ..db import Attendance, get_session

# Visible stamp over "Camp Commandant/CO". Placeholder box in PDF points from the
# BOTTOM-left (pyHanko's convention). Measure on the real template.
STAMP_BOX = (320, 40, 490, 100)
STAMP = TextStampStyle(stamp_text="Digitally signed by %(signer)s\nDate: %(ts)s",
                       border_width=0)


def pkcs12_signer(pfx_path: str, password: str) -> signers.Signer:
    return signers.SimpleSigner.load_pkcs12(pfx_path, passphrase=password.encode())


def open_token(lib_path: str, pin: str, token_label: str | None = None):
    """Returns (session, signer). Close the session when the batch is done."""
    from pyhanko.sign.pkcs11 import PKCS11Signer, open_pkcs11_session
    session = open_pkcs11_session(lib_path, token_label=token_label, user_pin=pin)
    # With a single certificate on the token pyHanko picks it up without a label.
    return session, PKCS11Signer(session)


def sign_file(path: str, signer: signers.Signer, reason="Camp attendance certificate",
              location="") -> None:
    with open(path, "rb") as f:
        w = IncrementalPdfFileWriter(f)
        meta = signers.PdfSignatureMetadata(field_name="CO_Signature", reason=reason,
                                            location=location)
        pdf_signer = signers.PdfSigner(
            meta, signer=signer, stamp_style=STAMP,
            new_field_spec=fields.SigFieldSpec("CO_Signature", on_page=0, box=STAMP_BOX))
        data = pdf_signer.sign_pdf(w).getvalue()
    with open(path, "wb") as f:
        f.write(data)


def sign_all(signer: signers.Signer, location: str = "", progress=None) -> dict:
    done, failed = 0, []
    with get_session() as s:
        todo = s.exec(select(Attendance).where(Attendance.certificate_path != "",
                                               Attendance.signed_at == None)).all()  # noqa: E711
        for i, att in enumerate(todo, 1):
            try:
                sign_file(att.certificate_path, signer, location=location)
                att.signed_at = datetime.now()
                s.add(att)
                done += 1
            except Exception as e:
                failed.append({"file": att.certificate_path, "error": str(e)})
            if i % 50 == 0:
                s.commit()
            if progress:
                progress(i, len(todo))
        s.commit()
    return {"signed": done, "failed": failed}
