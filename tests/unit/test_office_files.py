"""The mock builds real Office files and PDFs, so text extraction is tested on genuine formats."""

from __future__ import annotations

import io
from datetime import UTC, datetime

from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from m365_assistant.graph.mock import office

WHEN = {"created": datetime(2027, 1, 4, 9, tzinfo=UTC), "modified": datetime(2027, 1, 18, 14, tzinfo=UTC)}


def test_docx_round_trip() -> None:
    data = office.build("docx", title="Plan", author="Nadia Hassan", text="# Scope\n\nRacking for 500 pallets.", **WHEN)
    document = Document(io.BytesIO(data))
    texts = [p.text for p in document.paragraphs]
    assert "Scope" in texts
    assert "Racking for 500 pallets." in texts
    assert document.core_properties.author == "Nadia Hassan"


def test_xlsx_round_trip() -> None:
    rows = [["Month", "Cost (AED)"], ["January", 14.2]]
    data = office.build("xlsx", title="Costs", author="Hamad Al Ketbi", rows=rows, **WHEN)
    sheet = load_workbook(io.BytesIO(data)).active
    assert [[c.value for c in row] for row in sheet.iter_rows()] == rows


def test_pptx_round_trip() -> None:
    slides = [("Q4 results", ["Cost per pallet down", "OTD 96.8%"])]
    data = office.build("pptx", title="Q4", author="Omar Haddad", slides=slides, **WHEN)
    presentation = Presentation(io.BytesIO(data))
    text = [shape.text_frame.text for slide in presentation.slides for shape in slide.shapes if shape.has_text_frame]
    assert "Q4 results" in text
    assert any("OTD 96.8%" in t for t in text)


def test_pdf_has_a_valid_header_and_text() -> None:
    data = office.build("pdf", title="Board pack", author="Grace Thomas", text="# Board pack\n\nConfidential.", **WHEN)
    assert data.startswith(b"%PDF-")
    assert data.rstrip().endswith(b"%%EOF")
    assert b"Confidential." in data
