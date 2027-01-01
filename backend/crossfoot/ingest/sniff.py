"""Work out what a file really is from its bytes. Extensions lie, often innocently."""

from __future__ import annotations

from pathlib import Path

from ..errors import DocumentError

KINDS = {
    "pdf": "pdf",
    "png": "image",
    "jpeg": "image",
    "tiff": "image",
    "xlsx": "sheet",
    "xls": "sheet",
    "csv": "sheet",
}

ALLOWED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".xlsx", ".xls", ".csv"}


def sniff(path: Path, filename: str) -> str:
    """Return one of the KINDS keys or raise DocumentError."""
    with open(path, "rb") as f:
        head = f.read(8192)
    if not head:
        raise DocumentError("empty_file", "The file is empty (0 bytes).")

    # Some generators put junk before the header. Readers tolerate up to 1024 bytes of it.
    if b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+"):
        return "tiff"
    if head.startswith(b"PK\x03\x04"):
        return "xlsx"  # a docx lands here too and is turned away when the workbook is opened
    if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "xls"

    ext = Path(filename).suffix.lower()
    if ext == ".csv" and _looks_like_text(head):
        return "csv"
    if ext in ALLOWED_EXTENSIONS:
        raise DocumentError(
            "corrupt_file", f"The file is named {ext} but its contents are not valid {ext[1:].upper()} data."
        )
    raise DocumentError("unsupported_type", f"{ext or 'This file type'} is not supported.")


def _looks_like_text(head: bytes) -> bool:
    if head.startswith((b"\xff\xfe", b"\xfe\xff", b"\xef\xbb\xbf")):
        return True
    if b"\x00" in head:
        return False
    control = sum(b < 9 or 13 < b < 32 for b in head)
    return control / len(head) < 0.02
