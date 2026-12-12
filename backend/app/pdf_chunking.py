from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from itertools import groupby
import re

from app.pdf_extraction import ExtractedPage


@dataclass(frozen=True)
class PageSpan:
    page_number: int
    start: int
    end: int


@dataclass(frozen=True)
class TextRun:
    text: str
    page_spans: tuple[PageSpan, ...]


def build_text_runs(pages: Iterable[ExtractedPage]) -> list[TextRun]:
    """Join consecutive pages with text, retaining their character offsets."""
    runs: list[TextRun] = []

    for has_text, page_group in groupby(pages, key=lambda page: bool(page.text)):
        if not has_text:
            continue

        page_texts: list[str] = []
        page_spans: list[PageSpan] = []
        end = 0

        for page in page_group:
            start = end + (1 if page_texts else 0)
            end = start + len(page.text)
            page_texts.append(page.text)
            page_spans.append(PageSpan(page.page_number, start, end))

        runs.append(TextRun(" ".join(page_texts), tuple(page_spans)))

    return runs

_SENTENCE = re.compile(
    r"""(?=\S).*?(?:[.!?]+["”’')\]]*(?=\s|$)|\Z)""",
    re.DOTALL,
)


@dataclass(frozen=True)
class PdfChunk:
    ordinal: int
    text: str
    page_spans: tuple[PageSpan, ...]


@dataclass(frozen=True)
class _SentencePiece:
    start: int
    end: int
    whole_sentence: bool


def _sentence_pieces(text: str, max_chars: int) -> Iterator[_SentencePiece]:
    for sentence in _SENTENCE.finditer(text):
        start, end = sentence.span()

        if end - start <= max_chars:
            yield _SentencePiece(start, end, whole_sentence=True)
            continue

        while end - start > max_chars:
            limit = start + max_chars
            split = limit

            while split > start and not text[split].isspace():
                split -= 1
            if split == start:
                split = limit

            piece_end = start + len(text[start:split].rstrip())
            yield _SentencePiece(start, piece_end, whole_sentence=False)

            start = split
            while start < end and text[start].isspace():
                start += 1

        if start < end:
            yield _SentencePiece(start, end, whole_sentence=False)


def build_chunks(
    pages: Iterable[ExtractedPage],
    *,
    target_chars: int = 1_000,
    max_chars: int = 1_200,
) -> list[PdfChunk]:
    """Build ordered chunks with offsets into each chunk's text."""
    if not 0 < target_chars <= max_chars:
        raise ValueError("Expected 0 < target_chars <= max_chars.")

    chunks: list[PdfChunk] = []

    for run in build_text_runs(pages):
        pieces = list(_sentence_pieces(run.text, max_chars))
        next_index = 0
        overlap = None

        while next_index < len(pieces):
            last = pieces[next_index]
            start = last.start
            if overlap is not None and last.end - overlap.start <= max_chars:
                start = overlap.start
            next_index += 1

            while last.end - start < target_chars and next_index < len(pieces):
                candidate = pieces[next_index]
                if candidate.end - start > max_chars:
                    break
                last = candidate
                next_index += 1

            end = last.end
            page_spans = tuple(
                PageSpan(
                    page_number=span.page_number,
                    start=max(span.start, start) - start,
                    end=min(span.end, end) - start,
                )
                for span in run.page_spans
                if span.start < end and start < span.end
            )
            chunks.append(PdfChunk(len(chunks) + 1, run.text[start:end], page_spans))
            overlap = last if last.whole_sentence else None

    return chunks