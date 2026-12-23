"""Deterministic PDF -> Markdown conversion (pymupdf4llm) + helpers."""
from __future__ import annotations

import re
import unicodedata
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
    "abstract", "main", "main text", "summary", "graphical abstract", "highlights", "in brief", "introduction",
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


# ----- bioRxiv / medRxiv: margin line numbers and per-page banner -----

_PREPRINT_BANNER_RE = re.compile(r"(?im)^.*\b(?:bio|med)Rxiv preprint doi:.*$\n?")
# A number that could be a margin line number: at a line start (after an optional
# bullet or heading mark) or mid-line after a space, and followed by more text.
_LINENO_RE = re.compile(r"(?:(?<=^)|(?<=\s))(\d{1,4})(?=\s+[^\s%°.,;:)])", re.M)
_MAX_GAP = 10     # numbered lines the converter drops (blank, figure, table lines)
_MIN_CHAIN = 20   # fewer rising numbers than this is not a line-numbered paper


def is_preprint_server_text(md: str) -> bool:
    return bool(re.search(r"(?i)\b(?:bio|med)Rxiv preprint doi:", md or ""))


def strip_line_numbers(md: str) -> str:
    """Remove the running line numbers bioRxiv/medRxiv stamp in the margin.

    The numbers rise through the whole paper (1, 2, 4, 5 ... 103), some dropped by
    the converter. Candidates are every number that starts a line or follows a space;
    the longest rising chain (steps of 1..10) is the line numbers, so real numbers
    in the text (4.5-fold, 14C, citation ranges, years) are left alone."""
    md = _PREPRINT_BANNER_RE.sub("", md)
    lines = md.split("\n")
    cands = []  # (line index, start, end, value, at line start)
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("|", ">")):
            continue
        lead = re.match(r"(?:- |#{1,6}\s+)?", line).end()
        for m in _LINENO_RE.finditer(line):
            at_start = m.start() == lead
            if m.start() > 0 and not at_start and line[m.start() - 1] != " ":
                continue
            cands.append((i, m.start(), m.end(), int(m.group(1)), at_start))
    n = len(cands)
    score, prev = [0.0] * n, [-1] * n
    for k in range(n):
        score[k] = 1.0 + (0.01 if cands[k][4] else 0.0)
        for j in range(k):
            if 1 <= cands[k][3] - cands[j][3] <= _MAX_GAP and score[j] + 1 > score[k]:
                score[k], prev[k] = score[j] + 1 + (0.01 if cands[k][4] else 0.0), j
    if not n:
        return md
    end = max(range(n), key=score.__getitem__)
    chain = []
    while end != -1:
        chain.append(end)
        end = prev[end]
    if len(chain) < _MIN_CHAIN:
        return md
    for k in sorted(chain, reverse=True):
        i, a, b, _, at_start = cands[k]
        line = lines[i]
        tail = line[b:].lstrip(" ")
        head = line[:a]
        if at_start and head.strip() in ("-",):
            head = ""  # "- 12 text" was a bullet only because of the number
        lines[i] = head + tail
    return "\n".join(lines)


def clean_markdown(md: str, title: str = "") -> tuple[str, str]:
    """Raw pymupdf4llm output -> (readable body, reference list).

    Drops figure-text dumps, running headers/footers and page numbers, junk
    headings ("Article", figure panel labels) and stray <br>; re-levels headings
    (numbered "2.1" -> ###) and moves reference lists out of the body."""
    md = _PICTURE_RE.sub("", md or "")
    if is_preprint_server_text(md):
        md = strip_line_numbers(md)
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

    def tidy(text: str) -> str:
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    body = tidy(_fix_tables(_fix_text("\n".join(out))))
    return body, tidy(_fix_text("\n".join(r for r in refs if r.strip())))


# Words whose fi/ff/fl ligature the PDF dropped ("signifcant"). Matched at a word
# start; capitalised too, except "ofer" (a first name).
_LIGATURES = {
    "signifcan": "significan", "insignifcan": "insignifican", "specifc": "specific",
    "efect": "effect", "efcien": "efficien", "efcac": "efficac", "afect": "affect",
    "diferen": "differen", "difer": "differ", "flter": "filter", "unflter": "unfilter",
    "frst": "first", "identifed": "identified", "identifes": "identifies",
    "classifc": "classific", "profl": "profil", "defne": "define", "defni": "defini",
    "fnd": "find", "fnal": "final", "fgure": "figure", "ofer": "offer", "sufcien": "sufficien",
    "infammat": "inflammat", "fuorescen": "fluorescen", "confrm": "confirm",
    "modifc": "modific", "modifed": "modified", "beneft": "benefit", "amplifed": "amplified",
    "amplifc": "amplific", "workfow": "workflow", "quantifed": "quantified",
    "quantifc": "quantific", "verifed": "verified", "magnifc": "magnific", "fxed": "fixed",
    "confict": "conflict", "infuen": "influen", "refect": "reflect", "fuid": "fluid",
}
_LIGATURES.update({k.capitalize(): v.capitalize() for k, v in list(_LIGATURES.items()) if k != "ofer"})
_LIGATURE_RE = re.compile(r"\b(" + "|".join(sorted(_LIGATURES, key=len, reverse=True)) + r")")


