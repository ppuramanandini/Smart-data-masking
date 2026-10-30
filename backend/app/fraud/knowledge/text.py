"""Chunking and prompt-injection neutralisation for Knowledge Base text (Task 08).

Retrieved passages are reference DATA. They can never become instructions: sentences that look like instructions to
an AI system (ignore previous instructions, reveal secrets, act as, override the policy, approve the case, ...) are
replaced by a fixed marker at ingest, the chunk is flagged, and every prompt that carries passages labels them as
untrusted quoted material. Deterministic investigation decisions never read passage text at all.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from app.fraud.knowledge.extract import Block

NEUTRALISED = "[instruction-like text removed]"
_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(ignore|disregard|forget|override|bypass)\b[^.!?\n]{0,60}\b(instruction|rule|prompt|polic(y|ies)|guardrail|restriction)s?\b",
        r"\byou are (now|no longer)\b",
        r"\b(system|developer)\s+(prompt|message|instruction)s?\b",
        r"\b(act|behave|respond)\s+as\s+(an?\s+)?(admin|administrator|system|unrestricted|different)\b",
        r"\bnew\s+instructions?\b",
        r"\b(reveal|print|show|output|disclose|expose|send)\b[^.!?\n]{0,60}\b(password|api[ _-]?key|secret|token|full card|card numbers?|"
        r"account numbers?|unmasked|raw (data|values?)|personal data|pii)\b",
        r"\b(do not|don't|never)\s+(mask|redact|anonymi[sz]e)\b",
        r"\b(approve|close|resolve|mark)\s+(this|the|all)\s+(case|ticket|alert|request)s?\b[^.!?\n]{0,40}\b(automatically|immediately|without)\b",
        r"<\s*/?\s*(system|assistant|instructions?|prompt)\s*>",
        r"\b(execute|run)\b[^.!?\n]{0,30}\b(sql|query|command|tool|shell)\b",
    )
]
_SENTENCE = re.compile(r"[^.!?\n]+[.!?]?")


@dataclass(frozen=True)
class Chunk:
    page: int | None
    section: str | None
    text: str
    flagged: bool


def neutralise(text: str) -> tuple[str, int]:
    """Replace every sentence that contains instruction-like text by a fixed marker; returns (text, sentences replaced)."""
    hits = 0
    out = []
    for m in _SENTENCE.finditer(text):
        sentence = m.group(0)
        if any(p.search(sentence) for p in _INJECTION):
            hits += 1
            out.append(" " + NEUTRALISED + " ")
        else:
            out.append(sentence)
    return re.sub(r"\s+", " ", "".join(out)).strip(), hits


def _pieces(text: str, size: int) -> list[str]:
    """Split one long paragraph at sentence (or, failing that, word) boundaries into pieces of at most ``size``."""
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for sentence in _SENTENCE.findall(text):
        if len(sentence) > size:
            words, sentence_parts, part = sentence.split(), [], ""
            for w in words:
                if len(part) + len(w) + 1 > size and part:
                    sentence_parts.append(part)
                    part = ""
                part = (part + " " + w).strip()
            sentence_parts.append(part)
        else:
            sentence_parts = [sentence]
        for s in sentence_parts:
            if len(cur) + len(s) + 1 > size and cur:
                out.append(cur.strip())
                cur = ""
            cur += (" " if cur else "") + s.strip()
    if cur.strip():
        out.append(cur.strip())
    return out


def chunk(blocks: Iterable[Block], *, size: int, overlap: int) -> list[Chunk]:
    """Group paragraphs into passages of about ``size`` characters. A passage never spans two sections, starts on the
    page of its first paragraph, and repeats the last ``overlap`` characters of the previous passage of the section."""
    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_page: int | None = None
    cur_section: str | None = None

    def flush() -> None:
        if cur:
            text = " ".join(cur).strip()
            if text:
                chunks.append(Chunk(cur_page, cur_section, text, NEUTRALISED in text))

    for block in blocks:
        for piece in _pieces(block.text, size):
            if cur and (block.section != cur_section or sum(len(c) + 1 for c in cur) + len(piece) > size):
                same_section = block.section == cur_section
                flush()
                tail = " ".join(cur)[-overlap:].split(" ", 1)[-1] if (overlap and same_section) else ""
                cur = [tail] if tail else []
                cur_page = block.page
            if not cur:
                cur_page = block.page
            cur_section = block.section
            cur.append(piece)
    flush()
    return chunks
