"""Deterministic PDF -> Markdown conversion (pymupdf4llm) + helpers."""
from __future__ import annotations

import re
from pathlib import Path

import fitz  # PyMuPDF
import pymupdf4llm

_DOI_IN_XMP_RE = re.compile(r"10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")


def first_pages_text(pdf_path: str | Path, n: int = 2) -> str:
    """Plain text of the first n pages — used for DOI detection."""
    text_parts = []
    with fitz.open(pdf_path) as doc:
        for i, page in enumerate(doc):
            if i >= n:
                break
            text_parts.append(page.get_text())
    return "\n".join(text_parts)


def to_markdown(pdf_path: str | Path) -> str:
    """Full paper as Markdown. Deterministic, CPU, no ML model."""
    return pymupdf4llm.to_markdown(str(pdf_path))


# ----- readable full text for notes -----

_REF_HEAD_RE = re.compile(
    r"(?i)^(?:#{1,6}\s*)?[*_\s]*(references(?: and notes)?|bibliography|literature cited|"
    r"works cited|cited literature)[*_\s:]*$"
)
# "12. Hoekzema, E. et al. ... (2017)." -- one numbered citation.
_REF_LINE_RE = re.compile(r"^(?:- )?\[?(\d{1,3})[.\]]\s+[A-Z][\w'’-]+(?: [a-z]{1,3})?(?:[ -][A-Z][\w'’-]+)*,\s+[A-Z].*\((?:19|20)\d\d\)")
# Top-level section names (letters only, lower case).
_SECTIONS = {
    "abstract", "summary", "graphical abstract", "highlights", "in brief", "introduction",
    "background", "results", "results and discussion", "discussion", "conclusion",
    "conclusions", "methods", "materials and methods", "methods summary",
    "materials and methods summary", "starmethods", "star methods", "online methods",
    "experimental procedures", "acknowledgments", "acknowledgements",
    "author contributions", "competing interests", "declaration of interests",
    "data availability", "code availability", "supplementary materials",
    "supplementary information", "extended data", "appendix", "online content",
}
_PICTURE_RE = re.compile(r"<!-- Start of picture text -->.*?<!-- End of picture text -->", re.S)
# Journal furniture that the converter mistakes for headings.
_JUNK_HEADINGS = {
    "article", "articles", "research article", "research", "ll", "open access",
    "check for updates", "view the article online", "cell press",
}


def _heading_text(s: str) -> str:
    return re.sub(r"[*_]+", "", s).strip()


def clean_markdown(md: str, title: str = "") -> tuple[str, str]:
    """Raw pymupdf4llm output -> (readable body, reference list).

    Drops figure-text dumps, running headers/footers and page numbers, junk
    headings ("Article", figure panel labels) and stray <br>; re-levels headings
    (numbered "2.1" -> ###) and moves reference lists out of the body."""
    md = _PICTURE_RE.sub("", md or "")
    lines = md.splitlines()

    # Running headers/footers: the same short line on many pages (page numbers vary).
    def key(s: str) -> str:
        return re.sub(r"\d+", "#", s.strip())

    counts: dict[str, int] = {}
    head_counts: dict[str, int] = {}
    for line in lines:
        s = line.strip()
        h = re.match(r"#{1,6}\s+(.*)", s)
        if h:
            t = _heading_text(h.group(1)).lower()
            head_counts[t] = head_counts.get(t, 0) + 1
        elif s and len(s) < 120 and not s.startswith("|"):
            counts[key(s)] = counts.get(key(s), 0) + 1

    body: list = []  # text lines, or (original level, text) for headings
    refs: list[str] = []
    in_refs = seen_refs = False
    for line in lines:
        s = line.strip()
        if _REF_HEAD_RE.match(s):
            in_refs = seen_refs = True
            continue
        cite = _REF_LINE_RE.match(s)
        # Nature: the list has no heading and is split around boxes and sections.
        if cite and (seen_refs or cite.group(1) == "1"):
            seen_refs = True
            refs.append(line.rstrip())
            continue
        h = re.match(r"(#{1,6})\s+(.*)", s)
        if h:
            text = _heading_text(h.group(2))
            low = text.lower()
            if (not text or low in _JUNK_HEADINGS or re.fullmatch(r"\(?[a-z]\)?", low)
                    or (title and low == title.strip().lower()) or head_counts.get(low, 0) >= 3):
                continue
            in_refs = False
            body.append((len(h.group(1)), text))
            continue
        if re.fullmatch(r"\d{1,4}", s) or (s and not s.startswith("|") and counts.get(key(s), 0) >= 3):
            continue
        if not s.startswith("|"):
            line = line.replace("<br>", " ")
        (refs if in_refs else body).append(line.rstrip())

    # Heading levels: standard sections ##, numbered by numbering ("2.1" ###), others ###.
    out: list[str] = []
    for x in body:
        if isinstance(x, tuple):
            num = re.match(r"(?:[A-Z]\.)?(\d+(?:\.\d+)*)\.?\s", x[1])
            if num:
                level = min(2 + num.group(1).count("."), 5)
            else:
                level = 2 if re.sub(r"[^a-z ]", "", x[1].lower()).strip() in _SECTIONS else 3
            out += ["", "#" * level + " " + x[1], ""]
        else:
            out.append(x)

    def tidy(ls: list[str]) -> str:
        return re.sub(r"\n{3,}", "\n\n", "\n".join(ls)).strip()

    return tidy(out), tidy([r for r in refs if r.strip()])


def callout(kind: str, label: str, text: str) -> str:
    """Collapsed Obsidian callout. Obsidian renders Markdown inside it (unlike <details>)."""
    lines = [f"> [!{kind}]- {label}"]
    lines += [f"> {line}" if line.strip() else ">" for line in text.splitlines()]
    return "\n".join(lines)


def read_from_note(note_text: str) -> str:
    """The full text stored in a note, in the old <details> or the callout format."""
    old = re.search(r"<summary>Full text.*?</summary>\s*(.*)</details>", note_text, re.S)
    if old:
        return old.group(1).strip()
    m = re.search(r"^> \[!note\]- Full text\n((?:>.*\n?)*)", note_text, re.M)
    if not m:
        return ""
    return "\n".join(re.sub(r"^> ?", "", line) for line in m.group(1).splitlines()).strip()


def note_section(raw_md: str, title: str = "") -> str:
    """The note's full-text section: body callout + references callout."""
    body, refs = clean_markdown(raw_md, title)
    out = callout("note", "Full text", body)
    if refs:
        out += "\n\n" + callout("quote", "References", refs)
    return out


def word_count(text: str) -> int:
    return len(text.split())


def embedded_metadata(pdf_path: str | Path) -> dict:
    """PDF document-info + XMP metadata (title/author/subject + any embedded DOI).

    Used to recover identity when no DOI appears in the body text (e.g. old
    Elsevier/ScienceDirect PDFs that stamp the PII in the document title but print
    no DOI anywhere). Returns the ``fitz`` info dict (keys: ``title``, ``author``,
    ``subject``, ``keywords``, ...) plus a ``doi`` key scraped from the XMP packet
    when present. Best-effort: a malformed/unreadable PDF yields ``{}``.
    """
    try:
        with fitz.open(pdf_path) as doc:
            info = dict(doc.metadata or {})
            try:
                xmp = doc.get_xml_metadata() or ""
            except Exception:
                xmp = ""
        if xmp:
            m = _DOI_IN_XMP_RE.search(xmp)
            if m:
                info["doi"] = m.group(0).rstrip(").,;")
        return info
    except Exception:
        return {}
