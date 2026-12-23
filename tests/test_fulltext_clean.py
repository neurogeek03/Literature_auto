"""Readable full text for notes. Offline: stdlib unittest, no PDFs."""
import unittest

from src.fulltext import clean_markdown, guess_abstract, note_section, split_note

RAW = """# **A Great Paper**

**Ann Lee**<sup>1</sup>

### **1. Introduction**

Intro text with a<br>break.

###### **(a)**

<!-- Start of picture text -->
GENE1 GENE2 0.5<br>0.7
<!-- End of picture text -->

A Great Paper running header

2

#### **2.1. Results here**

More text.

A Great Paper running header

3

#### Article

#### Discussion

Discussion text.

A Great Paper running header

1. Smith, J. et al. A cited paper. _Nature_ **1**, 2 (2020).

#### Online content

Box text.

2. Jones, K. & Wu, L. Another one. _Cell_ **3**, 4 (2021).

| a | b |
|---|---|
| x | y<br>z |
"""


class Clean(unittest.TestCase):
    def setUp(self):
        self.body, self.refs = clean_markdown(RAW, "A Great Paper")

    def test_headings(self):
        self.assertIn("## 1. Introduction", self.body)
        self.assertIn("### 2.1. Results here", self.body)
        self.assertIn("## Discussion", self.body)
        for junk in ("A Great Paper\n", "(a)", "Article", "**1."):
            self.assertNotIn("# " + junk, self.body)

    def test_furniture_removed(self):
        self.assertNotIn("picture text", self.body)
        self.assertNotIn("running header", self.body)
        self.assertNotIn("\n2\n", self.body)
        self.assertIn("with a break", self.body)
        self.assertIn("| x | y z |", self.body)  # wrapped cell text joined

    def test_references_split_out(self):
        self.assertIn("Smith, J.", self.refs)
        self.assertIn("Jones, K.", self.refs)  # after a box, still a reference
        self.assertNotIn("Smith, J.", self.body)
        self.assertIn("Box text.", self.body)


class NoteFormat(unittest.TestCase):
    def test_plain_round_trip(self):
        sec = note_section(RAW, "A Great Paper")
        self.assertIn("\n## 1. Introduction\n", sec)
        self.assertNotIn("> ", sec.split("## References")[0])  # no callout box
        note = "# Metadata\n\n# Full text\n" + sec + "\n"
        body, refs, clean = split_note(note)
        self.assertTrue(clean)
        self.assertIn("## 1. Introduction", body)
        self.assertIn("Smith, J.", refs)
        self.assertNotIn("Smith, J.", body)

    def test_reads_old_details_format(self):
        old = "# Full text\n<details>\n<summary>Full text (Markdown)</summary>\n\nHello world\n\n</details>\n"
        self.assertEqual(split_note(old), ("Hello world", "", False))

    def test_reads_callout_format(self):
        note = "# Full text\n> [!note]- Full text\n> ## Intro\n>\n> Text.\n\n> [!quote]- References\n> 1. Ref.\n"
        self.assertEqual(split_note(note), ("## Intro\n\nText.", "1. Ref.", True))

    def test_abstract_from_text(self):
        para = "We " + " ".join(["word"] * 70)
        self.assertEqual(guess_abstract(f"**Ann Lee**\n\n**{para}**\n\n## 1. Introduction\n\nx"), para)
        self.assertEqual(guess_abstract(f"Short line\n\n## Abstract\n\n{para}\n\n## Intro\n"), para)
        self.assertEqual(guess_abstract("too short\n\n## Intro"), "")


class Tables(unittest.TestCase):
    def test_math_pipes_escaped_only_when_needed(self):
        md = "|**A**|**B**|\n|---|---|\n|LINCS|_|_LFC_| ≥_2_._0|\n|_MS_|_UB_|\n"
        body = clean_markdown(md)[0]
        self.assertIn("|LINCS|\\|LFC\\| ≥2.0|", body)
        self.assertIn("|_MS_|_UB_|", body)  # italic cells are not math
        self.assertEqual(clean_markdown(body)[0], body)  # stable on a second run

    def test_figure_grid_dropped(self):
        grid = "|x|y|z|\n|---|---|---|\n" + "|.1 .2<br>.3 .4<br>.5 .6|.1 .2<br>.3 .4<br>.5 .6|.1 .2<br>.3 .4<br>.5 .6|\n"
        body = clean_markdown("Text.\n\n" + grid + "\n**Figure 1** | Caption.")[0]
        self.assertNotIn("|", body.replace("**Figure 1** |", ""))
        self.assertIn("Caption.", body)

    def test_margin_numbers_are_not_tables(self):
        self.assertEqual(clean_markdown("Line one\n\n| 2\n| 3\n\nLine two")[0], "Line one\n\nLine two")

    def test_ligatures(self):
        body = clean_markdown("Signifcant efects after fltering. Unfltered. Ofer Smith.")[0]
        self.assertEqual(body, "Significant effects after filtering. Unfiltered. Ofer Smith.")

    def test_biorxiv_line_numbers(self):
        banner = "bioRxiv preprint doi: https://doi.org/10.1101/2026.01.01.1; this version posted January 1, 2026."
        words = ["alpha", "beta", "gamma", "delta"]
        paras = []
        n = 4
        while n < 90:
            paras.append(" ".join(f"{n + i} {words[i % 4]}{n + i}x 4.5-fold<sup>14</sup>C 200 mice" for i in range(3)))
            n += 3
        raw = f"- 1 **Title Line**\n\n- 2 Ann Lee<sup>1</sup>\n\n{banner}\n\n## 3 Abstract\n\n" + f"\n\n{banner}\n\n".join(paras)
        body = clean_markdown(raw)[0]
        self.assertNotIn("bioRxiv preprint", body)
        self.assertTrue(body.startswith("**Title Line**\n\nAnn Lee<sup>1</sup>"))
        self.assertIn("## Abstract", body)
        self.assertNotRegex(body, r"(?<![\w.>])(?:[3-9]\d|[1-8]\d)\s+(?:alpha|beta|gamma|delta)")
        self.assertIn("alpha4x 4.5-fold<sup>14</sup>C 200 mice", body)  # real numbers kept

    def test_no_line_number_strip_without_banner(self):
        raw = "\n\n".join(f"{i} " + "word" * (i % 7 + 1) + f" x{i} " + "filler" * i for i in range(1, 40))
        self.assertIn("\n\n12 wordwordwordwordwordword x12 ", clean_markdown(raw)[0])


if __name__ == "__main__":
    unittest.main()
