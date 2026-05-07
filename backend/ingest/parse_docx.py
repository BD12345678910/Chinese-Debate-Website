"""Extract debate transcripts from .docx files."""
from __future__ import annotations

from pathlib import Path

from docx import Document


def extract_text(path: Path) -> str:
    """Return concatenated paragraph text from the document body.

    Skips empty paragraphs. Tables are flattened (cells joined by newline).
    """
    doc = Document(str(path))
    parts: list[str] = []

    for p in doc.paragraphs:
        text = p.text.strip()
        if text:
            parts.append(text)

    for table in doc.tables:
        for row in table.rows:
            for cell in row.cells:
                t = cell.text.strip()
                if t:
                    parts.append(t)

    return "\n".join(parts)
