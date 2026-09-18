"""Signature-based file-type detection - checks the actual bytes, not the
filename extension, so an upload's real format decides which extractor
runs (src/ingest.py's parse_upload dispatcher), not whatever a client
happened to name the file.

.xlsx and .docx are both OOXML - a ZIP container with the same outer
"PK\\x03\\x04" signature - so telling them apart needs a peek inside the
zip for a format-specific top-level entry (xl/ vs word/). Uses only the
stdlib zipfile module - no new dependency for detection itself.
"""

import io
import zipfile

PDF_MAGIC = b"%PDF"
ZIP_MAGIC = b"PK\x03\x04"


def detect_file_type(file_bytes: bytes) -> str:
    """Returns "xlsx", "docx", "pdf", or "unknown"."""
    if file_bytes[:4] == PDF_MAGIC:
        return "pdf"

    if file_bytes[:4] == ZIP_MAGIC:
        try:
            with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
                names = zf.namelist()
        except zipfile.BadZipFile:
            return "unknown"
        if any(n.startswith("xl/") for n in names):
            return "xlsx"
        if any(n.startswith("word/") for n in names):
            return "docx"

    return "unknown"
