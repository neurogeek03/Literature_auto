"""Slack Socket Mode listener. Watches the private channel for dropped PDFs
(or DOI/URL messages) and runs the pipeline. The event-handling logic is shared
with catchup.py so papers dropped while the Mac was off get identical treatment.

Run:  uv run python -m src.slack_listener
"""
from __future__ import annotations

import json
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import requests

from . import drive, metadata, podcast, slack_post
from .config import CONFIG, resolve_path
from .process_paper import process_pdf
from .process_poster import process_image

MARKER = "white_check_mark"  # reaction added to a processed message (UX + dedup)

_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".gif", ".webp", ".bmp", ".tiff"}


def _is_image_file(f: dict) -> bool:
    if (f.get("mimetype") or "").startswith("image/"):
        return True
    return Path(f.get("name", "")).suffix.lower() in _IMAGE_EXTS


# ----- state (last-processed timestamp) -----

def _state_path() -> Path:
    return resolve_path(CONFIG["paths"]["state_file"])


def load_state() -> dict:
    p = _state_path()
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"last_ts": "0"}


def save_last_ts(ts: str) -> None:
    state = load_state()
    if float(ts) > float(state.get("last_ts", "0")):
        state["last_ts"] = ts
        _state_path().write_text(json.dumps(state), encoding="utf-8")


# ----- helpers -----

def _work_dir() -> Path:
    d = resolve_path(CONFIG["paths"]["work_dir"])
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bot_token() -> str:
    return os.environ["SLACK_BOT_TOKEN"]


def safe_filename(name: str) -> str:
    """Drop characters Windows (or any OS) won't allow in a filename."""
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .") or "file"


def download_slack_file(file_obj: dict) -> Path:
    url = file_obj.get("url_private_download") or file_obj["url_private"]
    dest = _work_dir() / safe_filename(file_obj.get("id", "file") + "_" + file_obj.get("name", "paper.pdf"))
    r = requests.get(url, headers={"Authorization": f"Bearer {_bot_token()}"}, timeout=60)
    r.raise_for_status()
    dest.write_bytes(r.content)
    return dest


_UA = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


def download_url(url: str) -> Path:
    dest = _work_dir() / "url_download.pdf"
    r = requests.get(url, headers=_UA, timeout=60)
    r.raise_for_status()
    if not r.content[:5] == b"%PDF-":
        raise ValueError("that link did not return a PDF (likely a paywall page)")
    dest.write_bytes(r.content)
    return dest


def resolve_pdf_from_doi(doi: str) -> str:
    """Best open-access PDF url for a DOI, or '' if paywalled."""
    oa = metadata.fetch_openalex(doi)
    if oa and oa.oa_pdf_url:
        return oa.oa_pdf_url
    return metadata.fetch_unpaywall_pdf(doi)


def _react(client, channel: str, ts: str) -> None:
    try:
        client.reactions_add(channel=channel, timestamp=ts, name=MARKER)
    except Exception:
        pass


def _structured_filename(result) -> str:
    """<Author>_<Year>_<Keyword1>_<Keyword2>.pdf from metadata + node topics
    (both already resolved by the time staging runs, after process_pdf())."""
    import re

    parts = [result.meta.citekey] + list(result.topics[:2])
    name = re.sub(r"[^A-Za-z0-9_-]+", "_", "_".join(parts)).strip("_")
    return f"{name}.pdf"


def _stage_notebooklm(pdf_path: Path, result) -> str | None:
    if not (CONFIG.get("drive") or {}).get("enabled"):
        return None
    try:
        drive.stage_pdf(pdf_path, filename=_structured_filename(result))
        return slack_post.NOTEBOOKLM_URL
    except Exception:
        logging.exception("NotebookLM Drive staging failed for %s", pdf_path)
        return "STAGING_FAILED"


# ----- the shared handler -----

