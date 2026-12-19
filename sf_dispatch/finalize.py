"""Step 3 of the daily run: validate the synthesizer's draft against the
collected data, enrich it, and build the files to publish.

Usage:
    python3 -m sf_dispatch.finalize --run out/

Reads  out/issue.draft.json, out/collected.json, out/metrics.json, out/index.json (optional)
Writes out/publish/index.json and out/publish/issues/<date>.json

The point of this step is auditability: the synthesizer writes prose, but
every factual handle in the issue is checked or overwritten from source data.
  - every link must be a URL that appears in collected.json
  - every quote must be a verbatim excerpt of the cited HN comment
  - story titles, points, comment counts, authors and permalinks are filled
    from collected.json, never taken from the draft
  - every stance label must refer to a comment that was actually in the brief
Any violation is a hard error (exit 1) with a list of what to fix.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys

import re

from .net import normalize_ws
from .sources import FEEDS, HF_DAILY_PAPERS_URL

STANCES = ("booster", "builder", "skeptic", "alarmed", "other")
# Why a company captures more than its share of the value AI creates.
MECHANISMS = ("scarce input", "toll road", "distribution", "operating leverage", "second-order demand", "regulatory moat")
TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")  # MU, BRK.B, 2330.TW
SCHEMA_VERSION = 2
INDEX_KEEP = 730  # two years of compact index rows (~250 bytes each)


class DraftError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def _lookups(collected: dict) -> tuple[dict, dict, dict, dict[str, dict]]:
    """Index the collected data. `meta` maps every citable URL to a title and
    source name taken from the data itself; it is both the allow-list for links
    and what the Sources section is built from."""
    stories = {s["id"]: s for s in collected["hn"]["stories"]}
    comments = {cm["id"]: cm for t in collected["hn"]["threads"] for cm in t["comments"]}
    feed_by_url = {i["url"]: i for i in collected["feeds"]}
    meta: dict[str, dict] = {}
    for s in stories.values():
        meta.setdefault(s["url"], {"title": s["title"], "source": s["domain"], "kind": "story"})
        meta[s["hn_url"]] = {"title": s["title"], "source": "Hacker News", "kind": "hn"}
    for cm in comments.values():
        story = stories.get(cm["story_id"], {})
        meta[cm["url"]] = {"title": f"{cm['author']} on “{story.get('title', '')}”", "source": "Hacker News comment", "kind": "comment"}
    for i in feed_by_url.values():
        meta[i["url"]] = {"title": i["title"], "source": i["source_name"], "kind": "feed"}
    for p in collected["papers"]:
        meta[p["url"]] = {"title": p["title"], "source": "Hugging Face papers", "kind": "paper"}
    return stories, comments, feed_by_url, meta


def _as_int(x) -> int | None:
    """Accept 50953687, "50953687" or "c50953687" (the brief prints ids with a c prefix)."""
    try:
        return int(str(x).lstrip("c"))
    except (TypeError, ValueError):
        return None


def _check_quote(q: dict, comments: dict, where: str, problems: list[str]) -> dict | None:
    cid = _as_int(q.get("comment_id"))
    cm = comments.get(cid) if cid is not None else None
    if cm is None:
        problems.append(f"{where}: comment_id {q.get('comment_id')!r} is not one of the sampled comments")
        return None
    text = (q.get("text") or "").strip()
    if len(text) < 12:
        problems.append(f"{where}: quote text too short")
        return None
    if len(text) > 320:
        problems.append(f"{where}: quote is {len(text)} chars; trim to <= 320")
    if normalize_ws(text) not in normalize_ws(cm["text"]):
        problems.append(f"{where}: quote is not a verbatim excerpt of c{cid}: {text[:80]!r}")
        return None
    out = {"comment_id": cid, "text": text, "author": cm["author"], "url": cm["url"], "replies": cm["replies"]}
    if "stance" in q:
        if q["stance"] not in STANCES:
            problems.append(f"{where}: stance {q['stance']!r} not in {STANCES}")
        out["stance"] = q["stance"]
    return out


def build_issue(draft: dict, collected: dict, metrics: dict) -> tuple[dict, list[str]]:
    """Return (issue, warnings). Raises DraftError listing every problem found."""
    problems: list[str] = []
    warnings: list[str] = []
    stories, comments, feed_by_url, meta = _lookups(collected)
    cited: list[str] = []  # every URL the issue links to, in order of first use -> Sources section

    def cite(u: str) -> int:
        if u not in cited:
            cited.append(u)
        return cited.index(u) + 1

    def need(key: str, typ: type):
        v = draft.get(key)
        if not isinstance(v, typ):
            problems.append(f"missing or wrong type: {key} (want {typ.__name__})")
            return typ()
        return v

    def check_url(u, where) -> bool:
        if u not in meta:
            problems.append(f"{where}: url not in collected data: {u!r}")
            return False
        return True

    if draft.get("date") != metrics["date"]:
        problems.append(f"date {draft.get('date')!r} != collection date {metrics['date']!r}")

    headline = need("headline", str).strip()
    if not 8 <= len(headline) <= 90:
        problems.append(f"headline must be 8-90 chars (is {len(headline)})")
    dek = need("dek", str).strip()
    if len(dek) > 240:
        problems.append(f"dek must be <= 240 chars (is {len(dek)})")
    temperature = draft.get("temperature")
    if not isinstance(temperature, int) or not 0 <= temperature <= 100:
        problems.append("temperature must be an int 0-100")
    mood = need("mood", str).strip()
    if not mood or len(mood.split()) > 5:
        problems.append("mood must be 1-5 words")
    rationale = need("temperature_rationale", str).strip()
    # The read: every paragraph carries the sources it rests on, rendered as numbered refs.
    the_read = []
    raw_read = need("the_read", list)
    if not 2 <= len(raw_read) <= 5:
        problems.append("the_read must be 2-5 paragraphs")
    for n, para in enumerate(raw_read):
        if not isinstance(para, dict) or not str(para.get("text") or "").strip():
            problems.append(f'the_read[{n}]: must be {{"text": ..., "sources": [urls]}}')
            continue
        srcs = para.get("sources") or []
        if not 1 <= len(srcs) <= 5:
            problems.append(f"the_read[{n}]: cite 1-5 sources (has {len(srcs)})")
        refs = [cite(u) for k, u in enumerate(srcs) if check_url(u, f"the_read[{n}].sources[{k}]")]
        the_read.append({"text": para["text"].strip(), "refs": sorted(set(refs))})

    # Threads: titles/points/links come from collected data, not the draft.
    threads = []
    for n, t in enumerate(need("threads", list)):
        sid = _as_int(t.get("hn_id"))
        s = stories.get(sid) if sid is not None else None
        if s is None:
            problems.append(f"threads[{n}]: hn_id {t.get('hn_id')!r} not in collected stories")
            continue
        quotes = [
            q2 for k, q in enumerate(t.get("quotes") or [])
            if (q2 := _check_quote(q, comments, f"threads[{n}].quotes[{k}]", problems))
        ]
        for q in quotes:
            if q and comments[q["comment_id"]]["story_id"] != sid:
                problems.append(f"threads[{n}]: quote c{q['comment_id']} belongs to a different story")
        cite(s["hn_url"])
        for q in quotes:
            cite(q["url"])
        threads.append({
            "hn_id": sid, "title": s["title"], "url": s["url"], "hn_url": s["hn_url"], "domain": s["domain"],
            "points": s["points"], "num_comments": s["num_comments"], "rank": s["rank"],
            "take": (t.get("take") or "").strip(), "quotes": quotes,
        })
        if not threads[-1]["take"]:
            problems.append(f"threads[{n}]: take is empty")
    if not 2 <= len(draft.get("threads") or []) <= 6:
        problems.append("threads must have 2-6 entries")

    def linked_list(key: str, fields: tuple[str, ...], lo: int, hi: int) -> list[dict]:
        rows = need(key, list)
        if not lo <= len(rows) <= hi:
            problems.append(f"{key} must have {lo}-{hi} entries (has {len(rows)})")
        out = []
        for n, r in enumerate(rows):
            for f in fields:
                if not str(r.get(f) or "").strip():
                    problems.append(f"{key}[{n}]: missing {f}")
            if check_url(r.get("url"), f"{key}[{n}]"):
                cite(r["url"])
            row = {f: str(r.get(f) or "").strip() for f in fields}
            row["url"] = r.get("url")
            fi = feed_by_url.get(r.get("url"))
            if fi:  # authoritative source name / publish time for feed items
                row["source"] = fi["source_name"]
                row["published"] = fi["published"]
            out.append(row)
        return out

    shipped = linked_list("shipped", ("what", "why"), 0, 8)
    essays = linked_list("essays", ("title", "gist"), 0, 8)
    research = linked_list("research", ("title", "gist"), 0, 4)
    city = linked_list("city", ("title", "gist"), 0, 4)

    # Who benefits disproportionately: the equity read-through. Each company needs a
    # mechanism (why it captures outsized value) and evidence from today's data.
    beneficiaries = []
    raw_ben = need("beneficiaries", list)
    if len(raw_ben) > 6:
        problems.append("beneficiaries must have <= 6 entries")
    for n, b in enumerate(raw_ben):
        for f in ("company", "mechanism", "why", "what_breaks_it"):
            if not str(b.get(f) or "").strip():
                problems.append(f"beneficiaries[{n}]: missing {f}")
        if b.get("mechanism") and b["mechanism"] not in MECHANISMS:
            problems.append(f"beneficiaries[{n}]: mechanism {b['mechanism']!r} not in {MECHANISMS}")
        ticker = b.get("ticker")
        if ticker is not None and not (isinstance(ticker, str) and TICKER.match(ticker)):
            problems.append(f"beneficiaries[{n}]: ticker must be an uppercase symbol or null for private companies")
        ev = b.get("evidence") or []
        if not 1 <= len(ev) <= 3:
            problems.append(f"beneficiaries[{n}]: give 1-3 evidence urls from today's data")
        refs = [cite(u) for k, u in enumerate(ev) if check_url(u, f"beneficiaries[{n}].evidence[{k}]")]
        beneficiaries.append({
            "company": str(b.get("company", "")).strip(), "ticker": ticker,
            "mechanism": b.get("mechanism"), "why": str(b.get("why", "")).strip(),
            "what_breaks_it": str(b.get("what_breaks_it", "")).strip(),
            "evidence": [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ev if u in meta],
            "refs": refs,
        })

    # The future, from here: a grounded scenario with its assumptions on the table.
    future = None
    fut = need("future", dict)
    if fut:
        vision = fut.get("vision") or []
        assumptions = fut.get("assumptions") or []
        signals = fut.get("signals") or []
        if not str(fut.get("horizon") or "").strip() or len(str(fut.get("horizon"))) > 40:
            problems.append("future.horizon: 1-40 chars, e.g. 'Late 2028'")
        if not 2 <= len(vision) <= 3 or not all(isinstance(v, str) and v.strip() for v in vision):
            problems.append("future.vision must be 2-3 paragraphs")
        if not 3 <= len(assumptions) <= 5 or not all(isinstance(a, str) and a.strip() for a in assumptions):
            problems.append("future.assumptions must be 3-5 strings")
        if not 2 <= len(signals) <= 5:
            problems.append("future.signals must have 2-5 entries")
        sig_out = []
        for k, sg in enumerate(signals):
            if not str(sg.get("signal") or "").strip():
                problems.append(f"future.signals[{k}]: missing signal")
            if check_url(sg.get("url"), f"future.signals[{k}]"):
                sig_out.append({"signal": sg["signal"].strip(), "url": sg["url"], "ref": cite(sg["url"])})
        if not str(fut.get("would_break_it") or "").strip():
            problems.append("future.would_break_it is required")
        future = {
            "horizon": str(fut.get("horizon", "")).strip(), "vision": [v.strip() for v in vision if isinstance(v, str)],
            "assumptions": [a.strip() for a in assumptions if isinstance(a, str)], "signals": sig_out,
            "would_break_it": str(fut.get("would_break_it", "")).strip(),
        }

    # Legacy (schema 1) field; still validated if a draft includes it.
    book = []
    for n, b in enumerate(draft.get("for_the_book") or []):
        if not str(b.get("theme") or "").strip() or not str(b.get("note") or "").strip():
            problems.append(f"for_the_book[{n}]: needs theme and note")
        tickers = b.get("tickers") or []
        if not isinstance(tickers, list) or not all(isinstance(x, str) and x.isupper() and len(x) <= 6 for x in tickers):
            problems.append(f"for_the_book[{n}]: tickers must be a list of uppercase symbols")
        row = {"theme": str(b.get("theme", "")).strip(), "note": str(b.get("note", "")).strip(), "tickers": tickers}
        if b.get("url"):  # optional, but if given it must trace to collected data
            check_url(b["url"], f"for_the_book[{n}]")
            row["url"] = b["url"]
        book.append(row)
    if len(book) > 4:
        problems.append("for_the_book must have <= 4 entries")

    qotd = _check_quote(draft.get("quote_of_the_day") or {}, comments, "quote_of_the_day", problems)
    if qotd:
        cite(qotd["url"])

    # Stances: one label per sampled comment -> the booster/skeptic split.
    raw_stances = need("stances", dict)
    stances: dict[str, str] = {}
    for k, v in raw_stances.items():
        cid = _as_int(k)
        if cid not in comments:
            problems.append(f"stances: {k!r} is not a sampled comment id")
        elif v not in STANCES:
            problems.append(f"stances[{k}]: {v!r} not in {STANCES}")
        else:
            stances[str(cid)] = v
    coverage = len(stances) / len(comments) if comments else 1.0
    if coverage < 0.8:
        problems.append(f"stances cover {coverage:.0%} of {len(comments)} sampled comments; label at least 80%")
    labelled = len(stances) or 1
    stance_shares = {s: round(sum(1 for v in stances.values() if v == s) / labelled, 3) for s in STANCES}

    if problems:
        raise DraftError(problems)

    if not essays and metrics["feeds"]["writers_posts"]:
        warnings.append("no essays featured although writers posted")
    if not beneficiaries:
        warnings.append("no beneficiaries named")

    # Sources: everything cited (numbered, titles from data) + everything read this morning.
    feed_urls = {f.id: f.url for f in FEEDS}
    feed_urls.update({"hn": "https://news.ycombinator.com/", "hf": HF_DAILY_PAPERS_URL.replace("/api/", "/")})
    sources = {
        "cited": [{"n": i, "url": u, **meta[u]} for i, u in enumerate(cited, start=1)],
        "consulted": [{**h, "url": feed_urls.get(h["id"], "")} for h in metrics["source_health"]],
    }

    issue = {
        "schema": SCHEMA_VERSION,
        "date": metrics["date"],
        "generated_at": metrics["generated_at"],
        "headline": headline,
        "dek": dek,
        "temperature": temperature,
        "mood": mood,
        "temperature_rationale": rationale,
        "the_read": the_read,
        "threads": threads,
        "shipped": shipped,
        "essays": essays,
        "research": research,
        "city": city,
        "future": future,
        "beneficiaries": beneficiaries,
        "for_the_book": book,
        "sources": sources,
        "quote_of_the_day": qotd,
        "stances": stances,
        "stance_shares": stance_shares,
        "stance_sample": len(stances),
        "metrics": metrics,
        # Top 30 kept so the page can show the whole "front page" with AI rows marked.
        "hn_top": [
            {k: s[k] for k in ("id", "rank", "title", "url", "hn_url", "domain", "points", "num_comments", "ai_buckets")}
            for s in collected["hn"]["stories"][: metrics["hn"]["top_n"]]
        ],
    }
    return issue, warnings


def to_markdown(issue: dict, artifact_url: str = "") -> str:
    """Plain-markdown rendering: the fallback delivery if the artifact can't be
    published, and handy for reading the issue in a terminal."""
    m = issue["metrics"]["hn"]
    L = [f"# {issue['headline']}", "", f"*{issue['date']} · temperature {issue['temperature']}/100 · {issue['mood']}*", "",
         issue["dek"], "", f"_{issue['temperature_rationale']}_", ""]
    L += [f"AI share of HN's top {m['top_n']}: {m['ai_share_points']:.0%} of points, {m['ai_count']} of {m['top_n']} stories.", ""]
    L += ["## The read", ""] + [p["text"] + " " + "".join(f"[{r}]" for r in p["refs"]) + "\n" for p in issue["the_read"]]
    L += ["## What the valley is arguing about", ""]
    for t in issue["threads"]:
        L += [f"### [{t['title']}]({t['hn_url']}) ({t['points']} pts, {t['num_comments']} comments)", "", t["take"], ""]
        L += [f"> {q['text']} ([{q['author']}]({q['url']}))" + "\n" for q in t["quotes"]]
    for key, label, a, b in (("shipped", "Shipped", "what", "why"), ("essays", "The essays", "title", "gist"),
                             ("research", "Research frontier", "title", "gist"), ("city", "The city", "title", "gist")):
        if issue[key]:
            L += [f"## {label}", ""] + [f"- [{r[a]}]({r['url']}): {r[b]}" for r in issue[key]] + [""]
    f = issue.get("future")
    if f:
        L += [f"## The future, from here: {f['horizon']}", ""] + [v + "\n" for v in f["vision"]]
        L += ["Assumptions:", ""] + [f"- {a}" for a in f["assumptions"]] + [""]
        L += ["Signals from today:", ""] + [f"- [{s['signal']}]({s['url']})" for s in f["signals"]] + [""]
        L += [f"What would break it: {f['would_break_it']}", ""]
    if issue.get("beneficiaries"):
        L += ["## Who benefits disproportionately", ""]
        for b in issue["beneficiaries"]:
            ev = ", ".join(f"[{e['source']}]({e['url']})" for e in b["evidence"])
            L += [f"- **{b['company']}** ({b['ticker'] or 'private'}, {b['mechanism']}): {b['why']} Breaks if: {b['what_breaks_it']} Evidence: {ev}"]
        L.append("")
    if issue["for_the_book"]:
        L += ["## For the book", ""]
        L += [f"- {r['theme']}{' (' + ', '.join(r['tickers']) + ')' if r['tickers'] else ''}: {r['note']}" for r in issue["for_the_book"]]
        L.append("")
    q = issue["quote_of_the_day"]
    if q:
        L += ["## Quote of the day", "", f"> {q['text']}", f"> ([{q['author']}]({q['url']}))", ""]
    if issue.get("sources"):
        L += ["## Sources", ""] + [f"{c['n']}. [{c['title']}]({c['url']}) ({c['source']})" for c in issue["sources"]["cited"]] + [""]
    if artifact_url:
        L += [f"[Open the dispatch]({artifact_url})"]
    return "\n".join(L)


def index_entry(issue: dict) -> dict:
    m = issue["metrics"]
    return {
        "date": issue["date"],
        "generated_at": issue["generated_at"],
        "feeds_since": m["feeds_since"],
        "headline": issue["headline"],
        "dek": issue["dek"],
        "mood": issue["mood"],
        "temperature": issue["temperature"],
        "ai_share_points": m["hn"]["ai_share_points"],
        "ai_share_count": m["hn"]["ai_share_count"],
        "ai_share_comments": m["hn"]["ai_share_comments"],
        "stance_shares": issue["stance_shares"],
        # Ticker, or company name for private ones: feeds the "most-named" tally on the page.
        "beneficiaries": [b["ticker"] or b["company"] for b in issue.get("beneficiaries") or []],
    }


def update_index(index: dict, issue: dict) -> dict:
    rows = [r for r in index.get("issues") or [] if r.get("date") != issue["date"]]  # same-day rerun replaces
    rows.append(index_entry(issue))
    rows.sort(key=lambda r: r["date"], reverse=True)
    return {"schema": SCHEMA_VERSION, "updated_at": issue["generated_at"], "issues": rows[:INDEX_KEEP]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--run", default="out", help="run directory written by collect")
    ap.add_argument("--artifact-url", default="", help="link appended to dispatch.md")
    args = ap.parse_args(argv)
    run = pathlib.Path(args.run)

    draft = json.loads((run / "issue.draft.json").read_text())
    collected = json.loads((run / "collected.json").read_text())
    metrics = json.loads((run / "metrics.json").read_text())
    idx_path = run / "index.json"
    index = json.loads(idx_path.read_text()) if idx_path.exists() and idx_path.read_text().strip() else {"issues": []}

    try:
        issue, warnings = build_issue(draft, collected, metrics)
    except DraftError as e:
        print(f"DRAFT REJECTED: {len(e.problems)} problem(s). Fix issue.draft.json and rerun:", file=sys.stderr)
        for p in e.problems:
            print(f"  - {p}", file=sys.stderr)
        return 1

    pub = run / "publish"
    (pub / "issues").mkdir(parents=True, exist_ok=True)
    issue_path = pub / "issues" / f"{issue['date']}.json"
    issue_path.write_text(json.dumps(issue, ensure_ascii=False, separators=(",", ":")))
    (pub / "index.json").write_text(json.dumps(update_index(index, issue), ensure_ascii=False, indent=1))
    (pub / "dispatch.md").write_text(to_markdown(issue, args.artifact_url))

    for w in warnings:
        print(f"warning: {w}")
    print(f"ok: {issue_path} ({issue_path.stat().st_size // 1024} KB), index rows {len(update_index(index, issue)['issues'])}")
    print(f"headline: {issue['headline']} | temp {issue['temperature']} | mood {issue['mood']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
