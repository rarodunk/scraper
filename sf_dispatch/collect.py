"""Step 1 of the daily run: collect everything, compute hard metrics, write a brief.

Usage:
    python3 -m sf_dispatch.collect --out out/ [--index out/index.json]

Writes:
    out/collected.json  full raw data (the audit trail; every link and quote in
                        the finished issue must trace back to this file)
    out/metrics.json    hard numbers + deltas vs prior issues + source health
    out/brief.md        compact reading packet for the synthesizer (~20-30k tokens), ordered
                        labs -> frontier -> river -> writers -> papers -> HN stories ->
                        HN post text -> HN comments

`--index` is the archive index from the live artifact. It supplies the previous
run time (so feeds are read from where the last issue stopped, with no gaps or
repeats) and the history used for day-over-day deltas. Without it, the run
behaves like a first issue: 26h feed window, no deltas.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import sys
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

from .feeds import collect_feed, collect_hf_papers
from .hn import collect_hn
from .sources import FEEDS, HN_TOP_N

PT = ZoneInfo("America/Los_Angeles")
DEFAULT_FEED_WINDOW_H = 26  # first run / stale index: a day plus slack for schedule jitter
MAX_FEED_WINDOW_H = 72  # after missed runs, don't dump a week of posts into one issue


def load_index(path: str | None) -> dict:
    if not path:
        return {"issues": []}
    p = pathlib.Path(path)
    if not p.exists() or not p.read_text().strip():
        return {"issues": []}
    return json.loads(p.read_text())


def feed_window_start(index: dict, now: dt.datetime) -> dt.datetime:
    """Read feeds from the previous run's collection time, clamped to [26h, 72h] ago
    at the long end. Using the last run (not a fixed 24h) means a late or early
    run neither drops nor double-counts posts."""
    floor = now - dt.timedelta(hours=MAX_FEED_WINDOW_H)
    issues = index.get("issues") or []
    if issues and issues[0].get("generated_at"):
        last = dt.datetime.fromisoformat(issues[0]["generated_at"])
        if last.tzinfo is None:
            last = last.replace(tzinfo=dt.timezone.utc)
        # Same-day rerun: re-read the same window the replaced issue used.
        if issues[0].get("date") == now.astimezone(PT).date().isoformat() and issues[0].get("feeds_since"):
            return dt.datetime.fromisoformat(issues[0]["feeds_since"])
        return max(last, floor)
    return now - dt.timedelta(hours=DEFAULT_FEED_WINDOW_H)


def history_deltas(index: dict, today: str, hn_metrics: dict) -> dict:
    """Day-over-day and trailing-7-issue comparisons of AI attention share."""
    prior = [i for i in index.get("issues") or [] if i.get("date", "") < today]
    out: dict = {"prior_issues": len(prior)}
    # A same-day rerun replaces today's row; surface it so the writer knows the
    # temperature it is revising (the 15-point rule applies to it too).
    same_day = next((i for i in index.get("issues") or [] if i.get("date") == today), None)
    if same_day:
        out["replacing_temperature"] = same_day.get("temperature")
    cur = hn_metrics["ai_share_points"]
    if prior:
        prev = prior[0]
        out["prev_date"] = prev["date"]
        out["prev_ai_share_points"] = prev.get("ai_share_points")
        out["prev_temperature"] = prev.get("temperature")
        # What the reader already saw, so the writer can avoid repeating it. Rows
        # written before schema 7 listed frontier titles instead of stories.
        out["prev_stories"] = [prev.get("headline", "")] + (prev.get("stories") or prev.get("frontier") or [])
        if prev.get("ai_share_points") is not None:
            out["ai_share_points_change_pp"] = round((cur - prev["ai_share_points"]) * 100, 1)
    last7 = [i["ai_share_points"] for i in prior[:7] if i.get("ai_share_points") is not None]
    if last7:
        avg = sum(last7) / len(last7)
        out["ai_share_points_7issue_avg"] = round(avg, 3)
        out["ai_share_points_vs_7issue_avg_pp"] = round((cur - avg) * 100, 1)
    return out


def run(out_dir: pathlib.Path, index_path: str | None, now: dt.datetime | None = None) -> dict:
    now = now or dt.datetime.now(dt.timezone.utc)
    today_pt = now.astimezone(PT).date().isoformat()
    index = load_index(index_path)
    feeds_since = feed_window_start(index, now)

    health: list[dict] = []
    feed_items: list[dict] = []

    # Network-bound: fan out. 6 workers keeps us well under the proxy's
    # connection limits while finishing in ~10-20s.
    with ThreadPoolExecutor(max_workers=6) as pool:
        hn_future = pool.submit(collect_hn, now)
        hf_future = pool.submit(collect_hf_papers)
        feed_futures = {src.id: (src, pool.submit(collect_feed, src, feeds_since)) for src in FEEDS}

        for sid, (src, fut) in feed_futures.items():
            try:
                items = fut.result()
                feed_items.extend(i.to_dict() for i in items)
                health.append({"source": src.name, "id": sid, "ok": True, "items": len(items)})
            except Exception as e:
                health.append({"source": src.name, "id": sid, "ok": False, "items": 0, "error": str(e)[:200]})

        try:
            hn = hn_future.result()
            health.append({"source": "Hacker News", "id": "hn", "ok": True, "items": len(hn["stories"])})
        except Exception as e:
            # HN supplies the attention metrics and the trend line; without it the run stops.
            print(f"FATAL: Hacker News collection failed: {e}", file=sys.stderr)
            raise
        try:
            papers = hf_future.result()
            health.append({"source": "Hugging Face papers", "id": "hf", "ok": True, "items": len(papers)})
        except Exception as e:
            papers = []
            health.append({"source": "Hugging Face papers", "id": "hf", "ok": False, "items": 0, "error": str(e)[:200]})

    metrics = {
        "date": today_pt,
        "generated_at": now.isoformat(timespec="seconds"),
        "hn_since": hn["window_since"],
        "feeds_since": feeds_since.isoformat(timespec="seconds"),
        "hn": hn["metrics"],
        "deltas": history_deltas(index, today_pt, hn["metrics"]),
        "feeds": {
            "items": len(feed_items),
            "ai_items": sum(1 for i in feed_items if i["ai_buckets"]),
            "writers_posts": sum(1 for i in feed_items if i["group"] == "writers"),
            "labs_posts": sum(1 for i in feed_items if i["group"] == "labs"),
        },
        "source_health": health,
        "hn_errors": hn["errors"],
    }
    collected = {
        "date": today_pt,
        "generated_at": metrics["generated_at"],
        "hn": hn,
        "feeds": feed_items,
        "papers": papers,
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "collected.json").write_text(json.dumps(collected, indent=1, ensure_ascii=False))
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=1, ensure_ascii=False))
    (out_dir / "brief.md").write_text(render_brief(collected, metrics))
    return metrics


# --------------------------------------------------------------------------- brief


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _pt_time(iso: str) -> str:
    return dt.datetime.fromisoformat(iso).astimezone(PT).strftime("%a %-I:%M%p PT")


def render_brief(c: dict, m: dict) -> str:
    hn = c["hn"]
    hm = m["hn"]
    d = m["deltas"]
    L: list[str] = []
    w = L.append

    w(f"# SF Dispatch collection brief: {c['date']}")
    w(f"Collected {_pt_time(m['generated_at'])}. HN window: last 24h. Feed window: since {_pt_time(m['feeds_since'])}.")
    w("")
    w("## Hard metrics (computed by code; quote these, don't recompute)")
    w(f"- AI-related stories in HN's top {hm['top_n']} by points: {hm['ai_count']} ({_pct(hm['ai_share_count'])})")
    w(f"- AI share of top-{hm['top_n']} points: {_pct(hm['ai_share_points'])}; of comments: {_pct(hm['ai_share_comments'])}")
    w(f"- Buckets in top {hm['top_n']}: {hm['bucket_counts']}")
    if "ai_share_points_change_pp" in d:
        w(f"- vs previous issue ({d['prev_date']}): {d['ai_share_points_change_pp']:+.1f}pp points share; previous temperature {d.get('prev_temperature')}")
    if "ai_share_points_7issue_avg" in d:
        w(f"- trailing 7-issue avg points share {_pct(d['ai_share_points_7issue_avg'])}; today {d['ai_share_points_vs_7issue_avg_pp']:+.1f}pp vs avg")
    if d.get("replacing_temperature") is not None:
        w(f"- This run replaces today's earlier issue (temperature {d['replacing_temperature']}).")
    if d.get("prev_stories"):
        w(f"- The previous issue ({d['prev_date']}) already covered: {'; '.join(x for x in d['prev_stories'] if x)}")
    if not d.get("prior_issues"):
        w("- No issues from earlier days yet, so there are no day-over-day deltas.")
    w(f"- Feed posts in window: {m['feeds']['items']} ({m['feeds'].get('labs_posts', 0)} from labs, "
      f"{m['feeds']['writers_posts']} from writers, {m['feeds']['ai_items']} AI-tagged)")
    w("")

    # Order = priority. Developments come from labs, the river, writers and papers;
    # HN stories are a discovery list; HN comments only feed consensus detection.
    def feed_group(g: str, label: str) -> None:
        items = [i for i in c["feeds"] if i["group"] == g]
        w(f"## {label}: {len(items)} items")
        for i in items:
            tag = f" [{','.join(i['ai_buckets'])}]" if i["ai_buckets"] else ""
            w(f"### {i['source_name']}: {i['title']}{tag}")
            # "post text" = fetched from the post page because the feed carried almost nothing.
            via = " | post text" if i.get("excerpt_from") == "article" else ""
            w(f"{_pt_time(i['published'])} | {i['author']} | {i['url']}{via}")
            if i["excerpt"]:
                w(i["excerpt"])
            w("")

    feed_group("labs", "Labs and chip makers (primary announcements; their customer stories are use-case leads)")
    feed_group("frontier", "Frontier research and engineering (how it works, what is newly possible)")
    feed_group("river", "The river (reported news: business results, deals, launches, deployments)")
    feed_group("writers", "Writers and analysts (AI frontier)")

    w(f"## Research: Hugging Face daily papers (top {len(c['papers'])} by upvotes; full abstracts up to 2,000 chars)")
    for p in c["papers"]:
        org = f", {p['organization']}" if p.get("organization") else ""
        w(f"- [{p['upvotes']} upvotes{org}] {p['title']}: {p['url']}")
        w(f"  {p['summary']}")
    w("")

    w(f"## HN: the day's top {HN_TOP_N} by points (a discovery list; AI tags from a keyword classifier)")
    w("Story urls point at the primary source and may back a development; HN discussion is not evidence.")
    w("| # | pts | cmts | AI | title | domain | id |")
    w("|---|---|---|---|---|---|---|")
    for s in hn["stories"][:HN_TOP_N]:
        tag = ",".join(s["ai_buckets"]) or "-"
        w(f"| {s['rank']} | {s['points']} | {s['num_comments']} | {tag} | {s['title'].replace('|', '/')} | {s['domain']} | {s['id']} |")
    w("")
    # Show/Ask HN bodies on AI stories: the builder's own account of how the thing works.
    posts = [s for s in hn["stories"] if s["ai_buckets"] and s.get("text") and s["points"] >= 20][:12]
    if posts:
        w("## HN: what the builders wrote (Show/Ask HN post text on AI stories; possible `in_use` demos)")
        for s in posts:
            w(f"### {s['title']}  ({s['points']} pts) id={s['id']} url={s['url']}")
            w(s["text"])
            w("")
    longtail = [s for s in hn["stories"][HN_TOP_N:] if s["ai_buckets"] and s["points"] >= 20]
    if longtail:
        w(f"## HN: other AI stories in the window (rank > {HN_TOP_N}, >= 20 pts)")
        for s in longtail[:40]:
            w(f"- [{s['points']} pts, {s['num_comments']} cmts] {s['title']} ({s['domain']}) url={s['url']} id={s['id']}")
        w("")

    w("## HN comment samples (for consensus detection only)")
    w("The most-replied top-level comments on the biggest AI threads. Use them only to test whether a")
    w("thread reached an overwhelming, reasoned consensus (see RUNBOOK); never as evidence for a development.")
    by_id = {s["id"]: s for s in hn["stories"]}
    for t in hn["threads"]:
        s = by_id[t["story_id"]]
        w(f"### {s['title']}  ({s['points']} pts, {s['num_comments']} cmts, {len(t['comments'])} sampled)")
        w(f"story_id={s['id']} url={s['url']} hn={s['hn_url']}")
        for cm in t["comments"]:
            w(f"- **c{cm['id']}** by {cm['author']} ({cm['replies']} replies): {cm['text']}")
        w("")


    quiet = [h["source"] for h in m["source_health"] if h["ok"] and h["items"] == 0]
    broken = [f"{h['source']} ({h.get('error', '')})" for h in m["source_health"] if not h["ok"]]
    w("## Source health")
    w(f"- Quiet (no new posts): {', '.join(quiet) or 'none'}")
    w(f"- Failed: {'; '.join(broken) or 'none'}")
    if m["hn_errors"]:
        w(f"- HN comment fetch errors: {m['hn_errors']}")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="out", help="output directory")
    ap.add_argument("--index", default=None, help="archive index.json from the live artifact")
    args = ap.parse_args(argv)
    m = run(pathlib.Path(args.out), args.index)
    ok = sum(1 for h in m["source_health"] if h["ok"])
    print(
        f"collected {m['date']}: HN top{m['hn']['top_n']} AI share {m['hn']['ai_share_points']:.0%} of points; "
        f"{m['feeds']['items']} feed posts; sources ok {ok}/{len(m['source_health'])}"
    )
    for h in m["source_health"]:
        if not h["ok"]:
            print(f"  source failed: {h['source']}: {h.get('error')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