def handle_event(client, event: dict) -> None:
    """Process one channel message event. Safe to call from listener or catchup."""
    channel = event.get("channel")
    if channel != CONFIG["slack"].get("channel_id"):
        return
    if event.get("bot_id") or event.get("subtype") in {
        "message_changed", "message_deleted", "channel_join", "bot_message",
    }:
        return

    ts = event.get("ts", "0")
    files = event.get("files") or []
    text = event.get("text") or ""

    # A reply inside a paper's thread: "podcast [options/focus]".
    thread_ts = event.get("thread_ts")
    is_reply = bool(thread_ts) and thread_ts != ts
    if is_reply and podcast.parse_command(text) is not None:
        _handle_podcast(client, channel, thread_ts, ts, text)
        return

    pdfs = [f for f in files if (f.get("filetype") == "pdf" or f.get("name", "").lower().endswith(".pdf"))]
    images = [f for f in files if _is_image_file(f)]

    if not pdfs and not images and not text.strip():
        save_last_ts(ts)  # empty/system message: nothing to do, safe to skip past.
        return

    try:
        if pdfs:
            for f in pdfs:
                pdf = download_slack_file(f)
                _run_and_reply(client, channel, ts, pdf, prompt_text=text)
        elif images:
            for f in images:
                img = download_slack_file(f)
                _run_and_reply_poster(client, channel, ts, img, prompt_text=text)
        else:
            urls = re.findall(r"https?://[^\s|>]+", text)
            if len(urls) > 1:  # several links in one message: one paper each
                for u in dict.fromkeys(urls):
                    _handle_text(client, channel, ts, u)
            else:
                _handle_text(client, channel, ts, text)
    except Exception as e:
        # Fail safe: leave the timestamp and the reaction untouched so catchup
        # re-attempts this message. Advancing state on failure silently drops work.
        # This is a last-resort net for failures process_pdf() can't return as a
        # Result (e.g. download_slack_file() failing before it's even called) —
        # still tell the user rather than failing silently, even though we'll retry.
        logging.exception("Failed to process message ts=%s; leaving it for catchup to retry.", ts)
        try:
            slack_post.send(
                client, channel,
                f"Something went wrong processing this (`{type(e).__name__}: {e}`) "
                "— I'll keep retrying automatically.",
                thread_ts=ts,
            )
        except Exception:
            pass  # Slack itself may be unreachable; nothing more we can do here.
        return

    # Only mark done (reaction + state) once we've genuinely handled it — including
    # the branches that reply asking for the PDF, which count as a response.
    _react(client, channel, ts)
    if not is_reply:
        save_last_ts(ts)  # thread replies must not move the catch-up cursor


def _notes_from_thread(client, channel: str, thread_ts: str) -> list[Path]:
    """Paper notes linked from the bot's result cards in this thread, in order."""
    from urllib.parse import unquote

    notes: list[Path] = []
    msgs = client.conversations_replies(channel=channel, ts=thread_ts).get("messages", [])
    for m in msgs:
        hit = re.search(r"obsidian://open\?path=([^|>\s]+)", m.get("text") or "")
        if m.get("bot_id") and hit:
            p = Path(unquote(hit.group(1)))
            if p.exists() and p not in notes:
                notes.append(p)
    return notes


def _pick_note(notes: list[Path], text: str) -> tuple[Path | None, str]:
    """Choose one paper from the word after 'podcast': a card number ('2', '#2')
    or an author/citekey ('Gordon', 'Gordon_2021'). Returns (note, text without
    that word). One paper in the thread: it's the pick."""
    m = re.match(r"\s*podcast\b[\s:,-]*(\S*)(.*)", text, re.IGNORECASE | re.DOTALL)
    word, rest = (m.group(1), m.group(2)) if m else ("", "")
    num = re.fullmatch(r"#?(\d+)", word)
    if num and not re.match(r"\s*(min|mins|minutes)\b", rest, re.IGNORECASE):
        i = int(num.group(1))
        if 1 <= i <= len(notes):
            return notes[i - 1], "podcast" + rest
    w = word.lower().strip(",.@")
    for n in notes:
        key = n.stem.lstrip("@").lower()
        if w and (w == key or w == key.split("_")[0]):
            return n, "podcast" + rest
    return (notes[0] if len(notes) == 1 else None), text


