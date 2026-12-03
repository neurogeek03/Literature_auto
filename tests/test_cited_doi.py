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


from unittest import mock

from src import metadata as M

OWN = M.PaperMeta(title=TITLE, authors=["Wang, Eric"], year="2026", doi="10.1/own")
OTHER = M.PaperMeta(title="Gaussian error linear units for neural network activation", authors=["Hendrycks, Dan"], year="2016")
NO_NET = {"resolve_by_title": mock.Mock(return_value=None), "find_elsevier_doi": mock.Mock(return_value="")}


def _patch(**kw):
    return mock.patch.multiple(M, **{**NO_NET, **kw})


class OtherRoutes(unittest.TestCase):
    def test_detected_arxiv_of_other_paper_is_dropped(self):
        with _patch(fetch_arxiv=mock.Mock(return_value=OTHER), _resolve_by_doi=mock.Mock(return_value=OWN)):
            m = M.get_metadata(pdf_text=HEAD, doi_text=HEAD + " arXiv:1606.08415 doi: 10.1/own")
        self.assertEqual(m.title, TITLE)

    def test_explicit_arxiv_is_trusted(self):
        with _patch(fetch_arxiv=mock.Mock(return_value=OTHER)):
            m = M.get_metadata(pdf_text=HEAD, arxiv_id="1606.08415")
        self.assertEqual(m.title, OTHER.title)

    def test_embedded_doi_of_other_paper_is_ignored(self):
        with _patch(_resolve_by_doi=mock.Mock(return_value=OTHER)):
            m = M.get_metadata(pdf_text=HEAD, embedded_doi="10.1/other")
        self.assertEqual(m.title, TITLE)
        self.assertEqual(m.citekey, "Wang_2026")

    def test_preprint_banner_keeps_doi_but_not_wrong_record(self):
        banner = "bioRxiv preprint doi: https://doi.org/10.64898/2026.06.16.732716; this version posted\n"
        with _patch(_resolve_by_doi=mock.Mock(return_value=OTHER)):
            m = M.get_metadata(pdf_text=banner + HEAD)
        self.assertEqual(m.doi, "10.64898/2026.06.16.732716")
        self.assertEqual(m.venue, "bioRxiv")
        self.assertNotEqual(m.title, OTHER.title)


if __name__ == "__main__":
    unittest.main()
