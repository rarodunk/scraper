"""Step 3 of the daily run: validate the synthesizer's draft against the
collected data, enrich it, and build the files to publish.

Usage:
    python3 -m sf_dispatch.finalize --run out/

Reads  out/issue.draft.json, out/collected.json, out/metrics.json, out/index.json (optional)
Writes out/publish/index.json and out/publish/issues/<date>.json

The point of this step is auditability: the synthesizer writes prose, but
every factual handle in the issue is checked or overwritten from source data.
  - every link must be a URL that appears in collected.json
  - every number in a figure must appear in the text of the sources it cites,
    or be shown as `derived` arithmetic on numbers that do, and that
    arithmetic must actually produce the stated value
  - HN comments are never evidence: they count only as votes inside a
    consensus item, and that item must clear a supermajority bar this file
    computes from per-comment labels, not one the draft asserts
  - every benchmark score and the score it is compared with must appear in the
    text of the sources cited
  - the whole issue must fit a word budget, so it stays a brief
  - the list of companies helped and hurt is rolled up here from the stories
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import sys

from .sources import FEEDS, HF_DAILY_PAPERS_URL

SCHEMA_VERSION = 7
INDEX_KEEP = 730  # two years of compact index rows (~300 bytes each)

# The issue is a brief: a hard cap on editorial words (labels, tickers, urls and
# source titles are not counted; see count_words).
WORD_CAP = 1000

STORY_KINDS = {"frontier": "Frontier", "business": "Business", "moat": "Moat", "policy": "Policy"}
# When a story could first show up in reported numbers.
TIMING = {"now": "In numbers now", "quarters": "Next few quarters", "1-2 years": "1-2 years out", "3+ years": "3+ years out"}
EFFECTS = ("tailwind", "headwind")
# Scoreboard: best_overall means the top of the whole benchmark as the source reports it;
# a win over one named rival or the paper's own baseline is beats_rival.
STANDINGS = {"best_overall": "Best overall", "beats_rival": "Beats one rival", "trails": "Trails"}
# Real-life use: running for a named user, or shown working by its builder or a tester.
USE_STATUS = {"deployed": "In production", "demo": "Demonstrated"}
CONFIDENCE = ("likely", "plausible", "speculative")
TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")  # MU, BRK.B, 2330.TW

# Consensus bar. The comment sample is the most-replied top-level comments,
# which over-represents disagreement, so clearing this bar is conservative.
VOTES = ("agree", "disagree", "aside")  # aside = jokes, tangents, questions: not counted
CONSENSUS_MIN_SUBSTANTIVE = 7  # of HN_COMMENTS_PER_THREAD (15) sampled
CONSENSUS_MIN_SHARE = 0.80

# A number as written in prose: 4.47, 1,200, 91. Units and signs are ignored.
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
# A quantity with an optional magnitude suffix: 4.47B, 850M, 1,200, 12k, 3bn.
# The suffix only counts when no letter follows it, so "4 Mistral" is 4, not 4 million.
QTY = re.compile(r"(\d+(?:[.,]\d+)*)(?:\s*(bn|[kKmMbBtT])(?![A-Za-z]))?")
SCALE = {"": 1.0, "k": 1e3, "m": 1e6, "b": 1e9, "bn": 1e9, "t": 1e12}
DERIVED_TOLERANCE = 0.025  # relative; covers rounding a result to 2-3 significant figures
# Unit conversions a `derived` expression may use without a source: quarters,
# months, weeks and days per year, and percent. "850M * 4" annualises quarterly
# interest; nothing else gets in unsourced.
DERIVED_CONSTANTS = {"4", "12", "52", "365", "100"}
# Prose numbers that need no source: small counts ("three labs" written "3",
# "Gemini 4", "Q3") and calendar years. Everything else in the running text is
# checked against that entry's cited sources (a warning).
def _is_free_prose_number(n: str) -> bool:
    try:
        f = float(n)
    except ValueError:
        return True
    return f.is_integer() and (f < 10 or 1900 <= f <= 2100)


class DraftError(Exception):
    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


def _norm_num(x: str) -> str:
    """'1,200' -> '1200', '4.50' -> '4.5', '007' -> '7': compare numbers, not spellings."""
    x = x.replace(",", "")
    if "." in x:
        x = x.rstrip("0").rstrip(".")
    return x.lstrip("0") or "0"


def _numbers(text: str) -> set[str]:
    return {_norm_num(n) for n in NUMBER.findall(text or "")}


# Sources often spell small numbers out ("roughly five turns", "a dozen labs",
# "twice as fast"). Words count as their digits on the source side only, so a
# figure "~5" can cite "five"; a figure must still be written in digits.
NUMBER_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty".split())}
NUMBER_WORDS.update({"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
                     "ninety": "90", "hundred": "100", "dozen": "12", "twice": "2", "double": "2", "triple": "3",
                     "half": "0.5", "quarter": "0.25"})
_WORD = re.compile(r"[a-z]+")


def _source_numbers(text: str) -> set[str]:
    return _numbers(text) | {NUMBER_WORDS[w] for w in _WORD.findall((text or "").lower()) if w in NUMBER_WORDS}


def _qty(m: re.Match) -> float:
    return float(m.group(1).replace(",", "")) * SCALE[(m.group(2) or "").lower()]


def _eval_arith(node: ast.AST) -> float:
    """Evaluate + - * / and parentheses over numbers, nothing else (no names, no calls)."""
    if isinstance(node, ast.Expression):
        return _eval_arith(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        return -_eval_arith(node.operand)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        a, b = _eval_arith(node.left), _eval_arith(node.right)
        return {ast.Add: a + b, ast.Sub: a - b, ast.Mult: a * b}.get(type(node.op)) if not isinstance(node.op, ast.Div) else a / b
    raise ValueError("only numbers and + - * / ( ) are allowed")


def check_derived(value: str, derived: str) -> str | None:
    """Return None if `derived` (e.g. '4.47B / 1,200') evaluates to the number in
    `value` (e.g. '~$3.7M') within rounding tolerance, else a reason. A '%' value
    also matches a fractional result (0.7 -> 70%)."""
    expr = QTY.sub(lambda m: repr(_qty(m)), derived.replace("$", "").replace("~", "").replace("×", "*"))
    try:
        result = _eval_arith(ast.parse(expr, mode="eval"))
    except (SyntaxError, ValueError, ZeroDivisionError) as e:
        return f"derived must be arithmetic on sourced numbers like '141 / 13' ({e.__class__.__name__})"
    m = QTY.search(value)
    if not m:
        return "value needs a number when derived is given"
    target = _qty(m)
    candidates = [result, result * 100] if "%" in value else [result]
    if any(abs(c - target) <= DERIVED_TOLERANCE * abs(target) for c in candidates):
        return None
    return f"derived evaluates to {result:.4g}, but value says {value!r}; fix the arithmetic or the units (K/M/B/T on both)"


def _lookups(collected: dict) -> tuple[dict, dict, dict[str, dict]]:
    """Index the collected data. `meta` maps every citable URL to a title,
    source name, kind and the text we hold for it (used to check figures).
    It is both the allow-list for links and what the Sources section is built from."""
    stories = {s["id"]: s for s in collected["hn"]["stories"]}
    comments = {cm["id"]: cm for t in collected["hn"]["threads"] for cm in t["comments"]}
    feed_by_url = {i["url"]: i for i in collected["feeds"]}
    meta: dict[str, dict] = {}
    for s in stories.values():
        # The brief holds only the title for linked articles, plus the post body for Show/Ask HN.
        body = f"{s['title']}\n{s.get('text', '')}"
        meta.setdefault(s["url"], {"title": s["title"], "source": s["domain"], "kind": "story", "text": body})
        # Self posts (Ask HN) have url == hn_url, so they end up as kind "hn".
        meta[s["hn_url"]] = {"title": s["title"], "source": "Hacker News", "kind": "hn", "text": body,
                             "builder_post": bool(s.get("text"))}
    for cm in comments.values():
        story = stories.get(cm["story_id"], {})
        meta[cm["url"]] = {"title": f"{cm['author']} on “{story.get('title', '')}”", "source": "Hacker News comment",
                           "kind": "comment", "text": cm["text"]}
    for i in feed_by_url.values():
        meta[i["url"]] = {"title": i["title"], "source": i["source_name"], "kind": "feed",
                          "text": f"{i['title']}\n{i.get('excerpt', '')}"}
    for p in collected["papers"]:
        meta[p["url"]] = {"title": p["title"], "source": "Hugging Face papers", "kind": "paper",
                          "text": f"{p['title']}\n{p.get('summary', '')}"}
    return stories, comments, meta


def _as_int(x) -> int | None:
    """Accept 50953687, "50953687" or "c50953687" (the brief prints ids with a c prefix)."""
    try:
        return int(str(x).lstrip("c"))
    except (TypeError, ValueError):
        return None


def count_words(node) -> int:
    """Editorial words in an issue: the prose a reader has to get through."""
    skip = {"sources", "refs", "ref", "url", "hn_url", "ticker", "kind", "timing", "effect", "standing", "status", "confidence"}
    if isinstance(node, str):
        return len(node.split())
    if isinstance(node, dict):
        return sum(count_words(v) for k, v in node.items() if k not in skip)
    if isinstance(node, list):
        return sum(count_words(v) for v in node)
    return 0


def roll_up_moves(stories: list[dict]) -> list[dict]:
    """One row per company across all stories, in story order (stories are ranked).
    A company helped by one story and hurt by another is "mixed", never netted off."""
    rows: dict[str, dict] = {}
    for st in stories:
        for x in st["exposure"]:
            row = rows.setdefault(x["ticker"] or x["company"].lower(),
                                  {"company": x["company"], "ticker": x["ticker"], "effects": set(), "stories": []})
            row["effects"].add(x["effect"])
            if st["rank"] not in row["stories"]:
                row["stories"].append(st["rank"])
    return [{"company": r["company"], "ticker": r["ticker"], "stories": r["stories"],
             "net": "mixed" if len(r["effects"]) > 1 else next(iter(r["effects"]))} for r in rows.values()]


def build_issue(draft: dict, collected: dict, metrics: dict) -> tuple[dict, list[str]]:
    """Return (issue, warnings). Raises DraftError listing every problem found."""
    problems: list[str] = []
    warnings: list[str] = []
    hn_stories, comments, meta = _lookups(collected)
    cited: list[str] = []  # every URL the issue links to, in order of first use -> Sources section
    # (where, prose, cited urls) for the prose-number check at the end of build_issue.
    prose_checks: list[tuple[str, str, list[str]]] = []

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
        """Allow-list check. HN comments are opinion, not evidence: outside a
        consensus item they are rejected wherever a source is required."""
        if u not in meta:
            problems.append(f"{where}: url not in collected data: {u!r}")
            return False
        if meta[u]["kind"] == "comment":
            problems.append(f"{where}: HN comments are not evidence; cite the primary or reported source ({u})")
            return False
        return True

    def sources_for(srcs, where: str, lo: int = 1, hi: int = 3, builder_post_ok: bool = False) -> list[str]:
        """Allow-listed evidence urls; an HN discussion page alone is chatter, not evidence.
        With builder_post_ok (a demo use case), a Show/Ask HN self-post that has text
        counts on its own: there the HN page is the builder's own account."""
        if not lo <= len(srcs) <= hi:
            problems.append(f"{where}: cite {lo}-{hi} sources (has {len(srcs)})")
        ok = [u for k, u in enumerate(srcs) if check_url(u, f"{where}.sources[{k}]")]
        chatter = lambda u: meta[u]["kind"] == "hn" and not (builder_post_ok and meta[u].get("builder_post"))
        if ok and all(chatter(u) for u in ok):
            problems.append(f"{where}: needs a primary or reported source, not only an HN discussion page")
        return ok

    def figures_for(raw_figs, ok_srcs: list[str], where: str, max_n: int) -> list[dict]:
        """Every number must trace to the cited sources' text. With `derived`, the
        operands must trace and the arithmetic must produce the value; the page
        prints the arithmetic so the reader can redo it."""
        src_numbers = set().union(*(_source_numbers(meta[u]["text"]) for u in ok_srcs)) if ok_srcs else set()
        if len(raw_figs) > max_n:
            problems.append(f"{where}: at most {max_n} figures")
        out = []
        for k, fg in enumerate(raw_figs):
            label = text(fg.get("label"), 1, 40, f"{where}.figures[{k}].label")
            value = text(fg.get("value"), 1, 24, f"{where}.figures[{k}].value")
            derived = str(fg.get("derived") or "").strip()
            missing = sorted(_numbers(derived or value) - src_numbers - (DERIVED_CONSTANTS if derived else set()))
            if missing and ok_srcs:
                problems.append(
                    f"{where}.figures[{k}]: {missing} not found in the cited sources' text; state figures as the "
                    "source does, or put the arithmetic on sourced numbers in 'derived'")
            if derived and (why := check_derived(value, derived)):
                problems.append(f"{where}.figures[{k}]: {why}")
            out.append({"label": label, "value": value, **({"derived": derived} if derived else {})})
        return out

    def text(val, lo: int, hi: int, where: str) -> str:
        v = str(val or "").strip()
        if not lo <= len(v) <= hi:
            problems.append(f"{where} must be {lo}-{hi} chars (is {len(v)})")
        return v

    if draft.get("date") != metrics["date"]:
        problems.append(f"date {draft.get('date')!r} != collection date {metrics['date']!r}")

    def ticker_ok(tk, where: str):
        if tk is not None and not (isinstance(tk, str) and TICKER.match(tk)):
            problems.append(f"{where}: ticker must be an uppercase symbol or null for private companies")
        return tk

    def one_of(val, allowed, where: str):
        if val not in allowed:
            problems.append(f"{where} {val!r} not in {tuple(allowed)}")
        return val

    def rows_of(key: str, lo: int, hi: int) -> list[dict]:
        rows = need(key, list)
        if not lo <= len(rows) <= hi:
            problems.append(f"{key} must have {lo}-{hi} entries (has {len(rows)})")
        bad = [n for n, r in enumerate(rows) if not isinstance(r, dict)]
        problems.extend(f"{key}[{n}]: must be an object" for n in bad)
        return [r for r in rows if isinstance(r, dict)]

    def cite_all(ok_srcs: list[str]) -> dict:
        return {"sources": [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_srcs],
                "refs": [cite(u) for u in ok_srcs]}

    headline = text(draft.get("headline"), 8, 90, "headline")
    temperature = draft.get("temperature")
    if not isinstance(temperature, int) or not 0 <= temperature <= 100:
        problems.append("temperature must be an int 0-100")
    mood = need("mood", str).strip()
    if not mood or len(mood.split()) > 5:
        problems.append("mood must be 1-5 words")
    rationale = text(draft.get("temperature_rationale"), 10, 200, "temperature_rationale")

    # The bottom line: what changed today for someone who owns or shorts AI exposure.
    bl = need("bottom_line", dict)
    bl_srcs = sources_for(bl.get("sources") or [], "bottom_line", 1, 4)
    bottom_line = {"text": text(bl.get("text"), 80, 480, "bottom_line.text"), "refs": [cite(u) for u in bl_srcs]}
    prose_checks.append(("bottom_line", bottom_line["text"], bl_srcs))

    # Stories: the ranked core. Each carries the mechanism, the money, the timing, who it
    # moves and the catch, so nothing about it needs repeating elsewhere in the issue.
    top = []
    for n, st in enumerate(rows_of("stories", 3, 5)):
        where = f"stories[{n}]"
        kind = one_of(st.get("kind"), STORY_KINDS, f"{where}: kind")
        ok_srcs = sources_for(st.get("sources") or [], where)
        raw_exp = st.get("exposure") or []
        if not 1 <= len(raw_exp) <= 4:
            problems.append(f"{where}: name 1-4 companies in exposure (has {len(raw_exp)})")
        row = {
            "rank": n + 1, "kind": kind,
            "headline": text(st.get("headline"), 10, 110, f"{where}.headline"),
            "figures": figures_for(st.get("figures") or [], ok_srcs, where, 3),
            # A frontier story has to explain how the thing works, so it has a higher floor.
            "what": text(st.get("what"), 160 if kind == "frontier" else 60, 480, f"{where}.what"),
            "so_what": text(st.get("so_what"), 80, 420, f"{where}.so_what"),
            "timing": one_of(st.get("timing"), TIMING, f"{where}: timing"),
            "exposure": [{"company": text(x.get("company"), 1, 40, f"{where}.exposure[{k}].company"),
                          "ticker": ticker_ok(x.get("ticker"), f"{where}.exposure[{k}]"),
                          "effect": one_of(x.get("effect"), EFFECTS, f"{where}.exposure[{k}]: effect"),
                          "why": text(x.get("why"), 5, 90, f"{where}.exposure[{k}].why")} for k, x in enumerate(raw_exp)],
            "caveat": text(st.get("caveat"), 10, 180, f"{where}.caveat"),
            **cite_all(ok_srcs),
        }
        prose_checks.append((where, "\n".join(row[f] for f in ("headline", "what", "so_what", "caveat")), ok_srcs))
        top.append(row)
    if top and not any(r["kind"] == "frontier" for r in top):
        problems.append("stories: at least one must be kind 'frontier'")

    # Scoreboard: benchmark results that say something about who leads. Scores go
    # through the same source check as every other figure.
    scoreboard = []
    for n, e in enumerate(rows_of("scoreboard", 0, 3)):
        where = f"scoreboard[{n}]"
        ok_srcs = sources_for(e.get("sources") or [], where)
        checked = figures_for([{"label": "Score", "value": e.get("score")}, {"label": "Compared with", "value": e.get("versus")}],
                              ok_srcs, where, 2)
        scoreboard.append({
            "model": text(e.get("model"), 2, 50, f"{where}.model"),
            "benchmark": text(e.get("benchmark"), 2, 70, f"{where}.benchmark"),
            "score": checked[0]["value"], "versus": checked[1]["value"],
            "versus_who": text(e.get("versus_who"), 2, 50, f"{where}.versus_who"),
            "standing": one_of(e.get("standing"), STANDINGS, f"{where}: standing"),
            **cite_all(ok_srcs),
        })

    # In use: what someone is actually doing with this now.
    in_use = []
    for n, u in enumerate(rows_of("in_use", 1, 2)):
        where = f"in_use[{n}]"
        status = one_of(u.get("status"), USE_STATUS, f"{where}: status")
        ok_srcs = sources_for(u.get("sources") or [], where, builder_post_ok=status == "demo")
        row = {
            "title": text(u.get("title"), 10, 100, f"{where}.title"), "status": status,
            "what": text(u.get("what"), 60, 360, f"{where}.what"),
            "figures": figures_for(u.get("figures") or [], ok_srcs, where, 2),
            "caveat": text(u.get("caveat"), 10, 140, f"{where}.caveat"),
            **cite_all(ok_srcs),
        }
        prose_checks.append((where, f"{row['title']}\n{row['what']}", ok_srcs))
        in_use.append(row)

    # Early signals: papers and posts ahead of the numbers, one sentence each.
    early = []
    for n, r in enumerate(rows_of("early", 0, 3)):
        where = f"early[{n}]"
        ok_srcs = sources_for([r.get("url")], where)
        row = {"title": text(r.get("title"), 5, 90, f"{where}.title"),
               "signal": text(r.get("signal"), 40, 280, f"{where}.signal"), **cite_all(ok_srcs)}
        prose_checks.append((where, row["signal"], ok_srcs))
        early.append(row)

    # Where this goes: one paragraph with a confidence word and what would break it.
    nx = need("next", dict)
    outlook = {
        "horizon": text(nx.get("horizon"), 1, 40, "next.horizon"), "text": text(nx.get("text"), 100, 650, "next.text"),
        "confidence": one_of(nx.get("confidence"), CONFIDENCE, "next: confidence"),
        "breaks_if": text(nx.get("breaks_if"), 10, 160, "next.breaks_if"),
    }
    watch = [{"indicator": text(w.get("indicator"), 5, 90, f"watch[{k}].indicator"),
              "threshold": text(w.get("threshold"), 3, 80, f"watch[{k}].threshold"),
              "why": text(w.get("why"), 10, 140, f"watch[{k}].why")} for k, w in enumerate(rows_of("watch", 2, 3))]

    # Consensus: optional, and only for an overwhelming, reasoned majority. The draft
    # labels every sampled comment; the counting and the bar are here.
    consensus = None
    c = draft.get("consensus")
    if c:
        sid = _as_int(c.get("hn_id"))
        s = hn_stories.get(sid) if sid is not None else None
        sample = {cid for cid, cm in comments.items() if cm["story_id"] == sid}
        if s is None or not sample:
            problems.append(f"consensus: hn_id {c.get('hn_id')!r} is not a thread with sampled comments")
        else:
            votes: dict[int, str] = {}
            for k, v in (c.get("votes") or {}).items():
                cid = _as_int(k)
                if cid not in sample:
                    problems.append(f"consensus.votes: {k!r} is not a sampled comment of this thread")
                elif v not in VOTES:
                    problems.append(f"consensus.votes[{k}]: {v!r} not in {VOTES}")
                else:
                    votes[cid] = v
            if unlabelled := sorted(sample - set(votes)):
                problems.append(f"consensus: label every sampled comment of the thread; missing {', '.join(f'c{i}' for i in unlabelled)}")
            agree = sum(v == "agree" for v in votes.values())
            substantive = agree + sum(v == "disagree" for v in votes.values())
            if substantive < CONSENSUS_MIN_SUBSTANTIVE:
                problems.append(f"consensus: only {substantive} substantive comments; needs >= {CONSENSUS_MIN_SUBSTANTIVE}. Drop it.")
            elif agree / substantive < CONSENSUS_MIN_SHARE:
                problems.append(f"consensus: {agree} of {substantive} substantive comments agree ({agree / substantive:.0%}); "
                                f"below the {CONSENSUS_MIN_SHARE:.0%} bar. Drop it.")
            consensus = {"position": text(c.get("position"), 20, 260, "consensus.position"), "agree": agree,
                         "substantive": substantive, "title": s["title"], "hn_url": s["hn_url"], "refs": [cite(s["hn_url"])]}

    editorial = {"headline": headline, "bottom_line": bottom_line, "temperature_rationale": rationale, "stories": top,
                 "scoreboard": scoreboard, "in_use": in_use, "early": early, "next": outlook, "watch": watch, "consensus": consensus}
    words = count_words(editorial)
    if words > WORD_CAP:
        by_part = ", ".join(f"{k} {count_words(v)}" for k, v in sorted(editorial.items(), key=lambda kv: -count_words(kv[1])) if v)
        problems.append(f"issue is {words} words; the cap is {WORD_CAP}. Cut the weakest story or signal first, then tighten ({by_part})")

    if problems:
        raise DraftError(problems)

    # Prose numbers: figures are enforced above; numbers in running text are only
    # flagged, because some are legitimate background (a GPU's 24 GB) the sources
    # never state. Any checked figure value may be repeated in prose anywhere.
    figure_numbers = {x for row in top + in_use for g in row["figures"] for x in _numbers(g["value"])}
    figure_numbers |= {x for e in scoreboard for v in (e["score"], e["versus"]) for x in _numbers(v)}
    for where, prose, srcs in prose_checks:
        allowed = figure_numbers.union(*(_source_numbers(meta[u]["text"]) for u in srcs))
        loose = sorted({n for n in NUMBER.findall(prose) if _norm_num(n) not in allowed and not _is_free_prose_number(_norm_num(n))})
        if loose:
            warnings.append(f"{where}: prose numbers not in its cited sources: {', '.join(loose)}. "
                            "Keep a number only if it is background you are sure of; otherwise cite it or cut it")

    # Sources: everything cited (numbered, titles from data) + everything read this morning.
    feed_urls = {f.id: f.url for f in FEEDS}
    feed_urls.update({"hn": "https://news.ycombinator.com/", "hf": HF_DAILY_PAPERS_URL.replace("/api/", "/")})
    sources = {
        # `text` is only for checking figures; it stays out of the published issue.
        "cited": [{"n": i, "url": u, **{k: v for k, v in meta[u].items() if k not in ("text", "builder_post")}}
                  for i, u in enumerate(cited, start=1)],
        "consulted": [{**h, "url": feed_urls.get(h["id"], "")} for h in metrics["source_health"]],
    }

    issue = {
        "schema": SCHEMA_VERSION,
        "date": metrics["date"],
        "generated_at": metrics["generated_at"],
        "words": words,
        "temperature": temperature,
        "mood": mood,
        **editorial,
        "moves": roll_up_moves(top),
        "sources": sources,
        "metrics": metrics,
    }
    return issue, warnings


