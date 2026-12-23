"""Offline tests for the podcast delivery retries (Slack file upload, Spotify page load)."""
import unittest

from slack_sdk.errors import SlackApiError

from src import slack_post
from src.spotify_upload import _goto


class FakeClient:
    timeout = 30

    def __init__(self, errors):
        self.errors = list(errors)
        self.calls = 0
        self.seen_timeout = None

    def files_upload_v2(self, **kw):
        self.calls += 1
        self.seen_timeout = self.timeout
        if self.errors:
            raise self.errors.pop(0)


class FakePage:
    def __init__(self, errors):
        self.errors = list(errors)
        self.gotos = []

    def goto(self, url, **kw):
        self.gotos.append(kw)
        if self.errors:
            raise self.errors.pop(0)

    def wait_for_timeout(self, ms):
        pass


class TestSlackUpload(unittest.TestCase):
    def test_long_timeout_then_restored(self):
        c = FakeClient([])
        slack_post.upload_file(c, "C1", "x.mp3", "t")
        self.assertEqual(c.seen_timeout, slack_post.UPLOAD_TIMEOUT)
        self.assertEqual(c.timeout, 30)

    def test_retries_network_error(self):
        c = FakeClient([TimeoutError("The write operation timed out")])
        slack_post.upload_file(c, "C1", "x.mp3", "t", wait=0)
        self.assertEqual(c.calls, 2)

    def test_gives_up_after_attempts(self):
        c = FakeClient([TimeoutError("slow")] * 3)
        with self.assertRaises(TimeoutError):
            slack_post.upload_file(c, "C1", "x.mp3", "t", wait=0)
        self.assertEqual(c.calls, 3)
        self.assertEqual(c.timeout, 30)

    def test_api_error_not_retried(self):
        c = FakeClient([SlackApiError("missing_scope", {"ok": False})])
        with self.assertRaises(SlackApiError):
            slack_post.upload_file(c, "C1", "x.mp3", "t", wait=0)
        self.assertEqual(c.calls, 1)


class TestSpotifyGoto(unittest.TestCase):
    def test_does_not_wait_for_load_and_retries(self):
        page = FakePage([RuntimeError("Page.goto: Timeout 60000ms exceeded.")])
        _goto(page, "https://example.org")
        self.assertEqual(len(page.gotos), 2)
        self.assertEqual(page.gotos[0]["wait_until"], "domcontentloaded")

    def test_raises_when_all_attempts_fail(self):
        page = FakePage([RuntimeError("slow")] * 3)
        with self.assertRaises(RuntimeError):
            _goto(page, "https://example.org")


if __name__ == "__main__":
    unittest.main()
