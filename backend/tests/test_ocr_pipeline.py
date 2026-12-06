import io
import os
import sys
import time
from pathlib import Path

import fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

# Ensure backend directory is importable
BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _load_font(size: int = 28):
    """Load a crisp TrueType font on macOS/Linux if available, else default."""
    candidates = [
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default(size=size)


def _make_text_image(
    lines: list[str],
    size: tuple[int, int] = (900, 360),
    mode: str = "RGB",
    bg=(255, 255, 255),
    fg=(0, 0, 0),
) -> Image.Image:
    img = Image.new(mode, size, bg)
    draw = ImageDraw.Draw(img)
    font = _load_font(28)
    y = 40
    for line in lines:
        draw.text((40, y), line, fill=fg, font=font)
        y += 52
    return img


def test_ocr_extracts_multiline_and_transparent_png(tmp_path):
    from retrieval.ocr import extract_text_from_image

    img = _make_text_image(
        [
            "Quarterly Revenue Report 2026",
            "Total Revenue: 845000 INR",
            "Lead Engineer: Aarav Sharma",
        ],
        mode="RGBA",
        bg=(255, 255, 255, 0),  # Transparent background
        fg=(10, 10, 10, 255),
    )
    png_path = tmp_path / "transparent_report.png"
    img.save(png_path)

    res = extract_text_from_image(png_path)
    text = res["text"]
    assert "Quarterly Revenue Report 2026" in text
    assert "845000" in text
    assert "Aarav Sharma" in text
    assert res["blocks"] >= 3
    assert res["avg_confidence"] > 0.5


def test_ocr_handles_exif_rotated_jpeg(tmp_path):
    from retrieval.ocr import extract_text_from_image

    upright = _make_text_image(["EXIF Orientation Test", "Voltage Limit: 24 Volts"])
    # Store pixels rotated 90 deg CCW (i.e. raw image is sideways) and tag EXIF Orientation=6 (90 CW to display upright)
    sideways = upright.rotate(90, expand=True)
    exif = sideways.getexif()
    exif[274] = 6  # Orientation: Rotate 90 CW

    jpg_path = tmp_path / "rotated_photo.jpg"
    sideways.save(jpg_path, format="JPEG", exif=exif)

    res = extract_text_from_image(jpg_path)
    assert "Voltage Limit" in res["text"]
    assert "24 Volts" in res["text"]


def test_ocr_blank_image_returns_empty(tmp_path):
    from retrieval.ocr import extract_text_from_image

    blank = Image.new("RGB", (500, 300), (255, 255, 255))
    res = extract_text_from_image(blank)
    assert res["text"] == ""
    assert res["blocks"] == 0


def test_parser_scanned_pdf_and_embedded_image_pdf(tmp_path):
    from retrieval.parser import extract_text_from_file

    # 1. Pure scanned PDF (page 1 has no native text, only a pasted image)
    scanned_img = _make_text_image(["Scanned Chapter One", "Resonant Frequency is 420 MHz"])
    img_bytes = io.BytesIO()
    scanned_img.save(img_bytes, format="PNG")

    scanned_pdf = tmp_path / "scanned_only.pdf"
    doc = fitz.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(fitz.Rect(40, 60, 560, 300), stream=img_bytes.getvalue())
    doc.save(scanned_pdf)
    doc.close()

    progress_stages = []
    pages = extract_text_from_file(
        str(scanned_pdf),
        progress_callback=lambda stage, cur, tot, msg: progress_stages.append(stage),
    )
    assert len(pages) == 1
    assert pages[0]["ocr_used"] is True
    assert "Resonant Frequency" in pages[0]["text"]
    assert "420 MHz" in pages[0]["text"]
    assert "running_ocr" in progress_stages

    # 2. Hybrid PDF (native digital text + embedded figure image containing text)
    diag_img = _make_text_image(["Diagram Block B", "Cutoff Gain 18 dB"])
    diag_bytes = io.BytesIO()
    diag_img.save(diag_bytes, format="PNG")

    hybrid_pdf = tmp_path / "hybrid.pdf"
    doc2 = fitz.open()
    page2 = doc2.new_page(width=612, height=792)
    page2.insert_text(
        (50, 80),
        "Digital paragraph explaining amplifier bias stability and thermal compensation across stages.",
        fontsize=14,
    )
    page2.insert_image(fitz.Rect(50, 140, 550, 380), stream=diag_bytes.getvalue())
    doc2.save(hybrid_pdf)
    doc2.close()

    hybrid_pages = extract_text_from_file(str(hybrid_pdf))
    assert len(hybrid_pages) == 1
    assert hybrid_pages[0]["ocr_used"] is True
    assert "amplifier bias stability" in hybrid_pages[0]["text"]
    assert "Cutoff Gain 18 dB" in hybrid_pages[0]["text"]


def test_chunker_handles_long_unpunctuated_ocr_text():
    from retrieval.chunker import chunk_text

    # 2400+ chars with newlines and spaces, zero periods/question/exclamation marks
    long_line = " ".join(f"token{i}" for i in range(320))
    pages = [{"page_number": 1, "text": long_line}]

    chunks = chunk_text(pages, max_chars=500, overlap=80)
    assert len(chunks) >= 5
    for c in chunks:
        assert len(c["text"]) <= 500
        assert c["page_number"] == 1


def test_async_upload_and_retrieval_end_to_end(tmp_path, monkeypatch):
    from config import settings
    from main import app
    from retrieval import engine
    from retrieval.vector_store import VectorStore
    from retrieval.hybrid import BM25Index

    # Isolate upload dir, ChromaDB, and BM25 in tmp_path
    test_upload_dir = tmp_path / "uploads"
    test_chroma_dir = tmp_path / "chroma_db"
    monkeypatch.setattr(settings, "upload_dir", str(test_upload_dir))
    monkeypatch.setattr(settings, "chroma_persist_dir", str(test_chroma_dir))
    monkeypatch.setattr(settings, "use_mock_retrieval", False)

    iso_vs = VectorStore(persist_directory=str(test_chroma_dir))
    iso_bm25 = BM25Index(index_path=str(test_chroma_dir / "bm25_index.pkl"))
    monkeypatch.setattr(engine, "vector_store", iso_vs)
    monkeypatch.setattr(engine, "bm25_index", iso_bm25)

    img = _make_text_image(
        [
            "Project Helios Specification",
            "Approved Budget: 450000 USD",
            "Primary Target Orbit: Low Earth Orbit",
        ]
    )
    img_buf = io.BytesIO()
    img.save(img_buf, format="PNG")
    img_buf.seek(0)

    with TestClient(app) as client:
        # 1. Reject unsupported .txt
        bad_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("notes.txt", b"hello world", "text/plain")},
        )
        assert bad_resp.status_code == 415

        # 2. Upload image asynchronously
        up_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("helios_spec.png", img_buf.getvalue(), "image/png")},
        )
        assert up_resp.status_code == 200
        up_data = up_resp.json()
        assert up_data["status"] == "processing"
        assert up_data["filename"] == "helios_spec.png"
        job_id = up_data["job_id"]
        assert job_id

        # 3. Poll status until completion
        final_status = None
        for _ in range(40):
            st_resp = client.get(f"/api/v1/documents/status/{job_id}")
            assert st_resp.status_code == 200
            final_status = st_resp.json()
            if final_status["status"] in ("completed", "failed"):
                break
            time.sleep(0.1)

        assert final_status is not None
        assert final_status["status"] == "completed", final_status
        assert final_status["ocr_used"] is True
        assert final_status["chunks_indexed"] >= 1
        assert final_status["progress_percent"] == 100

        # 4. Verify retrieved context contains OCR text isolated to helios_spec.png
        hits = engine.get_relevant_context(
            "What is the approved budget for Project Helios?",
            top_k=2,
            doc_name="helios_spec.png",
        )
        assert len(hits) >= 1
        combined_hits = " ".join(h["text_content"] for h in hits)
        assert "450000" in combined_hits
        assert hits[0]["metadata"]["source_file"] == "helios_spec.png"
        assert hits[0]["metadata"]["page_number"] == 1

        # 5. Blank image fails gracefully with readable error
        blank_buf = io.BytesIO()
        Image.new("RGB", (300, 200), (255, 255, 255)).save(blank_buf, format="PNG")
        blank_resp = client.post(
            "/api/v1/documents/upload",
            files={"file": ("blank.png", blank_buf.getvalue(), "image/png")},
        )
        assert blank_resp.status_code == 200
        blank_job = blank_resp.json()["job_id"]

        blank_status = None
        for _ in range(30):
            st = client.get(f"/api/v1/documents/status/{blank_job}").json()
            if st["status"] in ("completed", "failed"):
                blank_status = st
                break
            time.sleep(0.1)

        assert blank_status is not None
        assert blank_status["status"] == "failed"
        assert "No readable text" in (blank_status.get("error") or "")