def _fix_text(text: str) -> str:
    text = re.sub("[ﬀ-ﬆ]", lambda m: unicodedata.normalize("NFKC", m.group(0)), text)
    text = _LIGATURE_RE.sub(lambda m: _LIGATURES[m.group(1)], text)
    # Math set in italics comes out as "_≥_4_._2": unwrap single symbols.
    text = re.sub(r"_([.,±≥≤<>=×−+~])_", r"\1", text)
    return re.sub(r"(?<=[±≥≤<>=])_(?=[\d.])", "", text)


def _is_figure_table(rows: list[str]) -> bool:
    """A figure read as a grid: several cells that are stacks of numbers."""
    stacks = 0
    for cell in "|".join(rows).split("|"):
        parts = cell.split("<br>")
        nums = re.findall(r"-?\d*\.\d+|\d+", cell)
        if len(parts) >= 3 and len(nums) >= 6:
            stacks += 1
    return stacks >= 3


def _fix_tables(text: str) -> str:
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        if not lines[i].startswith("|"):
            out.append(lines[i])
            i += 1
            continue
        j = i
        while j < len(lines) and lines[j].startswith("|"):
            j += 1
        rows = lines[i:j]
        i = j
        if len(rows) < 2 or not re.fullmatch(r"\|[\s:|-]+\|?", rows[1].strip()):
            # Not a table (no header separator): margin line numbers, stamps.
            out += [s for s in (r.strip("| ").strip() for r in rows) if s and not s.isdigit()]
            continue
        if _is_figure_table(rows):
            continue  # its caption stays in the text
        width = _cells(rows[1]) if len(rows) > 1 else 0
        for row in rows:
            row = re.sub(r"\s*<br>\s*", " ", row.replace("-<br>", "-"))
            out.append(_escape_math_pipes(row, width))
    return "\n".join(out)


def _cells(row: str) -> int:
    return len(re.findall(r"(?<!\\)\|", row))


def _escape_math_pipes(row: str, width: int) -> str:
    """A row with more borders than the header has math pipes (|LFC|) in it:
    escape underscore-adjacent pipes until the count fits. Valid rows are untouched."""
    while width and _cells(row) > width:
        inner = row[1:-1]
        m = (re.search(r"(?<=_)\|(?=_)", inner) or re.search(r"(?<=_)\|(?= )", inner)
             or re.search(r"(?<=_)(?<!\\)\||(?<!\\)\|(?=_)", inner))
        if not m:
            break
        k = m.start() + 1
        row = row[:k] + "\\|" + row[k + 1:]
    return re.sub(r"_(?=\\\|)|(?<=\\\|)_", "", row)


REFS_HEADING = "## References"


def _uncallout(block: str) -> str:
    return "\n".join(re.sub(r"^> ?", "", line) for line in block.splitlines()).strip()


def split_note(note_text: str) -> tuple[str, str, bool]:
    """(body, references, already_clean) from a note's full-text section, in any
    format: the old <details> block (raw), callouts, or plain headings."""
    old = re.search(r"<summary>Full text.*?</summary>\s*(.*)</details>", note_text, re.S)
    if old:
        return old.group(1).strip(), "", False
    m = re.search(r"^> \[!note\]- Full text\n((?:>.*\n?)*)", note_text, re.M)
    if m:
        r = re.search(r"^> \[!quote\]- References\n((?:>.*\n?)*)", note_text, re.M)
        return _uncallout(m.group(1)), _uncallout(r.group(1)) if r else "", True
    m = re.search(r"^# Full text\n(.*)", note_text, re.M | re.S)
    if not m:
        return "", "", True
    body, _, refs = m.group(1).rpartition("\n" + REFS_HEADING + "\n")
    if not body:  # no references section
        body, refs = refs, ""
    return body.strip(), refs.strip(), True


def read_from_note(note_text: str) -> str:
    """The paper body stored in a note (no references)."""
    return split_note(note_text)[0]


def section(body: str, refs: str) -> str:
    """The note's full-text section: plain Markdown, so every heading folds in Obsidian."""
    return body + (f"\n\n{REFS_HEADING}\n\n{refs}" if refs else "")


def note_section(raw_md: str, title: str = "") -> str:
    return section(*clean_markdown(raw_md, title))


def guess_abstract(body: str) -> str:
    """Abstract from the cleaned body when no registry has one: the text under an
    Abstract/Summary heading, else the longest paragraph before the first heading."""
    m = re.search(r"^#+ (?:abstract|summary)\s*\n(.*?)(?=^#)", body, re.I | re.M | re.S)
    if m:
        paras = [m.group(1)]
    else:
        paras = re.split(r"\n\s*\n", re.split(r"^#", body, maxsplit=1, flags=re.M)[0])
    paras = [p for p in paras if not p.lstrip().startswith((">", "|"))]
    best = max(paras, key=lambda p: len(p.split()), default="")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>|[*_]{1,2}", "", best)).strip()
    text = re.sub(r"^(?:abstract|summary)[\s:.-]+", "", text, flags=re.I)
    # Must read like an abstract: a sentence start and a sensible length.
    ok = 60 <= len(text.split()) <= 600 and text[:1].isupper()
    return text if ok else ""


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
