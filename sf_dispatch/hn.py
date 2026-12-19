"""Hacker News collection via the Algolia API.

Two products:
  1. "The day's front page": top HN_TOP_N stories by points among those
     created in the trailing 24h. The live front page isn't reproducible after
     the fact; points-in-window is, so the AI-share metric is comparable
     day to day.
  2. Comment samples for the biggest AI threads, which is where the actual
     vibe lives. HN's own comment ranking isn't exposed by any API, so top-level
     comments are ranked by how much discussion they spawned (descendant count).
     That favours the comments the room argued about, which is what we want.
"""

from __future__ import annotations

import datetime as dt
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .classify import classify, domain
from .net import clip, fetch_json, strip_html
from .sources import (
    HN_COMMENT_MAX_CHARS,
    HN_COMMENTS_PER_THREAD,
    HN_ITEM_URL,
    HN_MIN_POINTS,
    HN_SEARCH_URL,
    HN_THREADS_WITH_COMMENTS,
    HN_TOP_N,
    HN_STORY_TEXT_MAX_CHARS,
)

HN_ITEM_PAGE = "https://news.ycombinator.com/item?id={id}"


def fetch_window_stories(since: dt.datetime) -> list[dict]:
    """All stories created after `since` with > HN_MIN_POINTS, sorted by points desc."""
    params = {
        "tags": "story",
        "numericFilters": f"created_at_i>{int(since.timestamp())},points>{HN_MIN_POINTS}",
        "hitsPerPage": "1000",
    }
    res = fetch_json(f"{HN_SEARCH_URL}?{urllib.parse.urlencode(params)}")
    stories = []
    for h in res.get("hits", []):  # type: ignore[union-attr]
        sid = int(h["objectID"])
        url = h.get("url") or HN_ITEM_PAGE.format(id=sid)  # Ask/Show HN text posts have no url
        title = h.get("title") or ""
        stories.append(
            {
                "id": sid,
                "title": title,
                "url": url,
                "hn_url": HN_ITEM_PAGE.format(id=sid),
                "domain": domain(h.get("url")) or "news.ycombinator.com",
                "points": int(h.get("points") or 0),
                "num_comments": int(h.get("num_comments") or 0),
                "author": h.get("author") or "",
                "created_at": h.get("created_at"),
                "ai_buckets": classify(title, h.get("url")),
                # Self-post body (Show/Ask HN). Kept so the brief can show the author's own
                # technical description and finalize can check figures against it.
                "text": clip(strip_html(h.get("story_text")), HN_STORY_TEXT_MAX_CHARS) if h.get("story_text") else "",
            }
        )
    stories.sort(key=lambda s: (s["points"], s["num_comments"]), reverse=True)
    for rank, s in enumerate(stories, start=1):
        s["rank"] = rank
    return stories


def _count_descendants(node: dict) -> int:
    return sum(1 + _count_descendants(c) for c in node.get("children") or [])


def fetch_thread_comments(story_id: int) -> list[dict]:
    """Top-level comments of one story, ranked by replies spawned."""
    tree = fetch_json(HN_ITEM_URL.format(id=story_id))
    comments = []
    for c in tree.get("children") or []:  # type: ignore[union-attr]
        text = strip_html(c.get("text"))
        # Deleted comments have no author; flagged/dead ones keep a placeholder body.
        if not text or c.get("author") is None or text in ("[flagged]", "[dead]", "[deleted]"):
            continue
        comments.append(
            {
                "id": int(c["id"]),
                "story_id": story_id,
                "author": c.get("author"),
                "replies": _count_descendants(c),
                "text": clip(text, HN_COMMENT_MAX_CHARS),
                "url": HN_ITEM_PAGE.format(id=c["id"]),
            }
        )
    comments.sort(key=lambda c: c["replies"], reverse=True)
    return comments[:HN_COMMENTS_PER_THREAD]


def compute_hn_metrics(stories: list[dict]) -> dict:
    """AI share of the day's top-N by count, points, and comments.

    Points share is the headline number: it weights by how much attention a
    story got, so one 1,500-point model launch counts for more than three
    40-point blog posts.
    """
    top = stories[:HN_TOP_N]
    ai = [s for s in top if s["ai_buckets"]]
    tot_pts = sum(s["points"] for s in top) or 1
    tot_cmt = sum(s["num_comments"] for s in top) or 1
    biggest_ai = ai[0] if ai else None
    return {
        "top_n": len(top),
        "ai_count": len(ai),
        "ai_share_count": round(len(ai) / len(top), 3) if top else 0.0,
        "ai_share_points": round(sum(s["points"] for s in ai) / tot_pts, 3),
        "ai_share_comments": round(sum(s["num_comments"] for s in ai) / tot_cmt, 3),
        "bucket_counts": {
            b: sum(1 for s in top if b in s["ai_buckets"]) for b in ("ai", "compute", "autonomy")
        },
        "top_points_total": sum(s["points"] for s in top),
        "biggest_ai_story": (
            {k: biggest_ai[k] for k in ("id", "title", "points", "num_comments", "hn_url")} if biggest_ai else None
        ),
        "stories_in_window": len(stories),
    }


def collect_hn(now: dt.datetime) -> dict:
    since = now - dt.timedelta(hours=24)
    stories = fetch_window_stories(since)
    metrics = compute_hn_metrics(stories)

    # Comment-sample the biggest AI stories anywhere in the window (not only top
    # 30), so a late-breaking launch still gets its thread read.
    ai_stories = [s for s in stories if s["ai_buckets"]][:HN_THREADS_WITH_COMMENTS]
    threads, errors = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {s["id"]: pool.submit(fetch_thread_comments, s["id"]) for s in ai_stories}
        for s in ai_stories:
            try:
                threads.append({"story_id": s["id"], "comments": futures[s["id"]].result()})
            except Exception as e:  # one bad thread shouldn't kill the run
                errors.append(f"comments for {s['id']}: {e}")

    return {
        "window_since": since.isoformat(timespec="seconds"),
        "stories": stories,
        "threads": threads,
        "metrics": metrics,
        "errors": errors,
    }
