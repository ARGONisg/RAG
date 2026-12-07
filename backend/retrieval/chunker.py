import re


def _split_oversized_segment(segment: str, max_chars: int) -> list[str]:
    """Split an unpunctuated or extra-long OCR segment cleanly at word boundaries."""
    if len(segment) <= max_chars:
        return [segment]

    words = segment.split()
    pieces: list[str] = []
    buf = ""
    for word in words:
        if len(word) > max_chars:
            if buf:
                pieces.append(buf.strip())
                buf = ""
            for i in range(0, len(word), max_chars):
                pieces.append(word[i : i + max_chars])
            continue

        candidate = f"{buf} {word}".strip() if buf else word
        if len(candidate) <= max_chars:
            buf = candidate
        else:
            if buf:
                pieces.append(buf.strip())
            buf = word
    if buf:
        pieces.append(buf.strip())
    return pieces


def _split_into_units(text: str, max_chars: int) -> list[str]:
    """
    Split text by line breaks first (preserving OCR table/slide lines),
    then by sentence punctuation, guaranteeing every unit fits max_chars.
    """
    units: list[str] = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        sentences = re.split(r"(?<=[.?!])\s+", line)
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            units.extend(_split_oversized_segment(sentence, max_chars))
    return units


def chunk_text(pages: list[dict], max_chars: int = 1500, overlap: int = 200) -> list[dict]:
    """
    Recursively chunks text into semantic windows with defined overlap.
    Handles both prose sentences and newline-delimited OCR output safely.
    Retains page metadata for citations.
    """
    chunks = []

    for page in pages:
        text = page["text"]
        page_num = page["page_number"]

        units = _split_into_units(text, max_chars)
        current_chunk = ""

        for unit in units:
            sep = " " if current_chunk else ""
            if len(current_chunk) + len(sep) + len(unit) <= max_chars:
                current_chunk += sep + unit
            else:
                if current_chunk.strip():
                    chunks.append({"text": current_chunk.strip(), "page_number": page_num})

                # Apply word-boundary overlap without exceeding max_chars with the next unit
                max_overlap = max(0, max_chars - len(unit) - 1)
                effective_overlap = min(overlap, max_overlap)

                if effective_overlap > 0 and len(current_chunk) > effective_overlap:
                    overlap_text = current_chunk[-effective_overlap:]
                    space_idx = overlap_text.find(" ")
                    if space_idx != -1:
                        overlap_text = overlap_text[space_idx + 1 :].strip()
                    else:
                        overlap_text = ""
                elif effective_overlap > 0 and len(current_chunk) <= effective_overlap:
                    overlap_text = current_chunk.strip()
                else:
                    overlap_text = ""

                current_chunk = f"{overlap_text} {unit}".strip() if overlap_text else unit

        if current_chunk.strip():
            chunks.append({"text": current_chunk.strip(), "page_number": page_num})

    return chunks
