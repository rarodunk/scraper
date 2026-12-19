"""RSS 2.0 / Atom parsing with the stdlib, plus the Hugging Face daily-papers API."""

from __future__ import annotations

import datetime as dt
import email.utils
import time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field

from .classify import classify
from .net import FetchError, article_text, clip, fetch_bytes, fetch_json, strip_html
from .sources import ARTICLE_THIN_CHARS, HF_DAILY_PAPERS_URL, HF_MAX_PAPERS, HF_SUMMARY_MAX_CHARS, FeedSource

ATOM = "{http://www.w3.org/2005/Atom}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"
DC = "{http://purl.org/dc/elements/1.1/}"


@dataclass
class FeedItem:
    source_id: str
    source_name: str
    group: str
    title: str
    url: str
    published: str  # ISO-8601 UTC
    author: str
    excerpt: str
    ai_buckets: list[str] = field(default_factory=list)
    excerpt_from: str = "feed"  # "feed" or "article" (fetched from the post page; see sources.article_chars)

    def to_dict(self) -> dict:
        return asdict(self)


def parse_date(raw: str | None) -> dt.datetime | None:
    """RSS uses RFC 822 ("Sat, 19 Dec 2026 10:41:04 -0500"); Atom uses ISO 8601.
    Returns an aware UTC datetime, or None if unparseable (such items are dropped:
    without a date we can't tell whether they're new)."""
    if not raw:
        return None
    raw = raw.strip()
    try:
        d = email.utils.parsedate_to_datetime(raw)
    except (TypeError, ValueError, IndexError):
        try:
            d = dt.datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def _text(el: ET.Element | None) -> str:
    return (el.text or "").strip() if el is not None else ""


def parse_feed(xml_bytes: bytes, src: FeedSource) -> list[FeedItem]:
    # Some servers emit whitespace/BOM before the XML declaration, which expat rejects.
    root = ET.fromstring(xml_bytes.lstrip(b"\xef\xbb\xbf \t\r\n"))
    items: list[FeedItem] = []

    if root.tag == f"{ATOM}feed":
        for e in root.findall(f"{ATOM}entry"):
            # Prefer rel=alternate link; Atom entries can carry several links.
            link = ""
            for ln in e.findall(f"{ATOM}link"):
                if ln.get("rel", "alternate") == "alternate":
                    link = ln.get("href", "")
                    break
            # `published` is when it first went out; `updated` moves on every edit
            # and would make old posts look new, so it is only a fallback.
            when = parse_date(_text(e.find(f"{ATOM}published")) or _text(e.find(f"{ATOM}updated")))
            body = _text(e.find(f"{ATOM}summary")) or _text(e.find(f"{ATOM}content"))
            author = _text(e.find(f"{ATOM}author/{ATOM}name"))
            items.append(_mk(src, _text(e.find(f"{ATOM}title")), link, when, author, body))
    else:
        channel = root.find("channel")
        for e in (channel if channel is not None else root).findall("item"):
            when = parse_date(_text(e.find("pubDate")) or _text(e.find(f"{DC}date")))
            # Substack puts the subtitle in <description> and the full post in
            # <content:encoded>; join them so the excerpt starts with the dek.
            desc = _text(e.find("description"))
            full = _text(e.find(f"{CONTENT}encoded"))
            body = desc + ("\n" + full if full and full != desc else "")
            author = _text(e.find(f"{DC}creator")) or _text(e.find("author"))
            items.append(_mk(src, _text(e.find("title")), _text(e.find("link")), when, author, body))

    return [i for i in items if i is not None]


def _mk(src: FeedSource, title: str, link: str, when: dt.datetime | None, author: str, body: str):
    if when is None or not link:
        return None
    title = strip_html(title)
    excerpt = clip(strip_html(body), src.max_chars)
    return FeedItem(
        source_id=src.id,
        source_name=src.name,
        group=src.group,
        title=title,
        url=link.strip(),
        published=when.isoformat(timespec="seconds"),
        author=author or src.name,
        excerpt=excerpt,
        ai_buckets=classify(title, link, excerpt),
    )


def _fill_from_article(item: FeedItem, max_chars: int) -> None:
    """Replace a thin feed excerpt with the post's own prose. A failed or empty
    fetch leaves the feed excerpt in place: one bad page never fails the source."""
    try:
        body = article_text(fetch_bytes(item.url, timeout=20.0, retries=1).decode("utf-8", "replace"), max_chars)
    except (FetchError, ValueError):
        return
    if len(body) > len(item.excerpt):
        item.excerpt = body
        item.excerpt_from = "article"
        item.ai_buckets = classify(item.title, item.url, body)


def collect_feed(src: FeedSource, since: dt.datetime) -> list[FeedItem]:
    """Items published after `since`, newest first, capped at src.max_items.
    For thin feeds (src.article_chars > 0) the kept items get their post body."""
    try:
        items = parse_feed(fetch_bytes(src.url), src)
    except ET.ParseError:
        # Seen on DeepMind: an occasional non-XML response that is fine on refetch.
        time.sleep(2)
        items = parse_feed(fetch_bytes(src.url), src)
    fresh = [i for i in items if dt.datetime.fromisoformat(i.published) > since]
    fresh.sort(key=lambda i: i.published, reverse=True)
    # Some publishers (SF Standard) re-post the same story under a new URL; keep the newest.
    seen: set[str] = set()
    unique = []
    for i in fresh:
        key = i.title.casefold().strip()
        if key not in seen:
            seen.add(key)
            unique.append(i)
    kept = unique[: src.max_items]
    thin = [i for i in kept if src.article_chars and len(i.excerpt) < ARTICLE_THIN_CHARS]
    if thin:
        with ThreadPoolExecutor(max_workers=4) as ex:
            list(ex.map(lambda i: _fill_from_article(i, src.article_chars), thin))
    return kept


def collect_hf_papers() -> list[dict]:
    """Today's Hugging Face daily papers, ranked by community upvotes.

    The endpoint returns the latest daily list (~50 papers) unsorted; upvotes
    are the only engagement signal it exposes, so that is the ranking.
    """
    raw = fetch_json(HF_DAILY_PAPERS_URL)
    papers = []
    for row in raw:  # type: ignore[union-attr]
        p = row.get("paper", {})
        pid = p.get("id")
        if not pid:
            continue
        papers.append(
            {
                "id": pid,
                "title": strip_html(row.get("title") or p.get("title") or ""),
                "url": f"https://huggingface.co/papers/{pid}",
                "upvotes": int(p.get("upvotes") or 0),
                "github_stars": p.get("githubStars"),
                "organization": (row.get("organization") or {}).get("fullname")
                or (p.get("organization") or {}).get("fullname"),
                "daily_date": (p.get("submittedOnDailyAt") or "")[:10],
                "summary": clip(strip_html(p.get("summary") or row.get("summary") or ""), HF_SUMMARY_MAX_CHARS),
            }
        )
    papers.sort(key=lambda x: x["upvotes"], reverse=True)
    return papers[:HF_MAX_PAPERS]
