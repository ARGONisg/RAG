from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable, Optional

import fitz  # PyMuPDF
from PIL import Image

from .ocr import extract_text_from_image

logger = logging.getLogger(__name__)

SUPPORTED_IMAGE_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".bmp",
    ".tiff",
    ".tif",
}

ProgressCallback = Optional[Callable[[str, int, int, str], None]]


def _get_parser_ocr_config() -> dict:
    """Read OCR tuning flags from config with safe fallback defaults."""
    try:
        from config import settings

        return {
            "enable_ocr": settings.enable_ocr,
            "ocr_dpi": settings.ocr_dpi,
            "ocr_min_text_chars": settings.ocr_min_text_chars,
            "ocr_embedded_images": settings.ocr_embedded_images,
            "ocr_min_image_px": settings.ocr_min_image_px,
        }
    except Exception:
        return {
            "enable_ocr": True,
            "ocr_dpi": 250,
            "ocr_min_text_chars": 30,
            "ocr_embedded_images": True,
            "ocr_min_image_px": 80,
        }


def _clean_text(text: str) -> str:
    """Clean hyphenated line breaks and normalize spaces while preserving line structure."""
    if not text:
        return ""
    text = re.sub(r"-\r?\n", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    lines = [line for line in lines if line]
    return "\n".join(lines)


def _emit_progress(
    cb: ProgressCallback,
    stage: str,
    current_page: int,
    total_pages: int,
    message: str,
) -> None:
    if cb is not None:
        cb(stage, current_page, total_pages, message)


def extract_text_from_file(
    file_path: str,
    progress_callback: ProgressCallback = None,
) -> list[dict]:
    """
    Extract text from either an image file (via RapidOCR) or a PDF file
    (native PyMuPDF text + automatic OCR for scanned pages and embedded images).

    Returns a list of dicts:
        [{"page_number": int, "text": str, "ocr_used": bool}, ...]
    """
    path = Path(file_path)
    ext = path.suffix.lower()

    # ── 1. Direct Image Upload ─────────────────────────────────────────────
    if ext in SUPPORTED_IMAGE_EXTENSIONS:
        _emit_progress(
            progress_callback,
            "running_ocr",
            1,
            1,
            "Running OCR to extract text from image...",
        )
        ocr_result = extract_text_from_image(path)
        cleaned = _clean_text(ocr_result.get("text", ""))
        if not cleaned:
            return []
        return [
            {
                "page_number": 1,
                "text": cleaned,
                "ocr_used": True,
            }
        ]

    # ── 2. PDF Document (Digital + Scanned + Embedded Images) ──────────────
    cfg = _get_parser_ocr_config()
    try:
        doc = fitz.open(file_path)
    except Exception as exc:
        raise ValueError(f"Failed to open PDF {file_path}: {exc}") from exc

    pages_data: list[dict] = []
    ocr_cache_by_xref: dict[int, str] = {}
    xref_page_counts: dict[int, int] = {}

    try:
        total_pages = len(doc)
        _emit_progress(
            progress_callback,
            "checking_ocr",
            0,
            total_pages,
            f"Scanning {total_pages} page(s) for text and images...",
        )

        # Count repeated image xrefs so watermark/header logos aren't OCR'd & duplicated per page
        for i in range(total_pages):
            for img_tuple in doc[i].get_images(full=False):
                xref = img_tuple[0]
                xref_page_counts[xref] = xref_page_counts.get(xref, 0) + 1

        for i in range(total_pages):
            page = doc[i]
            page_num = i + 1
            page_ocr_used = False

            native_text = _clean_text(page.get_text("text"))
            page_images = page.get_images(full=True)

            # Case A: Scanned or image-only page (insufficient native text)
            is_sparse_page = len(native_text) < cfg["ocr_min_text_chars"]
            has_visual_content = bool(page_images) or bool(page.get_drawings())

            if cfg["enable_ocr"] and is_sparse_page and has_visual_content:
                _emit_progress(
                    progress_callback,
                    "running_ocr",
                    page_num,
                    total_pages,
                    f"Extracting text via OCR (page {page_num} of {total_pages})...",
                )
                pix = page.get_pixmap(dpi=cfg["ocr_dpi"], alpha=False)
                pil_page = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                ocr_res = extract_text_from_image(pil_page)
                ocr_text = _clean_text(ocr_res.get("text", ""))

                if ocr_text:
                    page_ocr_used = True
                    combined = (
                        f"{native_text}\n{ocr_text}".strip()
                        if native_text and native_text not in ocr_text
                        else ocr_text
                    )
                else:
                    combined = native_text

            # Case B: Digital text page with embedded figures/screenshots/diagrams
            elif cfg["enable_ocr"] and cfg["ocr_embedded_images"] and page_images:
                _emit_progress(
                    progress_callback,
                    "checking_ocr",
                    page_num,
                    total_pages,
                    f"Checking embedded images on page {page_num} of {total_pages}...",
                )
                embedded_ocr_parts: list[str] = []
                seen_on_page: set[int] = set()

                for img_tuple in page_images:
                    xref = img_tuple[0]
                    if xref in seen_on_page:
                        continue
                    seen_on_page.add(xref)

                    # Skip likely repeating template/logo images if document has > 3 pages
                    if total_pages > 3 and xref_page_counts.get(xref, 0) >= max(3, total_pages // 2):
                        continue

                    if xref not in ocr_cache_by_xref:
                        try:
                            extracted = doc.extract_image(xref)
                        except Exception:
                            ocr_cache_by_xref[xref] = ""
                            continue

                        w = int(extracted.get("width", 0))
                        h = int(extracted.get("height", 0))
                        if w < cfg["ocr_min_image_px"] or h < cfg["ocr_min_image_px"]:
                            ocr_cache_by_xref[xref] = ""
                            continue

                        _emit_progress(
                            progress_callback,
                            "running_ocr",
                            page_num,
                            total_pages,
                            f"Extracting text from diagram/image on page {page_num} of {total_pages}...",
                        )
                        try:
                            ocr_res = extract_text_from_image(extracted["image"])
                            ocr_cache_by_xref[xref] = _clean_text(ocr_res.get("text", ""))
                        except Exception as exc:
                            logger.warning("Skipping unreadable embedded image xref=%s: %s", xref, exc)
                            ocr_cache_by_xref[xref] = ""

                    cached_text = ocr_cache_by_xref.get(xref, "")
                    if cached_text and len(cached_text) >= 10:
                        embedded_ocr_parts.append(cached_text)

                if embedded_ocr_parts:
                    page_ocr_used = True
                    img_block = "\n".join(embedded_ocr_parts)
                    combined = (
                        f"{native_text}\n[Image Text]:\n{img_block}"
                        if native_text
                        else img_block
                    )
                else:
                    combined = native_text

            # Case C: Pure digital page without images
            else:
                _emit_progress(
                    progress_callback,
                    "checking_ocr",
                    page_num,
                    total_pages,
                    f"Reading page {page_num} of {total_pages}...",
                )
                combined = native_text

            if combined:
                pages_data.append(
                    {
                        "page_number": page_num,
                        "text": combined,
                        "ocr_used": page_ocr_used,
                    }
                )
    finally:
        doc.close()

    return pages_data


def extract_text_from_pdf(file_path: str) -> list[dict]:
    """Backwards-compatible alias for PDF/file extraction."""
    return extract_text_from_file(file_path)