def to_markdown(issue: dict, artifact_url: str = "") -> str:
    """Plain-markdown rendering: the fallback delivery if the artifact can't be
    published, and handy for reading the issue in a terminal."""
    refs = lambda ns: "".join(f"[{r}]" for r in ns)
    figs = lambda gs: "; ".join(f"{g['label']}: {g['value']}" + (f" (= {g['derived']})" if g.get("derived") else "") for g in gs)
    name = lambda x: x["ticker"] or x["company"]
    L = [f"# {issue['headline']}", "", f"*{issue['date']} · temperature {issue['temperature']}/100 · {issue['mood']}*", "",
         f"{issue['bottom_line']['text']} {refs(issue['bottom_line']['refs'])}", ""]
    for net, label in (("tailwind", "Helped"), ("headwind", "Hurt"), ("mixed", "Cuts both ways")):
        if rows := [m for m in issue["moves"] if m["net"] == net]:
            L += [f"{label}: " + ", ".join(name(m) for m in rows), ""]
    for st in issue["stories"]:
        L += [f"## {st['rank']}. {st['headline']}", "", f"{STORY_KINDS[st['kind']]} · {TIMING[st['timing']]}", ""]
        if st["figures"]:
            L += [figs(st["figures"]), ""]
        L += [f"{st['what']} {refs(st['refs'])}", "", f"Why it matters: {st['so_what']}", ""]
        L += [f"- {name(x)} {x['effect']}: {x['why']}" for x in st["exposure"]] + ["", f"The catch: {st['caveat']}", ""]
    if issue["scoreboard"]:
        L += ["## Scoreboard", ""] + [f"- {e['model']}, {e['benchmark']}: {e['score']} vs {e['versus']} ({e['versus_who']}). "
                                      f"{STANDINGS[e['standing']]}. {refs(e['refs'])}" for e in issue["scoreboard"]] + [""]
    L += ["## In use", ""]
    for u in issue["in_use"]:
        L += [f"- {u['title']} [{USE_STATUS[u['status']]}]: {u['what']} {figs(u['figures'])} The catch: {u['caveat']} {refs(u['refs'])}"]
    if issue["early"]:
        L += ["", "## Early signals", ""] + [f"- {r['title']}: {r['signal']} {refs(r['refs'])}" for r in issue["early"]]
    nx = issue["next"]
    L += ["", f"## Where this goes: {nx['horizon']} ({nx['confidence']})", "", nx["text"], "", f"Breaks if: {nx['breaks_if']}", "", "Watch:", ""]
    L += [f"- {w['indicator']}: {w['threshold']}. {w['why']}" for w in issue["watch"]] + [""]
    if c := issue["consensus"]:
        L += [f"Hacker News agrees ({c['agree']} of {c['substantive']}): {c['position']}", ""]
    L += ["## Sources", ""] + [f"{c['n']}. [{c['title']}]({c['url']}) ({c['source']})" for c in issue["sources"]["cited"]] + [""]
    if artifact_url:
        L += [f"[Open the dispatch]({artifact_url})"]
    return "\n".join(L)