def _handle_podcast(client, channel: str, thread_ts: str, ts: str, text: str) -> None:
    if not (CONFIG.get("podcast") or {}).get("enabled", True):
        slack_post.send(
            client, channel,
            "Podcasts are turned off. Set `podcast: enabled: true` in config.yaml (or re-run setup).",
            thread_ts=thread_ts,
        )
        return
    try:
        notes = _notes_from_thread(client, channel, thread_ts)
    except Exception as e:
        slack_post.send(client, channel, f"Couldn't read this thread (`{e}`).", thread_ts=thread_ts)
        return
    if not notes:
        slack_post.send(
            client, channel,
            "I can't find a paper note in this thread. Reply `podcast` under one of my paper cards.",
            thread_ts=thread_ts,
        )
        return
    note, text = _pick_note(notes, text)
    if not note:
        listing = "\n".join(f"{i}. `{n.stem}`" for i, n in enumerate(notes, 1))
        slack_post.send(
            client, channel,
            f"This thread has {len(notes)} papers. Which one? Reply e.g. `podcast 2 ...` "
            f"or `podcast {notes[1].stem.lstrip('@').split('_')[0]} ...`:\n{listing}",
            thread_ts=thread_ts,
        )
        return
    opts = podcast.parse_command(text)

    try:
        client.reactions_add(channel=channel, timestamp=ts, name="hourglass_flowing_sand")
    except Exception:
        pass
    focus = f" Focus: _{opts['focus']}_." if opts["focus"] else ""
    slack_post.send(
        client, channel,
        f"Making a {opts['minutes']}-minute {opts['format'].replace('_', ' ')} podcast.{focus} "
        "This takes a while; I'll post it here.",
        thread_ts=thread_ts,
    )
    # Separate process: a listener restart (watchdog) must not kill a long job.
    if os.name == "nt":
        detach = {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        detach = {"start_new_session": True}
    with open(resolve_path(".cache/podcast.log"), "a", encoding="utf-8") as log:
        subprocess.Popen(
            [sys.executable, "-m", "src.podcast", str(note),
             "--minutes", str(opts["minutes"]), "--format", opts["format"], "--focus", opts["focus"],
             "--channel", channel, "--thread", thread_ts, "--reply-ts", ts],
            cwd=CONFIG["_root"], stdout=log, stderr=log, **detach,
        )


def _run_and_reply(
    client, channel: str, ts: str, pdf: Path,
    doi: str = "", prompt_text: str = "", arxiv_id: str = "",
) -> None:
    result = process_pdf(pdf, doi=doi, prompt_text=prompt_text, arxiv_id=arxiv_id)
    nb = _stage_notebooklm(pdf, result) if result.status == "ok" else None
    slack_post.post_result(client, channel, result, thread_ts=ts, notebooklm_link=nb)


def _run_and_reply_poster(client, channel: str, ts: str, image: Path, prompt_text: str = "") -> None:
    result = process_image(image, prompt_text=prompt_text)
    slack_post.post_poster_result(client, channel, result, thread_ts=ts)


def _handle_text(client, channel: str, ts: str, text: str) -> None:
    url = _first_url(text)

    # 0. arXiv link -> resolve authoritatively via the arXiv API. arXiv preprints
    #    carry no DOI of their own, so the generic landing-page/DOI path would
    #    scrape a cited reference's DOI. Grab the id, download the arXiv PDF, and
    #    hand the id to process_pdf so metadata comes from the arXiv record.
    # Match only against the message text (which includes any URL) — never treat
    # an arbitrary shared link as a filename hint, which would allow bare-number
    # false positives.
    arxiv_id = metadata.find_arxiv_id(text)
    if arxiv_id:
        try:
            pdf = download_url(f"https://arxiv.org/pdf/{arxiv_id}")
            _run_and_reply(client, channel, ts, pdf, arxiv_id=arxiv_id, prompt_text=text)
        except Exception as e:
            slack_post.send(
                client, channel,
                f"Couldn't download the arXiv PDF for `{arxiv_id}` (`{e}`) — "
                "drop the file directly instead.",
                thread_ts=ts,
            )
        return

    # 1. Direct PDF link -> download it (DOI is extracted from the file).
    if url and url.lower().endswith(".pdf"):
        try:
            _run_and_reply(client, channel, ts, download_url(url), prompt_text=text)
        except Exception as e:
            slack_post.send(
                client, channel,
                f"Couldn't download that PDF (`{e}`) — drop the file directly instead.",
                thread_ts=ts,
            )
        return

    # 2. Publisher article page (Nature, Cell, etc.) -> read its DOI + any
    #    citation_pdf_url from the page's meta tags, then resolve an OA PDF.
    doi = ""
    page_pdf = ""
    if url:
        doi, page_pdf = _resolve_landing_page(url)

    # 3. A bare DOI in the message text or embedded in the URL itself.
    doi = doi or metadata.find_doi(text) or metadata.find_doi(url)

    if not doi and not page_pdf:
        if url:
            # A link was shared but we couldn't extract a DOI or PDF from it —
            # typically a Cloudflare/anti-bot publisher page (e.g. OUP, Wiley).
            # Never silently drop it: tell the user so they can drop the PDF.
            slack_post.send(
                client, channel,
                "Couldn't read that page (the publisher blocked automated access "
                "and no DOI was in the link) — open it with your credentials and "
                "drop the PDF here.",
                thread_ts=ts,
            )
        return  # no URL at all: ordinary chatter, ignore quietly.

    # Try the publisher's own PDF link first, then an open-access copy (OpenAlex/
    # Unpaywall). A paywall page masquerading as a PDF fails the magic-byte check
    # in download_url and we move to the next candidate.
    candidates = [page_pdf, resolve_pdf_from_doi(doi) if doi else ""]
    for pdf_url in candidates:
        if not pdf_url:
            continue
        try:
            _run_and_reply(client, channel, ts, download_url(pdf_url), doi=doi, prompt_text=text)
            return
        except Exception:
            continue

    label = f"`{doi}`" if doi else "that paper"
    slack_post.send(
        client, channel,
        f"Couldn't reach the full text for {label} — grab it with your "
        "credentials and drop the PDF here.",
        thread_ts=ts,
    )


def _first_url(text: str) -> str:
    import re

    m = re.search(r"https?://[^\s|>]+", text)
    return m.group(0).rstrip(">|") if m else ""


def _resolve_landing_page(url: str) -> tuple[str, str]:
    """Fetch a publisher article page and pull (DOI, direct-PDF-url) from its
    citation_* meta tags. Returns ('', '') if the page isn't an article page.
    Nearly every publisher embeds <meta name="citation_doi"> and often
    <meta name="citation_pdf_url">."""
    import re

    try:
        r = requests.get(url, headers=_UA, timeout=30)
        r.raise_for_status()
        html = r.text
    except Exception:
        return "", ""

    def _meta(name: str) -> str:
        for pat in (
            rf'<meta[^>]+name=["\']{name}["\'][^>]+content=["\']([^"\']+)',
            rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']{name}["\']',
        ):
            m = re.search(pat, html, re.IGNORECASE)
            if m:
                return m.group(1).strip()
        return ""

    return _meta("citation_doi"), _meta("citation_pdf_url")


# ----- network readiness -----

def _wait_for_network(host: str = "slack.com", port: int = 443, timeout: int = 120) -> None:
    """Block until a full TLS handshake to host succeeds, retrying every 5 s.
    DNS-only checks pass too early on wake-from-sleep; the SSL handshake catches
    captive-portal interception and other half-up network states."""
    import ssl

    ctx = ssl.create_default_context()
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=5) as raw:
                with ctx.wrap_socket(raw, server_hostname=host):
                    return  # full TLS handshake succeeded
        except Exception:
            logging.warning("Network not ready (TLS), retrying in 5 s…")
            time.sleep(5)
    logging.error("Network did not become available after %d s — proceeding anyway.", timeout)


