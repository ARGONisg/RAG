"""
Document upload & async status router:
  - POST /api/v1/documents/upload
  - GET  /api/v1/documents/status/{job_id}

Accepts PDFs and images, persists to disk, kicks off background OCR + hybrid
indexing, and exposes live progress polling for frontend animations.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, HTTPException, Query, UploadFile, status

from config import settings
from retrieval.parser import SUPPORTED_IMAGE_EXTENSIONS
from retrieval_bridge import index_document
from schemas import DocumentJobStatus, UploadResponse

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/documents", tags=["Documents"])

SUPPORTED_PDF_EXTENSIONS = {".pdf"}
ALLOWED_EXTENSIONS = SUPPORTED_PDF_EXTENSIONS | SUPPORTED_IMAGE_EXTENSIONS

ALLOWED_CONTENT_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/jpg",
    "image/webp",
    "image/bmp",
    "image/tiff",
    "image/x-ms-bmp",
}

_jobs_lock = threading.Lock()
_jobs: dict[str, DocumentJobStatus] = {}
_background_tasks: set[asyncio.Task] = set()


def _update_job(job_id: str, **updates) -> None:
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job:
            return
        for key, value in updates.items():
            setattr(job, key, value)


def _compute_progress(stage: str, current_page: int, total_pages: int) -> int:
    if stage == "completed":
        return 100
    if stage == "indexing":
        return 88
    if total_pages > 0:
        ratio = max(0.0, min(1.0, current_page / float(total_pages)))
    else:
        ratio = 0.0
    if stage == "checking_ocr":
        return int(10 + ratio * 35)
    if stage == "running_ocr":
        return int(20 + ratio * 62)
    return 10


async def _run_indexing_job(
    job_id: str,
    dest: Path,
    filename: str,
    is_image: bool,
) -> None:
    def on_progress(stage: str, current_page: int, total_pages: int, message: str) -> None:
        _update_job(
            job_id,
            status=stage,
            current_page=current_page,
            total_pages=total_pages,
            progress_percent=_compute_progress(stage, current_page, total_pages),
            message=message,
        )

    try:
        result = await index_document(dest, progress_callback=on_progress)
        chunks_indexed = int(result.get("chunks_indexed", 0))
        ocr_used = bool(result.get("ocr_used", False))
        pages_processed = int(result.get("pages_processed", 0))

        if chunks_indexed == 0:
            err_msg = (
                "No readable text could be detected in this image via OCR. Please try a clearer, higher-resolution image."
                if is_image
                else "No readable text could be extracted from this PDF even with OCR enabled."
            )
            logger.warning("Job %s yielded 0 chunks for %s", job_id, filename)
            _update_job(
                job_id,
                status="failed",
                progress_percent=100,
                chunks_indexed=0,
                ocr_used=ocr_used,
                pages_processed=pages_processed,
                message=err_msg,
                error=err_msg,
            )
            return

        _update_job(
            job_id,
            status="completed",
            progress_percent=100,
            chunks_indexed=chunks_indexed,
            ocr_used=ocr_used,
            pages_processed=pages_processed,
            message=(
                f"Ready — extracted text via OCR ({chunks_indexed} chunk{'s' if chunks_indexed != 1 else ''})."
                if ocr_used
                else f"Ready — indexed {chunks_indexed} chunk{'s' if chunks_indexed != 1 else ''}."
            ),
            error=None,
        )
    except Exception as exc:
        logger.exception("Background indexing job %s failed for %s", job_id, dest)
        _update_job(
            job_id,
            status="failed",
            progress_percent=100,
            message="Indexing failed during OCR or embedding.",
            error=str(exc) or "Indexing pipeline encountered an error.",
        )


def _validate_upload(file: UploadFile) -> tuple[str, bool]:
    """Validate filename/MIME type and return (safe_filename, is_image)."""
    if not file.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Filename is required.",
        )

    safe_name = Path(file.filename).name
    ext = Path(safe_name).suffix.lower()
    content_type = (file.content_type or "").lower()

    is_allowed_ext = ext in ALLOWED_EXTENSIONS
    is_allowed_mime = content_type in ALLOWED_CONTENT_TYPES

    if not is_allowed_ext:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=(
                f"Unsupported file type '{ext or content_type}'. "
                "Please upload a PDF or an image (PNG, JPG, WEBP, BMP, TIFF)."
            ),
        )

    if content_type and content_type != "application/octet-stream" and not is_allowed_mime:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported media type: {file.content_type}",
        )

    return safe_name, ext in SUPPORTED_IMAGE_EXTENSIONS


@router.post(
    "/upload",
    response_model=UploadResponse,
    status_code=status.HTTP_200_OK,
    summary="Upload a PDF or image for background OCR & indexing",
)
async def upload_document(
    file: UploadFile = File(...),
    sync: bool = Query(default=False, description="Wait for OCR/indexing to complete before returning."),
) -> UploadResponse:
    """
    1. Validate the upload is a PDF or supported image.
    2. Save the file to ``UPLOAD_DIR``.
    3. Start async background OCR + indexing (or wait if ``sync=true``).
    4. Return job metadata immediately for live status polling.
    """
    safe_name, is_image = _validate_upload(file)

    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest = upload_dir / safe_name

    try:
        content = await file.read()
        dest.write_bytes(content)
        logger.info("Saved upload: %s (%d bytes)", dest, len(content))
    except Exception as exc:
        logger.exception("Failed to save uploaded file")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="File save failed.",
        ) from exc
    finally:
        await file.close()

    job_id = str(uuid.uuid4())
    initial_msg = (
        "Checking image & extracting text via OCR..."
        if is_image
        else "Checking PDF pages for text & embedded images..."
    )

    with _jobs_lock:
        _jobs[job_id] = DocumentJobStatus(
            job_id=job_id,
            filename=safe_name,
            status="checking_ocr",
            message=initial_msg,
            progress_percent=5,
        )

    if sync:
        await _run_indexing_job(job_id, dest, safe_name, is_image)
        with _jobs_lock:
            finished = _jobs[job_id]
        if finished.status == "failed":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=finished.error or "No readable text could be extracted.",
            )
        return UploadResponse(
            status="success",
            job_id=job_id,
            filename=safe_name,
            chunks_indexed=finished.chunks_indexed,
            ocr_used=finished.ocr_used,
            pages_processed=finished.pages_processed,
        )

    task = asyncio.create_task(_run_indexing_job(job_id, dest, safe_name, is_image))
    _background_tasks.add(task)
    task.add_done_callback(_background_tasks.discard)

    return UploadResponse(
        status="processing",
        job_id=job_id,
        filename=safe_name,
        chunks_indexed=0,
    )


@router.get(
    "/status/{job_id}",
    response_model=DocumentJobStatus,
    status_code=status.HTTP_200_OK,
    summary="Poll background OCR & indexing status",
)
async def get_document_status(job_id: str) -> DocumentJobStatus:
    """Return live progress for a background upload/OCR/indexing job."""
    with _jobs_lock:
        job = _jobs.get(job_id)
    if not job:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Upload job not found.",
        )
    return job
