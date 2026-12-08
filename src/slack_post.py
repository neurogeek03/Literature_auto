"""Build and send Slack replies — success cards AND error/prompt messages.
Single place every outcome surfaces, so nothing is a silent no-op."""
from __future__ import annotations

import logging
import time

from slack_sdk.errors import SlackApiError

from .process_paper import Result
from .process_poster import PosterProcResult


def _obsidian_uri(note_path: str) -> str:
    # Clickable open-in-Obsidian link (works on the Mac).
    from urllib.parse import quote

    return f"obsidian://open?path={quote(note_path)}"


def format_result(result: Result) -> str:
    if result.status != "ok":
        # Insufficient / error: the message is already human-facing.
        return result.message

    m = result.meta
    authors = "; ".join(m.authors[:4]) + (" et al." if len(m.authors) > 4 else "")
    lines = []
    if result.updated_from:
        # Preprint -> published: lead with what changed.
        lines.append(f":arrows_counterclockwise: {result.message}")
    lines += [
        f"*{m.title}*",
        f"_{authors}_  ·  {m.year}  ·  {m.venue}".strip(" ·"),
    ]
    if m.doi:
        lines.append(f"<https://doi.org/{m.doi}|doi.org/{m.doi}>")
    if result.topics:
        lines.append("Topics: " + ", ".join(f"`{t}`" for t in result.topics))
    if result.related:
        lines.append("Related: " + ", ".join(f"`@{r}`" for r in result.related))
    if result.code:
        lines.append("Code: " + " ".join(f"<{u}>" for u in result.code))
    if result.node_error:
        lines.append(f"_(node skipped: {result.node_error})_")
    lines.append(f"Note: <{_obsidian_uri(result.note_path)}|open in Obsidian>")
    return "\n".join(lines)


def format_poster_result(result: PosterProcResult) -> str:
    if result.status != "ok":
        return result.message

    label = "Poster" if result.source_type == "poster" else "Slide"
    authors = (
        "; ".join(result.authors[:4]) + (" et al." if len(result.authors) > 4 else "")
        if result.authors else "authors not identified"
    )
    lines = [
        f"*{result.title or '(untitled)'}*  _( {label} )_",
        f"_{authors}_" + (f"  ·  {result.venue}" if result.venue else ""),
    ]
    if result.topics:
        lines.append("Topics: " + ", ".join(f"`{t}`" for t in result.topics))
    if result.related:
        lines.append("Related: " + ", ".join(f"`@{r}`" for r in result.related))
    lines.append(f"Note: <{_obsidian_uri(result.note_path)}|open in Obsidian>")
    return "\n".join(lines)


def post_poster_result(
    client, channel: str, result: PosterProcResult, thread_ts: str | None = None
) -> None:
    send(client, channel, format_poster_result(result), thread_ts=thread_ts)


def send(client, channel: str, text: str, thread_ts: str | None = None) -> None:
    client.chat_postMessage(
        channel=channel, text=text, thread_ts=thread_ts, unfurl_links=False
    )


UPLOAD_TIMEOUT = 600  # seconds per request; WebClient's default 30 is too short for a podcast MP3


def upload_file(
    client, channel: str, path, title: str, thread_ts: str | None = None,
    attempts: int = 3, wait: float = 10,
) -> None:
    """Post a file. Needs the files:write bot scope. The client's timeout also
    bounds the file transfer itself, so raise it for the upload and retry on
    network errors."""
    old = getattr(client, "timeout", None)
    client.timeout = max(old or 0, UPLOAD_TIMEOUT)
    try:
        for i in range(attempts):
            try:
                client.files_upload_v2(channel=channel, file=str(path), title=title, thread_ts=thread_ts)
                return
            except SlackApiError:
                raise  # Slack answered and said no (scope, channel): retrying won't help
            except Exception as e:
                if i == attempts - 1:
                    raise
                logging.warning("Slack upload attempt %d failed (%s), retrying", i + 1, e)
                time.sleep(wait)
    finally:
        client.timeout = old


def post_result(
    client,
    channel: str,
    result: Result,
    thread_ts: str | None = None,
) -> None:
    send(client, channel, format_result(result), thread_ts=thread_ts)
