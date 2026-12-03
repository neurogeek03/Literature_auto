"""A DOI scraped from the reference list must not become the paper's identity.
Offline: stdlib unittest, no network."""
import unittest

from src.metadata import guess_authors_from_text, title_on_first_page

HEAD = """2026-12-01
Predicting Transcriptional Responses to
Diverse Perturbations with CellGemma
Eric Wang*,1, Parsa Mahmoudieh*,1, Wei Zhou2,a, Daniel Zhu2,b and Shekoofeh Azizi†,1
1Google DeepMind, 2University of Pennsylvania, 3Google Research
Predicting how cells respond to genetic, chemical, and immunological interventions is central to
elucidating cellular biology and guiding therapeutic development. This remains a major challenge
for biological foundation models, with many approaches failing to outperform empirical baselines.
"""
TITLE = "Predicting Transcriptional Responses to Diverse Perturbations with CellGemma"


class CitedDoi(unittest.TestCase):
    def test_own_title_accepted(self):
        self.assertTrue(title_on_first_page(TITLE, HEAD))

    def test_cited_title_rejected(self):
        cited = "Two cases of severe pulmonary toxicity from highly active mesothelin-directed CAR T cells"
        self.assertFalse(title_on_first_page(cited, HEAD))

    def test_unicode_hyphen(self):
        head = "Single-cell landscape of sex-specific drivers of Alzheimer's disease " + HEAD
        self.assertTrue(title_on_first_page("Single‐cell landscape of sex‐specific drivers of Alzheimer's disease", head))

    def test_byline(self):
        names = guess_authors_from_text(HEAD, TITLE)
        self.assertEqual(names[0], "Wang, Eric")
        self.assertEqual(names[-1], "Azizi, Shekoofeh")
        self.assertEqual(len(names), 5)


if __name__ == "__main__":
    unittest.main()
