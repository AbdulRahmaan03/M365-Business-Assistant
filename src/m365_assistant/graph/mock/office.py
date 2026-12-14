"""Real Office files and PDFs built from DemoCo's text, so downloads and text extraction behave like the real thing."""

from __future__ import annotations

import io
import textwrap
from datetime import UTC, datetime
from typing import Any

from docx import Document
from openpyxl import Workbook
from pptx import Presentation

CONTENT_TYPES = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
}


def build(
    fmt: str,
    *,
    title: str,
    author: str,
    created: datetime,
    modified: datetime,
    text: str = "",
    rows: list[list[Any]] | None = None,
    slides: list[tuple[str, list[str]]] | None = None,
) -> bytes:
    if fmt == "docx":
        return docx(text, title=title, author=author, created=created, modified=modified)
    if fmt == "xlsx":
        return xlsx(rows or [], title=title, author=author, created=created, modified=modified)
    if fmt == "pptx":
        return pptx(slides or [], title=title, author=author, created=created, modified=modified)
    if fmt == "pdf":
        return pdf(text.replace("# ", ""), title=title)
    raise ValueError(f"unsupported format {fmt}")


def docx(text: str, *, title: str, author: str, created: datetime, modified: datetime) -> bytes:
    document = Document()
    for block in text.split("\n\n"):
        if block.startswith("# "):
            document.add_heading(block[2:], level=1)
        elif block:
            document.add_paragraph(block)
    props = document.core_properties
    props.title, props.author, props.last_modified_by = title, author, author
    props.created, props.modified = _naive(created), _naive(modified)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def xlsx(rows: list[list[Any]], *, title: str, author: str, created: datetime, modified: datetime) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    assert sheet is not None  # noqa: S101 - a new workbook always has one sheet
    sheet.title = "Sheet1"
    for row in rows:
        sheet.append(row)
    workbook.properties.title, workbook.properties.creator = title, author
    workbook.properties.created, workbook.properties.modified = _naive(created), _naive(modified)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def pptx(
    slides: list[tuple[str, list[str]]], *, title: str, author: str, created: datetime, modified: datetime
) -> bytes:
    presentation = Presentation()
    layout = presentation.slide_layouts[1]  # Title and Content
    for heading, bullets in slides:
        slide = presentation.slides.add_slide(layout)
        slide.shapes.title.text = heading
        body = slide.placeholders[1].text_frame
        body.text = bullets[0] if bullets else ""
        for bullet in bullets[1:]:
            body.add_paragraph().text = bullet
    props = presentation.core_properties
    props.title, props.author, props.last_modified_by = title, author, author
    props.created, props.modified = _naive(created), _naive(modified)
    buffer = io.BytesIO()
    presentation.save(buffer)
    return buffer.getvalue()


def pdf(text: str, *, title: str) -> bytes:
    """A small, valid PDF: Helvetica text pages that text extractors can read. Latin script only."""
    lines: list[str] = []
    for paragraph in text.split("\n"):
        lines.extend(textwrap.wrap(paragraph, 90) or [""])
    pages = [lines[i : i + 55] for i in range(0, len(lines), 55)] or [[]]

    def encode(value: str) -> bytes:
        raw = value.encode("cp1252", "replace")
        return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")

    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]  # the page tree is filled in below
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    page_refs = []
    for page in pages:
        stream = b"BT /F1 11 Tf 14 TL 72 770 Td " + b" ".join(b"(" + encode(line) + b") '" for line in page) + b" ET"
        objects.append(b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream")
        content_ref = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> "
            b"/Contents %d 0 R >>" % content_ref
        )
        page_refs.append(len(objects))
    kids = b" ".join(b"%d 0 R" % ref for ref in page_refs)
    objects[1] = b"<< /Type /Pages /Kids [" + kids + b"] /Count %d >>" % len(page_refs)
    objects.append(b"<< /Title (" + encode(title) + b") /Producer (DemoCo mock Graph) >>")

    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % number + body + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    out.write(b"".join(b"%010d 00000 n \n" % offset for offset in offsets))
    out.write(b"trailer\n<< /Size %d /Root 1 0 R /Info %d 0 R >>\n" % (len(objects) + 1, len(objects)))
    out.write(b"startxref\n%d\n%%%%EOF\n" % xref)
    return out.getvalue()


def _naive(moment: datetime) -> datetime:
    """Office document properties are stored without a time zone, in UTC by convention."""
    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment
