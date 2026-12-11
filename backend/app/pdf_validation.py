from typing import BinaryIO

import pymupdf
from fastapi import HTTPException

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 50
READ_CHUNK_BYTES = 64 * 1024


def validate_pdf(stream: BinaryIO) -> bytes:
    data = bytearray()

    while len(data) <= MAX_PDF_BYTES:
        bytes_to_read = min(READ_CHUNK_BYTES, MAX_PDF_BYTES + 1 - len(data))
        chunk = stream.read(bytes_to_read)
        if not chunk:
            break
        data.extend(chunk)

    if len(data) > MAX_PDF_BYTES:
        raise HTTPException(status_code=413, detail="PDF must be 10 MiB or smaller.")

    if not data.startswith(b"%PDF-"):
        raise HTTPException(status_code=415, detail="Upload a PDF file.")

    try:
        with pymupdf.open(stream=data, filetype="pdf") as pdf:
            if not pdf.is_pdf or pdf.is_repaired:
                raise HTTPException(status_code=422, detail="PDF is malformed.")

            if pdf.needs_pass:
                raise HTTPException(
                    status_code=422,
                    detail="Upload a PDF that can be opened without a password.",
                )

            if not 1 <= pdf.page_count <= MAX_PDF_PAGES:
                raise HTTPException(
                    status_code=422,
                    detail="PDF must contain between 1 and 50 pages.",
                )

            for page_number in range(pdf.page_count):
                pdf.load_page(page_number)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="PDF could not be read.") from exc

    return bytes(data)