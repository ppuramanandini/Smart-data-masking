"""Validation and text extraction for Knowledge Base uploads (Task 08): PDF, DOCX and TXT only.

Uploaded documents are UNTRUSTED. Nothing in them is executed or followed:

* the file name is reduced to a safe display name (never used as a path; the bytes are stored in MySQL);
* the extension must be allowed AND the content must match it (magic bytes / structure), whatever the browser sent;
* PDF: must start with ``%PDF-`` and end with ``%%EOF``; encrypted files and files with active content (JavaScript,
  launch actions, embedded files, XFA forms, rich media) are rejected; text is extracted with pypdf, page by page;
* DOCX: a bounded ZIP (member count, total and per-member size, compression ratio against ZIP bombs, no absolute or
  ``..`` member names, no macros or embedded OLE objects); ``word/document.xml`` is parsed only after DTDs and
  entity declarations are ruled out (no XXE / entity expansion); headings become section names;
* TXT: UTF-8 only, no NUL bytes; headings are detected from simple patterns.

Every rejection raises :class:`DocumentRejected` with a fixed reason code (shown to the uploader and audited).
"""

from __future__ import annotations

import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass
from xml.etree import ElementTree

MIME = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
}
MAX_ZIP_MEMBERS = 400
MAX_ZIP_TOTAL = 60 * 1024 * 1024
MAX_ZIP_RATIO = 150
MAX_XML_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 3_000_000
PDF_ACTIVE = (b"/JavaScript", b"/JS", b"/Launch", b"/EmbeddedFile", b"/RichMedia", b"/XFA", b"/SubmitForm", b"/ImportData")
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NAME_OK = re.compile(r"[^A-Za-z0-9 ._()\-]")
_HEADING = re.compile(r"^(#{1,6}\s+\S.*|\d+(\.\d+)*[.)]?\s+[A-Z].{0,90}|[A-Z][A-Z0-9 ,:&/()\-]{3,90})$")