# ----- self-healing watchdog -----

_last_healthy = time.monotonic()


def _record_healthy() -> None:
    global _last_healthy
    _last_healthy = time.monotonic()


def _start_watchdog(handler, ping_interval: int = 60, max_gap: int = 300) -> None:
    """Two daemon threads that recycle a wedged process:
    • pinger  — every ping_interval s, checks whether the Socket Mode WebSocket is
      actually connected; updates _last_healthy only while it is.
    • watchdog — exits the process if the socket has been down for > max_gap s.
    launchd (KeepAlive=true) immediately restarts the process, which then runs
    _wait_for_network() and reconnects cleanly once the network is actually ready.

    Checking socket liveness (not client.auth_test(), which hits the Slack Web API
    over a *separate* HTTPS connection) is the whole point. After wake-from-sleep
    the Web API recovers while the WebSocket can stay stuck in a broken reconnect
    loop, silently receiving no events — auth_test() stayed green and masked that.
    """
    def _socket_alive() -> bool:
        try:
            return bool(handler.client.is_connected())
        except Exception:
            return False

    def _pinger():
        while True:
            time.sleep(ping_interval)
            if _socket_alive():
                _record_healthy()

    def _watchdog():
        time.sleep(max_gap)  # give the socket time to connect on first start
        while True:
            if time.monotonic() - _last_healthy > max_gap:
                logging.error(
                    "Socket Mode connection down for >%ds — exiting so launchd can restart cleanly.",
                    max_gap,
                )
                os._exit(1)  # sys.exit() from a daemon thread doesn't kill the process
            time.sleep(30)

    threading.Thread(target=_pinger, daemon=True, name="slack-pinger").start()
    threading.Thread(target=_watchdog, daemon=True, name="slack-watchdog").start()


# ----- entrypoint -----

def run() -> None:
    from slack_bolt import App
    from slack_bolt.adapter.socket_mode import SocketModeHandler

    from . import catchup

    _wait_for_network()
    _record_healthy()
    app = App(token=_bot_token())

    @app.event("message")
    def on_message(event, client):
        _record_healthy()
        threading.Thread(target=handle_event, args=(client, event), daemon=True).start()

    catchup.run_catchup(app.client)
    _record_healthy()

    def _hourly_catchup():
        # Replaces the separate timer service: one background process on every OS.
        while True:
            time.sleep(3600)
            try:
                catchup.run_catchup(app.client)
            except Exception:
                logging.exception("hourly catchup failed")

    threading.Thread(target=_hourly_catchup, daemon=True, name="catchup").start()
    handler = SocketModeHandler(app, os.environ["SLACK_APP_TOKEN"])
    _start_watchdog(handler)
    handler.start()


if __name__ == "__main__":
    run()
