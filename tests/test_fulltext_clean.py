"""Readable full text for notes. Offline: stdlib unittest, no PDFs."""
import unittest

from src.fulltext import callout, clean_markdown, note_section, read_from_note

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

| a | b<br>c |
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
        self.assertIn("| a | b<br>c |", self.body)  # table cells keep their breaks

    def test_references_split_out(self):
        self.assertIn("Smith, J.", self.refs)
        self.assertIn("Jones, K.", self.refs)  # after a box, still a reference
        self.assertNotIn("Smith, J.", self.body)
        self.assertIn("Box text.", self.body)


class NoteFormat(unittest.TestCase):
    def test_callout_round_trip(self):
        section = note_section(RAW, "A Great Paper")
        self.assertTrue(section.startswith("> [!note]- Full text\n"))
        self.assertIn("> [!quote]- References", section)
        note = "# Full text\n" + section + "\n"
        text = read_from_note(note)
        self.assertIn("## 1. Introduction", text)
        self.assertNotIn("Smith, J.", text)

    def test_reads_old_details_format(self):
        old = "# Full text\n<details>\n<summary>Full text (Markdown)</summary>\n\nHello world\n\n</details>\n"
        self.assertEqual(read_from_note(old), "Hello world")

    def test_blank_lines_stay_in_callout(self):
        self.assertEqual(callout("note", "X", "a\n\nb"), "> [!note]- X\n> a\n>\n> b")


if __name__ == "__main__":
    unittest.main()
