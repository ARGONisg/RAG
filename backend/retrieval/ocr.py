"""
Cross-platform OCR engine using RapidOCR (PP-OCRv6 over ONNX Runtime) + Pillow,
with adaptive shadow/smudge illumination normalization for photographed pages
and selective TrOCR fallback for heavily cursive or smudged text lines.
"""

from __future__ import annotations

import io
import logging
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

_ocr_lock = threading.Lock()
_ocr_instance: Any = None
_trocr_lock = threading.Lock()
_trocr_bundle: tuple[Any, Any, str] | None = None


def _get_ocr_settings() -> dict[str, Any]:
    """Load OCR configuration flags with safe fallback defaults."""
    try:
        from config import settings

        return {
            "min_confidence": settings.ocr_min_confidence,
            "max_image_dim": settings.ocr_max_image_dim,
            "handwriting_rescue": settings.ocr_handwriting_rescue,
            "handwriting_threshold": settings.ocr_handwriting_threshold,
        }
    except Exception:
        return {
            "min_confidence": 0.40,
            "max_image_dim": 2800,
            "handwriting_rescue": True,
            "handwriting_threshold": 0.70,
        }


def get_ocr_engine():
    """Return a singleton RapidOCR (PP-OCRv6) engine instance."""
    global _ocr_instance
    if _ocr_instance is None:
        with _ocr_lock:
            if _ocr_instance is None:
                from rapidocr import RapidOCR

                cfg = _get_ocr_settings()
                logger.info("Initializing RapidOCR (PP-OCRv6 ONNX Runtime) engine...")
                _ocr_instance = RapidOCR(
                    params={
                        "Global.text_score": min(0.35, float(cfg["min_confidence"])),
                        "Global.max_side_len": int(cfg["max_image_dim"]),
                        "Global.log_level": "warning",
                    }
                )
                logger.info("RapidOCR PP-OCRv6 engine ready.")
    return _ocr_instance


def _get_trocr_bundle():
    """Lazy-load TrOCR handwritten rescue model (cross-platform PyTorch)."""
    global _trocr_bundle
    if _trocr_bundle is None:
        with _trocr_lock:
            if _trocr_bundle is None:
                import torch
                from transformers import TrOCRProcessor, VisionEncoderDecoderModel

                if torch.cuda.is_available():
                    device = "cuda"
                elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                    device = "mps"
                else:
                    device = "cpu"

                logger.info(
                    "Loading TrOCR handwritten fallback (microsoft/trocr-base-handwritten) on %s...",
                    device,
                )
                processor = TrOCRProcessor.from_pretrained("microsoft/trocr-base-handwritten")
                model = VisionEncoderDecoderModel.from_pretrained(
                    "microsoft/trocr-base-handwritten"
                ).to(device)
                model.eval()
                _trocr_bundle = (processor, model, device)
    return _trocr_bundle


def _enhance_shadowed_scan(rgb_array: np.ndarray) -> np.ndarray:
    """
    Detect photographed / shadowed paper scans and normalize uneven illumination
    with gentle unsharp masking to lift smudged ink from gray backgrounds.
    Crisp white-background digital screenshots are returned untouched.
    """
    lab = cv2.cvtColor(rgb_array, cv2.COLOR_RGB2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)

    # Sample luminance percentiles to distinguish digital screenshots from camera photos
    p25, p50, p90 = np.percentile(l_ch, [25, 50, 90])
    is_shadowed_photo = (p50 < 232) and ((p90 - p25) > 18)

    if not is_shadowed_photo:
        return rgb_array

    bg = cv2.GaussianBlur(l_ch, (0, 0), sigmaX=35, sigmaY=35)
    norm_l = np.clip(
        (l_ch.astype(np.float32) / (bg.astype(np.float32) + 1.0)) * 238.0,
        0,
        255,
    ).astype(np.uint8)

    # Gentle edge sharpening to crisp up smudged strokes without breaking thin characters
    blurred = cv2.GaussianBlur(norm_l, (0, 0), 1.0)
    sharp_l = cv2.addWeighted(norm_l, 1.18, blurred, -0.18, 0)

    enhanced_lab = cv2.merge([sharp_l, a_ch, b_ch])
    return cv2.cvtColor(enhanced_lab, cv2.COLOR_LAB2RGB)