def index_entry(issue: dict) -> dict:
    m = issue["metrics"]
    names = lambda net: [r["ticker"] or r["company"] for r in issue["moves"] if r["net"] == net]
    return {
        "date": issue["date"],
        "generated_at": issue["generated_at"],
        "feeds_since": m["feeds_since"],
        "headline": issue["headline"],
        "mood": issue["mood"],
        "temperature": issue["temperature"],
        "ai_share_points": m["hn"]["ai_share_points"],
        "ai_share_count": m["hn"]["ai_share_count"],
        "ai_share_comments": m["hn"]["ai_share_comments"],
        "stories": [st["headline"] for st in issue["stories"]],
        # Ticker, or company name for private ones. "beneficiaries" keeps its name so
        # the archive's older rows and the older issues' tally still line up.
        "beneficiaries": names("tailwind"),
        "hurt": names("headwind"),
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
    new_index = update_index(index, issue)
    (pub / "index.json").write_text(json.dumps(new_index, ensure_ascii=False, indent=1))
    (pub / "dispatch.md").write_text(to_markdown(issue, args.artifact_url))

    for w in warnings:
        print(f"warning: {w}")
    print(f"ok: {issue_path} ({issue_path.stat().st_size // 1024} KB), index rows {len(new_index['issues'])}")
    print(f"headline: {issue['headline']} | temp {issue['temperature']} | {issue['words']} of {WORD_CAP} words | "
          f"stories {[st['kind'] for st in issue['stories']]} | scoreboard {len(issue['scoreboard'])} | in use {len(issue['in_use'])} | "
          f"early {len(issue['early'])} | consensus {'yes' if issue['consensus'] else 'no'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
