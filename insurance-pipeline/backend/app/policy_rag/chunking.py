"""Clause-aware chunking that preserves source page and section identity."""
import re

HEADING = re.compile(r"^\s*((?:section|clause|article)\s+)?(\d+(?:\.\d+)*(?:\([a-z0-9]+\))?)\s*[.):\-]?\s*(.{0,160})$", re.I)
MAX_CHARS = 1100


def make_chunks(pages: list[tuple[int, str]]) -> list[dict]:
    chunks = []
    for page_number, page_text in pages:
        active_clause = "preamble"
        active_lines: list[str] = []
        local_index = 0

        def flush():
            nonlocal active_lines, local_index
            text = "\n".join(active_lines).strip()
            if not text:
                return
            paragraphs = re.split(r"\n\s*\n", text)
            current = ""
            for paragraph in paragraphs:
                pieces = [paragraph[i:i + MAX_CHARS] for i in range(0, len(paragraph), MAX_CHARS)] if len(paragraph) > MAX_CHARS else [paragraph]
                for piece in pieces:
                    candidate = f"{current}\n\n{piece}".strip()
                    if current and len(candidate) > MAX_CHARS:
                        chunks.append({"page_number": page_number, "clause_id": active_clause,
                                       "chunk_index": local_index, "content": current})
                        local_index += 1
                        current = piece
                    else:
                        current = candidate
            if current:
                chunks.append({"page_number": page_number, "clause_id": active_clause,
                               "chunk_index": local_index, "content": current})
                local_index += 1
            active_lines = []

        for line in page_text.splitlines():
            match = HEADING.match(line.strip())
            if match:
                flush()
                active_clause = match.group(2).rstrip(".")
                heading = " ".join(value for value in (match.group(1), match.group(2), match.group(3)) if value).strip()
                active_lines = [heading] if heading else []
            elif line.strip():
                active_lines.append(line.strip())
        flush()
    return chunks