def preprocess_image(
    image: Image.Image,
    min_side: int = 800,
    max_dim: int = 2800,
) -> Image.Image:
    """
    Normalize an image for high-accuracy OCR:
    1. Apply EXIF orientation tag (for smartphone/camera photos).
    2. Composite alpha transparency onto white background.
    3. Rescale ultra-small screenshots up or oversized photos down.
    """
    img = ImageOps.exif_transpose(image)

    if img.mode in ("RGBA", "LA") or (
        img.mode == "P" and "transparency" in img.info
    ):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[3])
        img = background
    elif img.mode != "RGB":
        img = img.convert("RGB")

    w, h = img.size
    if w <= 0 or h <= 0:
        return img

    longest = max(w, h)
    shortest = min(w, h)

    if longest > max_dim:
        scale = max_dim / float(longest)
        img = img.resize(
            (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
            Image.Resampling.LANCZOS,
        )
    elif shortest < min_side and longest * 2 <= max_dim:
        scale = min(2.0, min_side / float(shortest))
        if scale > 1.05:
            img = img.resize(
                (max(1, int(round(w * scale))), max(1, int(round(h * scale)))),
                Image.Resampling.LANCZOS,
            )

    return img


def _rescue_with_trocr(
    img_array: np.ndarray,
    box: Any,
    fallback_text: str,
) -> str:
    """Re-recognize a smudged/cursive line crop using TrOCR handwritten."""
    try:
        import torch

        xs = [int(pt[0]) for pt in box]
        ys = [int(pt[1]) for pt in box]
        h_img, w_img = img_array.shape[:2]
        x1 = max(0, min(xs) - 4)
        x2 = min(w_img, max(xs) + 4)
        y1 = max(0, min(ys) - 4)
        y2 = min(h_img, max(ys) + 4)
        if x2 - x1 < 40 or y2 - y1 < 16:
            return fallback_text

        crop = img_array[y1:y2, x1:x2]
        pil_crop = Image.fromarray(crop)

        processor, model, device = _get_trocr_bundle()
        with _trocr_lock:
            pixel_values = processor(images=pil_crop, return_tensors="pt").pixel_values.to(device)
            with torch.no_grad():
                generated_ids = model.generate(pixel_values, max_new_tokens=64)
            decoded = processor.batch_decode(generated_ids, skip_special_tokens=True)[0].strip()

        return decoded if decoded else fallback_text
    except Exception as exc:
        logger.debug("TrOCR rescue skipped due to error: %s", exc)
        return fallback_text


def _reconstruct_reading_order(
    raw_output: Any,
    img_array: np.ndarray,
    min_confidence: float = 0.40,
    handwriting_rescue: bool = True,
    handwriting_threshold: float = 0.70,
) -> tuple[str, float, int]:
    """
    Filter low-confidence OCR detections, optionally rescue smudged/cursive wide
    line crops via TrOCR, and sort boxes into natural top-to-bottom, left-to-right
    reading order while grouping text on the same line.
    """
    if raw_output is None:
        return "", 0.0, 0

    boxes = getattr(raw_output, "boxes", None)
    txts = getattr(raw_output, "txts", None)
    scores = getattr(raw_output, "scores", None)

    if boxes is None or txts is None or scores is None:
        return "", 0.0, 0

    items: list[dict[str, Any]] = []
    for box, text, conf_raw in zip(boxes, txts, scores):
        if not text or not str(text).strip():
            continue
        try:
            conf = float(conf_raw)
        except (TypeError, ValueError):
            conf = 0.0
        if conf < min_confidence:
            continue

        xs = [float(pt[0]) for pt in box]
        ys = [float(pt[1]) for pt in box]
        top_y = min(ys)
        bottom_y = max(ys)
        left_x = min(xs)
        right_x = max(xs)
        height = max(1.0, bottom_y - top_y)
        width = max(1.0, right_x - left_x)
        cleaned_txt = str(text).strip()

        # If a wide text line has low confidence (typical of cursive/smudged notes),
        # rescue it using the handwriting transformer model.
        if (
            handwriting_rescue
            and conf < handwriting_threshold
            and height >= 18.0
            and (width / height) >= 3.5
            and len(cleaned_txt) >= 6
        ):
            cleaned_txt = _rescue_with_trocr(img_array, box, cleaned_txt)

        items.append(
            {
                "left_x": left_x,
                "right_x": right_x,
                "mid_y": (top_y + bottom_y) / 2.0,
                "height": height,
                "text": cleaned_txt,
                "conf": conf,
            }
        )

    if not items:
        return "", 0.0, 0

    # Sort primarily top-to-bottom so we can cluster boxes into horizontal lines
    items.sort(key=lambda it: (it["mid_y"], it["left_x"]))

    lines: list[list[dict[str, Any]]] = []
    for item in items:
        placed = False
        for line in reversed(lines):
            ref = line[0]
            min_h = min(ref["height"], item["height"])
            y_close = abs(item["mid_y"] - ref["mid_y"]) <= (min_h * 0.5)
            if y_close:
                # Never merge vertically stacked lines that share horizontal span
                horiz_overlap = any(
                    max(0.0, min(b["right_x"], item["right_x"]) - max(b["left_x"], item["left_x"]))
                    > 0.25 * min(b["right_x"] - b["left_x"], item["right_x"] - item["left_x"])
                    for b in line
                )
                if not horiz_overlap:
                    line.append(item)
                    placed = True
                    break
        if not placed:
            lines.append([item])

    line_strings: list[str] = []
    for line in lines:
        line.sort(key=lambda it: it["left_x"])
        line_strings.append(" ".join(it["text"] for it in line))

    avg_conf = sum(it["conf"] for it in items) / len(items)
    return "\n".join(line_strings), round(avg_conf, 4), len(items)


def _load_pil_image(image_source: str | Path | bytes | Image.Image) -> Image.Image:
    """Open an image from path, raw bytes, or an existing PIL Image."""
    if isinstance(image_source, Image.Image):
        return image_source.copy()
    if isinstance(image_source, (bytes, bytearray)):
        with Image.open(io.BytesIO(image_source)) as im:
            im.load()
            return im.copy()
    path = Path(image_source)
    with Image.open(path) as im:
        im.load()
        return im.copy()


def extract_text_from_image(
    image_source: str | Path | bytes | Image.Image,
    min_confidence: float | None = None,
    max_image_dim: int | None = None,
    handwriting_rescue: bool | None = None,
) -> dict[str, Any]:
    """
    Run OCR on an image and return normalized reading-order text and metadata.

    Returns:
        {"text": str, "avg_confidence": float, "blocks": int}
    """
    cfg = _get_ocr_settings()
    conf_thresh = float(cfg["min_confidence"]) if min_confidence is None else min_confidence
    dim_cap = int(cfg["max_image_dim"]) if max_image_dim is None else max_image_dim
    do_rescue = bool(cfg["handwriting_rescue"]) if handwriting_rescue is None else handwriting_rescue
    rescue_thresh = float(cfg["handwriting_threshold"])

    try:
        pil_img = _load_pil_image(image_source)
    except Exception as exc:
        raise ValueError(f"Failed to load image for OCR: {exc}") from exc

    processed = preprocess_image(pil_img, max_dim=dim_cap)
    rgb_array = np.array(processed)
    enhanced_rgb = _enhance_shadowed_scan(rgb_array)

    # RapidOCR expects BGR or path/RGB ndarray; converting RGB -> BGR matches OpenCV convention
    bgr_array = cv2.cvtColor(enhanced_rgb, cv2.COLOR_RGB2BGR)

    engine = get_ocr_engine()
    with _ocr_lock:
        raw_output = engine(bgr_array)

    text, avg_conf, blocks = _reconstruct_reading_order(
        raw_output,
        rgb_array,
        min_confidence=conf_thresh,
        handwriting_rescue=do_rescue,
        handwriting_threshold=rescue_thresh,
    )
    return {
        "text": text,
        "avg_confidence": avg_conf,
        "blocks": blocks,
    }