class DocumentRejected(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Block:
    """One paragraph of extracted text, with where it came from."""

    page: int | None
    section: str | None
    text: str


@dataclass(frozen=True)
class Extracted:
    blocks: list[Block]
    page_count: int | None


def safe_filename(name: str) -> tuple[str, str]:
    """(display name, extension). Directory parts, control characters and unusual symbols are removed."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = "".join(ch for ch in unicodedata.normalize("NFKC", base) if unicodedata.category(ch)[0] != "C")
    base = _NAME_OK.sub("_", base).strip(" .")
    if "." not in base:
        raise DocumentRejected("unsupported_type")
    stem, ext = base.rsplit(".", 1)
    ext = "." + ext.lower()
    if ext not in MIME:
        raise DocumentRejected("unsupported_type")
    stem = re.sub(r"_{2,}", "_", stem).strip(" ._") or "document"
    return (stem[:110] + ext), ext


def sniff(ext: str, data: bytes) -> str:
    """The content type the bytes really have; raises if it does not match the extension."""
    if not data:
        raise DocumentRejected("empty_file")
    if ext == ".pdf":
        if not data.startswith(b"%PDF-"):
            raise DocumentRejected("content_type_mismatch")
        if b"%%EOF" not in data[-2048:]:
            raise DocumentRejected("corrupt_file")
        return MIME[ext]
    if ext == ".docx":
        if not data.startswith(b"PK\x03\x04"):
            raise DocumentRejected("content_type_mismatch")
        return MIME[ext]
    if b"\x00" in data:
        raise DocumentRejected("content_type_mismatch")
    try:
        data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise DocumentRejected("not_utf8_text") from None
    return MIME[ext]


def extract(ext: str, data: bytes, *, max_pages: int) -> Extracted:
    if ext == ".pdf":
        return _pdf(data, max_pages)
    if ext == ".docx":
        return _docx(data)
    return _txt(data)


# ---------------------------------------------------------------------------------------------- formats


def _clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(ch if ch in "\n\t" or unicodedata.category(ch)[0] != "C" else " " for ch in text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _paragraphs(text: str, page: int | None, section: str | None) -> tuple[list[Block], str | None]:
    blocks: list[Block] = []
    for para in re.split(r"\n\s*\n", text):
        lines = [ln.strip() for ln in para.splitlines() if ln.strip()]
        body: list[str] = []
        for i, ln in enumerate(lines):
            # a heading: a recognised pattern, or a short first line without end punctuation followed by body text
            short_title = i == 0 and len(lines) > 1 and len(ln) <= 60 and ln[:1].isupper() and len(ln.split()) <= 8
            if len(ln) <= 90 and (_HEADING.match(ln) or short_title) and not ln.endswith((".", ",", ";", ":")):
                if body:
                    blocks.append(Block(page, section, _clean(" ".join(body))))
                    body = []
                section = _clean(ln.lstrip("#").strip())[:200]
            else:
                body.append(ln)
        if body:
            blocks.append(Block(page, section, _clean(" ".join(body))))
    return [b for b in blocks if b.text], section


def _txt(data: bytes) -> Extracted:
    text = data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    if len(text) > MAX_TEXT_CHARS:
        raise DocumentRejected("too_much_text")
    blocks, _ = _paragraphs(text, None, None)
    return Extracted(blocks, None)


def _pdf(data: bytes, max_pages: int) -> Extracted:
    if any(marker in data for marker in PDF_ACTIVE):
        raise DocumentRejected("active_content")
    try:
        from pypdf import PdfReader
        from pypdf.errors import PdfReadError

        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise DocumentRejected("encrypted_pdf")
        pages = reader.pages
        if len(pages) > max_pages:
            raise DocumentRejected("too_many_pages")
        blocks: list[Block] = []
        section: str | None = None
        total = 0
        for number, page in enumerate(pages, start=1):
            text = page.extract_text() or ""
            total += len(text)
            if total > MAX_TEXT_CHARS:
                raise DocumentRejected("too_much_text")
            page_blocks, section = _paragraphs(text.replace("\r", "\n"), number, section)
            blocks += page_blocks
        return Extracted(blocks, len(pages))
    except DocumentRejected:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError, OSError):
        raise DocumentRejected("corrupt_file") from None


def _docx(data: bytes) -> Extracted:
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise DocumentRejected("corrupt_file") from None
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ZIP_MEMBERS or sum(i.file_size for i in infos) > MAX_ZIP_TOTAL:
            raise DocumentRejected("archive_too_large")
        names = set()
        for info in infos:
            name = info.filename
            if name.startswith(("/", "\\")) or ".." in name.replace("\\", "/").split("/") or ":" in name:
                raise DocumentRejected("unsafe_archive_path")
            if info.compress_size and info.file_size / info.compress_size > MAX_ZIP_RATIO:
                raise DocumentRejected("archive_bomb")
            lowered = name.lower()
            if lowered.endswith("vbaproject.bin") or "/embeddings/" in lowered or "activex" in lowered:
                raise DocumentRejected("active_content")
            names.add(name)
        if "[Content_Types].xml" not in names or "word/document.xml" not in names:
            raise DocumentRejected("corrupt_file")
        if b"macroEnabled" in zf.read("[Content_Types].xml"):
            raise DocumentRejected("active_content")
        info = zf.getinfo("word/document.xml")
        if info.file_size > MAX_XML_BYTES:
            raise DocumentRejected("archive_too_large")
        xml = zf.read(info)
    if b"<!DOCTYPE" in xml or b"<!ENTITY" in xml:
        raise DocumentRejected("unsafe_xml")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError:
        raise DocumentRejected("corrupt_file") from None
    blocks: list[Block] = []
    section: str | None = None
    total = 0
    for p in root.iter(f"{W}p"):
        style_el = p.find(f"{W}pPr/{W}pStyle")
        style = (style_el.get(f"{W}val") or "") if style_el is not None else ""
        parts = []
        for el in p.iter():
            if el.tag == f"{W}t" and el.text:
                parts.append(el.text)
            elif el.tag in (f"{W}tab", f"{W}br"):
                parts.append(" ")
        text = _clean("".join(parts))
        total += len(text)
        if total > MAX_TEXT_CHARS:
            raise DocumentRejected("too_much_text")
        if not text:
            continue
        if style.lower().startswith(("heading", "title")):
            section = text[:200]
        else:
            blocks.append(Block(None, section, text))
    return Extracted(blocks, None)
