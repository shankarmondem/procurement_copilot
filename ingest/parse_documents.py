"""
Document ingestion pipeline for the Procurement Knowledge Assistant.

Walks the KnowledgeBase folder (PDF, DOCX, PPTX today; XLSX reference tables are
handled separately by structured/unspsc_lookup.py) and produces a flat list of
chunks with source metadata, ready for indexing.

Chunking strategy: page/slide/section-aware, then a sliding window on top of long
pages so no chunk exceeds ~180 words (keeps BM25/embedding quality high and keeps
citations precise -- "page 4" not "somewhere in a 30-page PDF").
"""
import json
import os
import re
from dataclasses import dataclass, asdict
from pathlib import Path

import pdfplumber
from docx import Document as DocxDocument
from pptx import Presentation

WORDS_PER_CHUNK = 180
OVERLAP_WORDS = 30


@dataclass
class Chunk:
    chunk_id: str
    source_file: str
    doc_type: str
    location: str  # e.g. "page 3", "slide 5", "section 2"
    text: str


def _split_long_text(text: str, words_per_chunk=WORDS_PER_CHUNK, overlap=OVERLAP_WORDS):
    words = text.split()
    if len(words) <= words_per_chunk:
        return [text]
    out = []
    start = 0
    while start < len(words):
        end = min(start + words_per_chunk, len(words))
        out.append(" ".join(words[start:end]))
        if end == len(words):
            break
        start = end - overlap
    return out


def parse_pdf(path: Path):
    chunks = []
    with pdfplumber.open(path) as pdf:
        for i, page in enumerate(pdf.pages, start=1):
            text = page.extract_text() or ""
            text = re.sub(r"\s+", " ", text).strip()
            if not text:
                continue
            for j, piece in enumerate(_split_long_text(text)):
                chunks.append(Chunk(
                    chunk_id=f"{path.stem}_p{i}_{j}",
                    source_file=path.name,
                    doc_type="pdf",
                    location=f"page {i}",
                    text=piece,
                ))
    return chunks


def parse_docx(path: Path):
    doc = DocxDocument(path)
    chunks = []
    buffer = []
    section_no = 1
    current_heading = "Introduction"

    def flush(heading, buf, sec):
        text = " ".join(buf).strip()
        text = re.sub(r"\s+", " ", text)
        if not text:
            return
        for j, piece in enumerate(_split_long_text(text)):
            chunks.append(Chunk(
                chunk_id=f"{path.stem}_s{sec}_{j}",
                source_file=path.name,
                doc_type="docx",
                location=f"section: {heading}",
                text=piece,
            ))

    for para in doc.paragraphs:
        style = (para.style.name or "").lower()
        txt = para.text.strip()
        if not txt:
            continue
        if "heading" in style or "title" in style:
            flush(current_heading, buffer, section_no)
            buffer = []
            section_no += 1
            current_heading = txt
        else:
            buffer.append(txt)
    flush(current_heading, buffer, section_no)

    # tables
    for t_idx, table in enumerate(doc.tables, start=1):
        rows_text = []
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if any(cells):
                rows_text.append(" | ".join(cells))
        if rows_text:
            joined = "\n".join(rows_text)
            chunks.append(Chunk(
                chunk_id=f"{path.stem}_table{t_idx}",
                source_file=path.name,
                doc_type="docx_table",
                location=f"table {t_idx}",
                text=joined,
            ))
    return chunks


def parse_pptx(path: Path):
    prs = Presentation(path)
    chunks = []
    for i, slide in enumerate(prs.slides, start=1):
        texts = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                t = shape.text_frame.text.strip()
                if t:
                    texts.append(t)
            if shape.has_table:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells]
                    if any(cells):
                        texts.append(" | ".join(cells))
        # speaker notes often carry the real policy detail
        if slide.has_notes_slide:
            note = slide.notes_slide.notes_text_frame.text.strip()
            if note:
                texts.append(f"[Speaker notes] {note}")
        text = re.sub(r"\s+", " ", " \n".join(texts)).strip()
        if not text:
            continue
        for j, piece in enumerate(_split_long_text(text)):
            chunks.append(Chunk(
                chunk_id=f"{path.stem}_slide{i}_{j}",
                source_file=path.name,
                doc_type="pptx",
                location=f"slide {i}",
                text=piece,
            ))
    return chunks


def parse_file(path: Path):
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            return parse_pdf(path)
        if ext == ".docx":
            return parse_docx(path)
        if ext == ".pptx":
            return parse_pptx(path)
    except Exception as e:
        print(f"[WARN] failed to parse {path.name}: {e}")
        return []
    return []


def build_corpus(kb_dir: str, out_path: str):
    kb_dir = Path(kb_dir)
    all_chunks = []
    for path in sorted(kb_dir.iterdir()):
        if path.suffix.lower() in (".pdf", ".docx", ".pptx"):
            chunks = parse_file(path)
            print(f"{path.name}: {len(chunks)} chunks")
            all_chunks.extend(chunks)

    with open(out_path, "w") as f:
        for c in all_chunks:
            f.write(json.dumps(asdict(c)) + "\n")
    print(f"\nTotal chunks: {len(all_chunks)} -> {out_path}")
    return all_chunks


if __name__ == "__main__":
    build_corpus(
        kb_dir=str(Path(__file__).resolve().parents[2] / "GenAITest" / "KnowledgeBase"),
        out_path=str(Path(__file__).resolve().parents[1] / "data" / "corpus.jsonl"),
    )
