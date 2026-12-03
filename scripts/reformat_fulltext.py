"""Convert existing notes' full text from the old <details> block to the readable
callout format (cleaned body + separate References callout). Only that block is
replaced; everything else in the note is left as is. Safe to re-run.

Run:  uv run python scripts/reformat_fulltext.py [--dry-run]
"""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.config import notes_dir  # noqa: E402
from src.fulltext import note_section, read_from_note  # noqa: E402

_OLD_BLOCK = re.compile(r"<details>\s*<summary>Full text.*?</details>", re.S)


def main(dry_run: bool) -> None:
    changed = before = after = 0
    for f in sorted(notes_dir().glob("@*.md")):
        text = f.read_text(encoding="utf-8")
        if not _OLD_BLOCK.search(text):
            continue
        title = re.search(r"\*\*Title\*\*::\s*(.+)$", text, re.M)
        raw = read_from_note(text)
        section = note_section(raw, title.group(1).strip() if title else "")
        new = _OLD_BLOCK.sub(lambda m: section, text, count=1)
        before += len(text.split())
        after += len(new.split())
        changed += 1
        if not dry_run:
            f.write_text(new, encoding="utf-8")
    print(f"{'would convert' if dry_run else 'converted'} {changed} notes; words {before} -> {after}")


if __name__ == "__main__":
    main("--dry-run" in sys.argv)
