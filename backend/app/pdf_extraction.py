from dataclasses import dataclass

import pymupdf


@dataclass(frozen=True)
class ExtractedPage:
    page_number: int
    text: str


def extract_pdf_pages(pdf_bytes: bytes) -> list[ExtractedPage]:
    """Extract text in physical page order, including pages with no text."""
    pages: list[ExtractedPage] = []

    with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
        for page_number, page in enumerate(pdf, start=1):
            text = page.get_text("text", sort=True).strip()
            pages.append(ExtractedPage(page_number=page_number, text=text))

    return pages