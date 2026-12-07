"""
Pydantic models defining the API data contracts between backend ↔ frontend.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


# ── Chat Request / Response ────────────────────────────────────────────────


class HistoryMessage(BaseModel):
    """A single turn in conversation history."""

    role: str = Field(..., pattern="^(user|assistant)$", description="Either 'user' or 'assistant'.")
    content: str


class ChatRequest(BaseModel):
    """POST /api/v1/chat request body."""

    query: str = Field(..., min_length=1, description="The user's current question.")
    session_id: str = Field(..., description="Unique session identifier for multi-turn context.")
    doc_name: str | None = Field(default=None, description="Active document filename to restrict retrieval.")
    history: list[HistoryMessage] = Field(
        default_factory=list,
        description="Previous conversation turns (oldest first).",
    )


class TokenEvent(BaseModel):
    """SSE payload for a single streamed token."""

    type: str = "token"
    content: str


class CitationSource(BaseModel):
    """One retrieved chunk's provenance."""

    source_file: str
    page_number: int
    score: float


class CitationsEvent(BaseModel):
    """SSE payload appended after the last token event."""

    type: str = "citations"
    sources: list[CitationSource]


# ── Document Upload ────────────────────────────────────────────────────────


class UploadResponse(BaseModel):
    """POST /api/v1/documents/upload response body."""

    status: str = "processing"
    job_id: str | None = None
    filename: str
    chunks_indexed: int = 0
    ocr_used: bool = False
    pages_processed: int = 1


class DocumentJobStatus(BaseModel):
    """GET /api/v1/documents/status/{job_id} response body."""

    job_id: str
    filename: str
    status: str  # queued | checking_ocr | running_ocr | indexing | completed | failed
    message: str = ""
    current_page: int = 0
    total_pages: int = 0
    progress_percent: int = 0
    chunks_indexed: int = 0
    ocr_used: bool = False
    pages_processed: int = 0
    error: str | None = None
