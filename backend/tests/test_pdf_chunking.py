from app.pdf_chunking import build_text_runs, build_chunks
from app.pdf_extraction import ExtractedPage
import pytest


def test_joins_readable_pages_and_keeps_the_gap_at_an_empty_page():
    pages = [
        ExtractedPage(1, "Temporary access expires after"),
        ExtractedPage(2, "seven days."),
        ExtractedPage(3, ""),
        ExtractedPage(4, "Submit a new request to renew access."),
    ]

    runs = build_text_runs(pages)

    assert [run.text for run in runs] == [
        "Temporary access expires after seven days.",
        "Submit a new request to renew access.",
    ]
    assert [
        [(span.page_number, run.text[span.start:span.end]) for span in run.page_spans]
        for run in runs
    ] == [
        [(1, "Temporary access expires after"), (2, "seven days.")],
        [(4, "Submit a new request to renew access.")],
    ]

@pytest.mark.parametrize(
    ("text", "target", "maximum", "expected"),
    [
        (
            "Alpha opens. Beta follows. Gamma finishes.",
            20,
            32,
            ["Alpha opens. Beta follows.", "Beta follows. Gamma finishes."],
        ),
        (
            "alpha beta gamma delta epsilon.",
            12,
            18,
            ["alpha beta gamma", "delta epsilon."],
        ),
        (
            "abcdefghijklmnopq.",
            6,
            8,
            ["abcdefgh", "ijklmnop", "q."],
        ),
    ],
)
def test_chunking_respects_overlap_and_size_limits(text, target, maximum, expected):
    chunks = build_chunks(
        [ExtractedPage(1, text)],
        target_chars=target,
        max_chars=maximum,
    )

    assert [chunk.text for chunk in chunks] == expected


def test_chunks_keep_cross_page_citations_and_stop_at_empty_pages():
    chunks = build_chunks(
        [
            ExtractedPage(1, "Temporary access expires after"),
            ExtractedPage(2, "seven days."),
            ExtractedPage(3, ""),
            ExtractedPage(4, "Submit a new request."),
        ]
    )

    assert [chunk.ordinal for chunk in chunks] == [1, 2]
    assert [
        [(span.page_number, chunk.text[span.start:span.end]) for span in chunk.page_spans]
        for chunk in chunks
    ] == [
        [(1, "Temporary access expires after"), (2, "seven days.")],
        [(4, "Submit a new request.")],
    ]