"""Bring existing notes' full text to the current format: cleaned Markdown under
'# Full text' (every heading folds in Obsidian) and a '## References' section.
Reads the old <details> block and the interim callout format. Also fills a missing
abstract from the paper text. Nothing else in the note changes. Safe to re-run.

Run:  uv run python scripts/reformat_fulltext.py [--dry-run] [--only Wang_2026]
"""
import argparse
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import notes_dir  # noqa: E402
from src.fulltext import _fix_text, clean_markdown, guess_abstract, section, split_note  # noqa: E402

_NO_ABSTRACT = "> (no abstract available)"


def convert(text: str) -> str:
    head, sep, _ = text.partition("# Full text\n")
    if not sep:
        return text
    body, refs, clean = split_note(text)
    title = re.search(r"\*\*Title\*\*::\s*(.+)$", text, re.M)
    # The cleanup is stable, so already-converted notes just pick up newer fixes.
    body, found = clean_markdown(body, title.group(1).strip() if title else "")
    refs = _fix_text(refs) if clean else found
    if _NO_ABSTRACT in head:
        abstract = guess_abstract(body)
        if abstract:
            head = head.replace(_NO_ABSTRACT, "> " + abstract, 1)
    return head + sep + section(body, refs) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--only", help="one citekey, e.g. Wang_2026")
    a = ap.parse_args()
    files = [notes_dir() / f"@{a.only}.md"] if a.only else sorted(notes_dir().glob("@*.md"))
    changed = abstracts = 0
    for f in files:
        text = f.read_text(encoding="utf-8")
        new = convert(text)
        if new == text:
            continue
        changed += 1
        abstracts += _NO_ABSTRACT in text and _NO_ABSTRACT not in new
        if not a.dry_run:
            f.write_text(new, encoding="utf-8")
    print(f"{'would update' if a.dry_run else 'updated'} {changed} notes ({abstracts} abstracts filled)")


if __name__ == "__main__":
    main()
