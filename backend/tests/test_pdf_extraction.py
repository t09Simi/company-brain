import pymupdf

from app.pdf_extraction import ExtractedPage, extract_pdf_pages


def test_extraction_preserves_empty_page_and_physical_page_numbers():
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Follow these steps.")
        pdf.new_page()
        pdf.new_page().insert_text((72, 72), "Submit the form.")
        pdf_bytes = pdf.tobytes()

    assert extract_pdf_pages(pdf_bytes) == [
        ExtractedPage(page_number=1, text="Follow these steps."),
        ExtractedPage(page_number=2, text=""),
        ExtractedPage(page_number=3, text="Submit the form."),
    ]