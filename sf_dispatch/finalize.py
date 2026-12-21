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
  - HN comments are never evidence: they may be cited only inside a consensus
    item, and a consensus item must clear a supermajority bar that this file
    computes from per-comment labels, not one the draft asserts
  - every quote must be a verbatim excerpt of the cited HN comment
  - every benchmark score and prior best on the evals board must appear in the
    text of the sources it cites
  - "Now possible" use cases carry an honest status (deployed, demo, enabled),
    and most of them must be things that actually happened
  - story titles, points, comment counts, authors and permalinks are filled
    from collected.json, never taken from the draft
Any violation is a hard error (exit 1) with a list of what to fix.
"""

from __future__ import annotations

import argparse
import ast
import json
import pathlib
import re
import sys

from .net import normalize_ws
from .sources import FEEDS, HF_DAILY_PAPERS_URL

SCHEMA_VERSION = 6
INDEX_KEEP = 730  # two years of compact index rows (~300 bytes each)

# What counts as a development. Order is the page's section order.
KINDS = ("business", "tech", "customer", "moat")
MOAT_DIRECTIONS = ("widening", "narrowing")
# Frontier deep-dives: where on the frontier the development sits.
AREAS = ("models", "research", "chips", "robotics", "agents", "science", "infrastructure")
# Evals board: how a result stands against the best the sources report.
EVAL_STANDINGS = ("new_best", "matches", "trails", "first_result")
# Frontier deep dives: which way a development cuts for a company.
EFFECTS = ("tailwind", "headwind")
# Vision timeline: calibrated words, so a reader can tell a forecast from a dare.
CONFIDENCE = ("likely", "plausible", "speculative")
# Why a company captures more than its share of the value AI creates.
MECHANISMS = ("scarce input", "toll road", "distribution", "operating leverage", "second-order demand", "regulatory moat")
# "Now possible": real-life use cases, each labelled by how real it is.
#   deployed - running in production for a named user, ideally with a measured outcome
#   demo     - shown working by its builder or a hands-on tester, not yet in production
#   enabled  - a capability that shipped makes this newly possible; nobody has shown it yet
USE_STATUS = ("deployed", "demo", "enabled")
USE_LABELS = {"deployed": "In production", "demo": "Demonstrated", "enabled": "Newly possible"}
USE_DOMAINS = ("work", "code", "science", "health", "physical", "consumer", "creative", "security", "education")
USE_MIN_SHOWN = 2    # deployed + demo: the section is mostly things that happened
USE_MAX_ENABLED = 2  # and at most two extrapolations from a capability
TICKER = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{0,9}$")  # MU, BRK.B, 2330.TW

# Consensus bar. The comment sample is the most-replied top-level comments,
# which over-represents disagreement, so clearing this bar is conservative.
VOTES = ("agree", "disagree", "aside")  # aside = jokes, tangents, questions: not counted
CONSENSUS_MIN_SUBSTANTIVE = 7  # of HN_COMMENTS_PER_THREAD (15) sampled
CONSENSUS_MIN_SHARE = 0.75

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
# "Gemini 4", "Q3") and calendar years. Everything else in the_read, developments
# and frontier text is checked against that entry's cited sources (a warning).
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


def _lookups(collected: dict) -> tuple[dict, dict, dict, dict[str, dict]]:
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
    return {"comment_id": cid, "text": text, "author": cm["author"], "url": cm["url"], "replies": cm["replies"]}


def build_issue(draft: dict, collected: dict, metrics: dict) -> tuple[dict, list[str]]:
    """Return (issue, warnings). Raises DraftError listing every problem found."""
    problems: list[str] = []
    warnings: list[str] = []
    stories, comments, feed_by_url, meta = _lookups(collected)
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

    headline = text(draft.get("headline"), 8, 90, "headline")
    dek = text(draft.get("dek"), 1, 240, "dek")
    temperature = draft.get("temperature")
    if not isinstance(temperature, int) or not 0 <= temperature <= 100:
        problems.append("temperature must be an int 0-100")
    mood = need("mood", str).strip()
    if not mood or len(mood.split()) > 5:
        problems.append("mood must be 1-5 words")
    rationale = need("temperature_rationale", str).strip()

    # The read: what today's developments add up to. Every paragraph carries its sources.
    the_read = []
    raw_read = need("the_read", list)
    if not 2 <= len(raw_read) <= 4:
        problems.append("the_read must be 2-4 paragraphs")
    for n, para in enumerate(raw_read):
        if not isinstance(para, dict) or not str(para.get("text") or "").strip():
            problems.append(f'the_read[{n}]: must be {{"text": ..., "sources": [urls]}}')
            continue
        srcs = para.get("sources") or []
        if not 1 <= len(srcs) <= 5:
            problems.append(f"the_read[{n}]: cite 1-5 sources (has {len(srcs)})")
        ok_read = [u for k, u in enumerate(srcs) if check_url(u, f"the_read[{n}].sources[{k}]")]
        the_read.append({"text": para["text"].strip(), "refs": sorted({cite(u) for u in ok_read})})
        prose_checks.append((f"the_read[{n}]", para["text"], ok_read))

    # Now possible: real-life use cases. A scene the reader can picture (who does
    # what, what the AI does), before vs after, and an honest status.
    use_cases = []
    raw_uc = need("use_cases", list)
    if not 3 <= len(raw_uc) <= 6:
        problems.append(f"use_cases must have 3-6 entries (has {len(raw_uc)})")
    for n, uc in enumerate(raw_uc):
        where = f"use_cases[{n}]"
        if not isinstance(uc, dict):
            problems.append(f"{where}: must be an object")
            continue
        status, domain = uc.get("status"), uc.get("domain")
        if status not in USE_STATUS:
            problems.append(f"{where}: status {status!r} not in {USE_STATUS}")
        if domain not in USE_DOMAINS:
            problems.append(f"{where}: domain {domain!r} not in {USE_DOMAINS}")
        row = {
            "title": text(uc.get("title"), 10, 110, f"{where}.title"),
            "status": status, "domain": domain,
            "who": text(uc.get("who"), 2, 90, f"{where}.who"),
            "capability": text(uc.get("capability"), 2, 140, f"{where}.capability"),
            # The floor forces a scene, not a slogan: the person, the task, what the AI does, what comes back.
            "scene": text(uc.get("scene"), 120, 700, f"{where}.scene"),
            "before": text(uc.get("before"), 10, 260, f"{where}.before"),
            "after": text(uc.get("after"), 10, 260, f"{where}.after"),
            "caveat": text(uc.get("caveat"), 10, 300, f"{where}.caveat"),
        }
        ok_srcs = sources_for(uc.get("sources") or [], where, builder_post_ok=status == "demo")
        row["figures"] = figures_for(uc.get("figures") or [], ok_srcs, where, 3)
        row["sources"] = [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_srcs]
        row["refs"] = [cite(u) for u in ok_srcs]
        prose_checks.append((where, "\n".join(row[k] for k in ("scene", "before", "after")), ok_srcs))
        use_cases.append(row)
    shown = sum(u["status"] in ("deployed", "demo") for u in use_cases)
    if use_cases and shown < USE_MIN_SHOWN:
        problems.append(f"use_cases: at least {USE_MIN_SHOWN} must be deployed or demo, things that happened (has {shown})")
    if sum(u["status"] == "enabled" for u in use_cases) > USE_MAX_ENABLED:
        problems.append(f"use_cases: at most {USE_MAX_ENABLED} may be enabled (newly possible, not yet shown)")
    if use_cases and not any(u["status"] == "deployed" for u in use_cases):
        warnings.append("no deployed use case today; fine if true, but check the labs' customer stories and the river")

    # Developments: ranked, typed, sourced facts. The heart of the issue.
    developments = []
    raw_dev = need("developments", list)
    if not 3 <= len(raw_dev) <= 12:
        problems.append(f"developments must have 3-12 entries (has {len(raw_dev)})")
    for n, dv in enumerate(raw_dev):
        where = f"developments[{n}]"
        kind = dv.get("kind")
        if kind not in KINDS:
            problems.append(f"{where}: kind {kind!r} not in {KINDS}")
        dev_headline = text(dv.get("headline"), 10, 140, f"{where}.headline")
        so_what = text(dv.get("so_what"), 1, 400, f"{where}.so_what")
        ticker = dv.get("ticker")
        if ticker is not None and not (isinstance(ticker, str) and TICKER.match(ticker)):
            problems.append(f"{where}: ticker must be an uppercase symbol or null")
        direction = dv.get("direction")
        if kind == "moat" and direction not in MOAT_DIRECTIONS:
            problems.append(f"{where}: a moat development needs direction in {MOAT_DIRECTIONS}")
        ok_srcs = sources_for(dv.get("sources") or [], where)
        figures = figures_for(dv.get("figures") or [], ok_srcs, where, 3)
        prose_checks.append((where, f"{dev_headline}\n{so_what}", ok_srcs))
        developments.append({
            "rank": n + 1, "kind": kind, "company": str(dv.get("company") or "").strip(), "ticker": ticker,
            "headline": dev_headline, "figures": figures, "so_what": so_what,
            **({"direction": direction} if kind == "moat" else {}),
            "sources": [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_srcs],
            "refs": [cite(u) for u in ok_srcs],
        })

    # Frontier, explained: 1-4 deep dives with the technical mechanism, the delta vs
    # the prior state of the art, the limits, what it unlocks, and the investor read.
    frontier = []
    raw_fr = need("frontier", list)
    if not 1 <= len(raw_fr) <= 4:
        problems.append(f"frontier must have 1-4 entries (has {len(raw_fr)})")
    for n, fr in enumerate(raw_fr):
        where = f"frontier[{n}]"
        if fr.get("area") not in AREAS:
            problems.append(f"{where}: area {fr.get('area')!r} not in {AREAS}")
        ticker = fr.get("ticker")
        if ticker is not None and not (isinstance(ticker, str) and TICKER.match(ticker)):
            problems.append(f"{where}: ticker must be an uppercase symbol or null")
        row = {
            "title": text(fr.get("title"), 10, 110, f"{where}.title"),
            "area": fr.get("area"), "org": str(fr.get("org") or "").strip(), "ticker": ticker,
            "what_happened": text(fr.get("what_happened"), 20, 400, f"{where}.what_happened"),
            # The floor forces real mechanism (architecture, training, data, hardware), not a restated headline.
            "how_it_works": text(fr.get("how_it_works"), 160, 1000, f"{where}.how_it_works"),
            "whats_new": text(fr.get("whats_new"), 20, 400, f"{where}.whats_new"),
            "limits": text(fr.get("limits"), 20, 400, f"{where}.limits"),
            "unlocks": text(fr.get("unlocks"), 20, 400, f"{where}.unlocks"),
            # What the mechanism does to cost, demand, share or margins; the reason an investor reads this.
            "investor_read": text(fr.get("investor_read"), 60, 500, f"{where}.investor_read"),
        }
        exposure = []
        raw_exp = fr.get("exposure") or []
        if len(raw_exp) > 5:
            problems.append(f"{where}: at most 5 exposure entries")
        for k, x in enumerate(raw_exp):
            w2 = f"{where}.exposure[{k}]"
            tk = x.get("ticker")
            if tk is not None and not (isinstance(tk, str) and TICKER.match(tk)):
                problems.append(f"{w2}: ticker must be an uppercase symbol or null for private companies")
            if x.get("effect") not in EFFECTS:
                problems.append(f"{w2}: effect {x.get('effect')!r} not in {EFFECTS}")
            exposure.append({"company": text(x.get("company"), 1, 40, f"{w2}.company"), "ticker": tk,
                             "effect": x.get("effect"), "why": text(x.get("why"), 5, 140, f"{w2}.why")})
        row["exposure"] = exposure
        ok_srcs = sources_for(fr.get("sources") or [], where)
        row["figures"] = figures_for(fr.get("figures") or [], ok_srcs, where, 4)
        prose_checks.append((where, "\n".join(row[k] for k in ("what_happened", "how_it_works", "whats_new", "limits", "unlocks", "investor_read")), ok_srcs))
        row["sources"] = [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_srcs]
        row["refs"] = [cite(u) for u in ok_srcs]
        frontier.append(row)

    # Consensus: optional, and only when the room overwhelmingly agrees for stated
    # reasons. The draft labels every sampled comment; this code does the counting.
    consensus = []
    raw_cons = draft.get("consensus") or []
    if not isinstance(raw_cons, list) or len(raw_cons) > 2:
        problems.append("consensus must be a list of 0-2 entries")
        raw_cons = []
    for n, c in enumerate(raw_cons):
        where = f"consensus[{n}]"
        sid = _as_int(c.get("hn_id"))
        s = stories.get(sid) if sid is not None else None
        sample = {cid: cm for cid, cm in comments.items() if cm["story_id"] == sid}
        if s is None or not sample:
            problems.append(f"{where}: hn_id {c.get('hn_id')!r} is not a thread with sampled comments")
            continue
        votes: dict[int, str] = {}
        for k, v in (c.get("votes") or {}).items():
            cid = _as_int(k)
            if cid not in sample:
                problems.append(f"{where}.votes: {k!r} is not a sampled comment of this thread")
            elif v not in VOTES:
                problems.append(f"{where}.votes[{k}]: {v!r} not in {VOTES}")
            else:
                votes[cid] = v
        unlabelled = sorted(set(sample) - set(votes))
        if unlabelled:
            problems.append(f"{where}: label every sampled comment of the thread; missing {', '.join(f'c{i}' for i in unlabelled)}")
        agree = sum(1 for v in votes.values() if v == "agree")
        disagree = sum(1 for v in votes.values() if v == "disagree")
        substantive = agree + disagree
        if substantive < CONSENSUS_MIN_SUBSTANTIVE:
            problems.append(f"{where}: only {substantive} substantive comments; a consensus needs >= {CONSENSUS_MIN_SUBSTANTIVE}. Drop it.")
        elif agree / substantive < CONSENSUS_MIN_SHARE:
            problems.append(f"{where}: {agree} of {substantive} substantive comments agree ({agree / substantive:.0%}); "
                            f"below the {CONSENSUS_MIN_SHARE:.0%} bar, so not a consensus. Drop it.")
        position = text(c.get("position"), 10, 200, f"{where}.position")
        reasoning = text(c.get("reasoning"), 10, 400, f"{where}.reasoning")
        quote = _check_quote(c.get("quote") or {}, comments, f"{where}.quote", problems)
        if quote and votes.get(quote["comment_id"]) != "agree":
            problems.append(f"{where}.quote: must come from a comment labelled agree in this thread")
        cite(s["hn_url"])
        if quote:
            cite(quote["url"])
        consensus.append({
            "hn_id": sid, "title": s["title"], "url": s["url"], "hn_url": s["hn_url"], "domain": s["domain"],
            "points": s["points"], "num_comments": s["num_comments"],
            "position": position, "reasoning": reasoning,
            "agree": agree, "disagree": disagree, "aside": len(votes) - substantive, "sample": len(sample),
            "share": round(agree / substantive, 3) if substantive else 0.0, "quote": quote,
        })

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

    essays = linked_list("essays", ("title", "gist"), 0, 6)
    # Research signals: early papers and posts, each with its result, what it does to
    # the economics if it holds, and the reason it might not.
    research = linked_list("research", ("title", "result", "signal", "caveat"), 0, 6)
    for n, r in enumerate(research):
        for f, lo, hi in (("result", 40, 500), ("signal", 30, 350), ("caveat", 10, 220)):
            text(r[f], lo, hi, f"research[{n}].{f}")
        if r["url"] in meta:
            prose_checks.append((f"research[{n}]", f"{r['result']}\n{r['signal']}", [r["url"]]))

    # Evals board: benchmark results that landed today. Scores are figures, so they
    # go through the same source check as every other number.
    evals = []
    raw_ev = need("evals", list)
    if len(raw_ev) > 10:
        problems.append(f"evals must have 0-10 entries (has {len(raw_ev)})")
    for n, e in enumerate(raw_ev):
        where = f"evals[{n}]"
        tk = e.get("ticker")
        if tk is not None and not (isinstance(tk, str) and TICKER.match(tk)):
            problems.append(f"{where}: ticker must be an uppercase symbol or null")
        if e.get("standing") not in EVAL_STANDINGS:
            problems.append(f"{where}: standing {e.get('standing')!r} not in {EVAL_STANDINGS}")
        ok_srcs = sources_for(e.get("sources") or [], where)
        prior = str(e.get("prior_best") or "").strip()
        if e.get("standing") in ("new_best", "matches", "trails") and not prior:
            problems.append(f"{where}: standing {e.get('standing')!r} needs prior_best (use first_result when there is none)")
        checked = figures_for([{"label": "Score", "value": e.get("score")}] + ([{"label": "Prior best", "value": prior}] if prior else []),
                              ok_srcs, where, 2)
        evals.append({
            "model": text(e.get("model"), 2, 60, f"{where}.model"), "lab": text(e.get("lab"), 2, 40, f"{where}.lab"), "ticker": tk,
            "benchmark": text(e.get("benchmark"), 2, 80, f"{where}.benchmark"),
            "score": checked[0]["value"], "prior_best": prior or None, "prior_holder": str(e.get("prior_holder") or "").strip() or None,
            "standing": e.get("standing"), "note": str(e.get("note") or "").strip()[:200],
            "sources": [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_srcs],
            "refs": [cite(u) for u in ok_srcs],
        })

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
        ok_ev = [u for k, u in enumerate(ev) if check_url(u, f"beneficiaries[{n}].evidence[{k}]")]
        beneficiaries.append({
            "company": str(b.get("company", "")).strip(), "ticker": ticker,
            "mechanism": b.get("mechanism"), "why": str(b.get("why", "")).strip(),
            "what_breaks_it": str(b.get("what_breaks_it", "")).strip(),
            "evidence": [{"url": u, "title": meta[u]["title"], "source": meta[u]["source"]} for u in ok_ev],
            "refs": [cite(u) for u in ok_ev],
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
        if not 2 <= len(vision) <= 4 or not all(isinstance(v, str) and v.strip() for v in vision):
            problems.append("future.vision must be 2-4 paragraphs")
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
        # Timeline: dated milestones from here to the horizon and past it, each with a confidence word.
        timeline = []
        raw_tl = fut.get("timeline") or []
        if not 3 <= len(raw_tl) <= 5:
            problems.append(f"future.timeline must have 3-5 milestones (has {len(raw_tl)})")
        for k, t in enumerate(raw_tl):
            if t.get("confidence") not in CONFIDENCE:
                problems.append(f"future.timeline[{k}]: confidence {t.get('confidence')!r} not in {CONFIDENCE}")
            timeline.append({"when": text(t.get("when"), 1, 20, f"future.timeline[{k}].when"),
                             "milestone": text(t.get("milestone"), 10, 220, f"future.timeline[{k}].milestone"),
                             "confidence": t.get("confidence")})
        # Watch list: observable indicators with thresholds that would confirm or kill the vision.
        watch = []
        raw_w = fut.get("watch") or []
        if not 2 <= len(raw_w) <= 4:
            problems.append(f"future.watch must have 2-4 indicators (has {len(raw_w)})")
        for k, w in enumerate(raw_w):
            watch.append({"indicator": text(w.get("indicator"), 5, 120, f"future.watch[{k}].indicator"),
                          "threshold": text(w.get("threshold"), 3, 120, f"future.watch[{k}].threshold"),
                          "why": text(w.get("why"), 10, 240, f"future.watch[{k}].why")})
        future = {
            "horizon": str(fut.get("horizon", "")).strip(), "vision": [v.strip() for v in vision if isinstance(v, str)],
            "assumptions": [a.strip() for a in assumptions if isinstance(a, str)], "signals": sig_out,
            "would_break_it": str(fut.get("would_break_it", "")).strip(),
            "timeline": timeline, "watch": watch,
        }

    if problems:
        raise DraftError(problems)

    if not any(d["kind"] == "business" for d in developments):
        warnings.append("no business-result development today; fine if true, but check the labs and river sections")
    if not beneficiaries:
        warnings.append("no beneficiaries named")

    # Prose numbers: figures are enforced above; numbers in running text are only
    # flagged, because some are legitimate background (a GPU's 24 GB) the sources
    # never state. Any checked figure value may be repeated in prose anywhere.
    figure_numbers = {x for row in developments + frontier + use_cases for g in row["figures"] for x in _numbers(g["value"])}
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
        "headline": headline,
        "dek": dek,
        "temperature": temperature,
        "mood": mood,
        "temperature_rationale": rationale,
        "the_read": the_read,
        "use_cases": use_cases,
        "frontier": frontier,
        "developments": developments,
        "consensus": consensus,
        "essays": essays,
        "evals": evals,
        "research": research,
        "future": future,
        "beneficiaries": beneficiaries,
        "sources": sources,
        "metrics": metrics,
        # Top 30 kept so the page can show the whole "front page" with AI rows marked.
        "hn_top": [
            {k: s[k] for k in ("id", "rank", "title", "url", "hn_url", "domain", "points", "num_comments", "ai_buckets")}
            for s in collected["hn"]["stories"][: metrics["hn"]["top_n"]]
        ],
    }
    return issue, warnings


KIND_LABELS = {"business": "Business results", "tech": "Technology", "customer": "Customers", "moat": "Moats"}


def to_markdown(issue: dict, artifact_url: str = "") -> str:
    """Plain-markdown rendering: the fallback delivery if the artifact can't be
    published, and handy for reading the issue in a terminal."""
    m = issue["metrics"]["hn"]
    refs = lambda ns: "".join(f"[{r}]" for r in ns)
    L = [f"# {issue['headline']}", "", f"*{issue['date']} · temperature {issue['temperature']}/100 · {issue['mood']}*", "",
         issue["dek"], "", f"_{issue['temperature_rationale']}_", ""]
    L += ["## The read", ""] + [p["text"] + " " + refs(p["refs"]) + "\n" for p in issue["the_read"]]
    if issue.get("use_cases"):
        L += ["## Now possible", ""]
        for u in issue["use_cases"]:
            L += [f"### {u['title']} [{USE_LABELS[u['status']]} · {u['domain']}]", "", f"{u['who']} · {u['capability']}", "",
                  u["scene"], "", f"Before: {u['before']}", "", f"After: {u['after']}", ""]
            if u["figures"]:
                L += ["; ".join(f"{g['label']}: {g['value']}" + (f" (= {g['derived']})" if g.get("derived") else "") for g in u["figures"]), ""]
            L += [f"Caveat: {u['caveat']}", "", "Sources: " + ", ".join(f"[{x['source']}]({x['url']})" for x in u["sources"]), ""]
    if issue.get("frontier"):
        L += ["## Frontier, explained", ""]
        for fr in issue["frontier"]:
            who = f" ({fr['org']}{', ' + fr['ticker'] if fr['ticker'] else ''})" if fr["org"] else ""
            L += [f"### {fr['title']}{who} [{fr['area']}]", ""]
            if fr["figures"]:
                L += ["; ".join(f"{g['label']}: {g['value']}" + (f" (= {g['derived']})" if g.get("derived") else "") for g in fr["figures"]), ""]
            for key, label in (("what_happened", "What happened"), ("how_it_works", "How it works"), ("whats_new", "What's new"),
                               ("limits", "Limits"), ("unlocks", "What it unlocks"), ("investor_read", "Investor read")):
                L += [f"{label}: {fr[key]}", ""]
            if fr["exposure"]:
                L += ["Exposure: " + "; ".join(f"{x['ticker'] or x['company']} {x['effect']} ({x['why']})" for x in fr["exposure"]), ""]
            L += ["Sources: " + ", ".join(f"[{x['source']}]({x['url']})" for x in fr["sources"]), ""]
    for kind in KINDS:
        rows = [d for d in issue["developments"] if d["kind"] == kind]
        if not rows:
            continue
        L += [f"## {KIND_LABELS[kind]}", ""]
        for d in rows:
            who = d["company"] + (f" ({d['ticker']})" if d["ticker"] else "") + ": " if d["company"] else ""
            figs = "; ".join(f"{f['label']} {f['value']}" + (f" ({f['derived']})" if f.get("derived") else "") for f in d["figures"])
            moat = f" [moat {d['direction']}]" if d.get("direction") else ""
            L += [f"- {who}{d['headline']}{moat}{' · ' + figs if figs else ''}. {d['so_what']} {refs(d['refs'])}"]
        L.append("")
    if issue["consensus"]:
        L += ["## Consensus on HN", ""]
        for c in issue["consensus"]:
            L += [f"- [{c['title']}]({c['hn_url']}): {c['position']} ({c['agree']} of {c['agree'] + c['disagree']} "
                  f"substantive comments agree.) {c['reasoning']}"]
            if c["quote"]:
                L += [f"  > {c['quote']['text']} ([{c['quote']['author']}]({c['quote']['url']}))"]
        L.append("")
    f = issue.get("future")
    if f:
        L += [f"## The future, from here: {f['horizon']}", ""] + [v + "\n" for v in f["vision"]]
        L += ["Assumptions:", ""] + [f"- {a}" for a in f["assumptions"]] + [""]
        L += ["Signals from today:", ""] + [f"- [{s['signal']}]({s['url']})" for s in f["signals"]] + [""]
        L += [f"What would break it: {f['would_break_it']}", ""]
        L += ["Timeline:", ""] + [f"- {t['when']}: {t['milestone']} ({t['confidence']})" for t in f.get("timeline", [])] + [""]
        L += ["What to watch:", ""] + [f"- {w['indicator']}: {w['threshold']}. {w['why']}" for w in f.get("watch", [])] + [""]
    if issue.get("beneficiaries"):
        L += ["## Who benefits disproportionately", ""]
        for b in issue["beneficiaries"]:
            ev = ", ".join(f"[{e['source']}]({e['url']})" for e in b["evidence"])
            L += [f"- {b['company']} ({b['ticker'] or 'private'}, {b['mechanism']}): {b['why']} Breaks if: {b['what_breaks_it']} Evidence: {ev}"]
        L.append("")
    if issue["evals"]:
        L += ["## Evals board", "", "| model | benchmark | score | prior best | standing |", "|---|---|---|---|---|"]
        for e in issue["evals"]:
            prior = " ".join(x for x in (e["prior_best"], f"({e['prior_holder']})" if e["prior_holder"] else None) if x) or "-"
            L += [f"| {e['model']} ({e['lab']}) | {e['benchmark']} | {e['score']} | {prior} | {e['standing']} {refs(e['refs'])} |"]
        L.append("")
    if issue["research"]:
        L += ["## Research signals", ""]
        for r in issue["research"]:
            L += [f"- [{r['title']}]({r['url']}): {r['result']} If it holds: {r['signal']} Caveat: {r['caveat']}"]
        L.append("")
    if issue["essays"]:
        L += ["## The essays", ""] + [f"- [{r['title']}]({r['url']}): {r['gist']}" for r in issue["essays"]] + [""]
    L += [f"AI share of HN's top {m['top_n']}: {m['ai_share_points']:.0%} of points, {m['ai_count']} of {m['top_n']} stories.", ""]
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
        "frontier": [fr["title"] for fr in issue.get("frontier") or []],
        "use_cases": [u["title"] for u in issue.get("use_cases") or []],
        # Developments per kind: what kind of day it was, for the archive.
        "developments": {k: sum(1 for d in issue.get("developments") or [] if d["kind"] == k) for k in KINDS},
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
    new_index = update_index(index, issue)
    (pub / "index.json").write_text(json.dumps(new_index, ensure_ascii=False, indent=1))
    (pub / "dispatch.md").write_text(to_markdown(issue, args.artifact_url))

    for w in warnings:
        print(f"warning: {w}")
    counts = ", ".join(f"{k} {v}" for k, v in index_entry(issue)["developments"].items())
    print(f"ok: {issue_path} ({issue_path.stat().st_size // 1024} KB), index rows {len(new_index['issues'])}")
    uses = {k: sum(u["status"] == k for u in issue["use_cases"]) for k in USE_STATUS}
    print(f"headline: {issue['headline']} | temp {issue['temperature']} | use cases {uses} | frontier {len(issue['frontier'])} | "
          f"developments: {counts} | consensus {len(issue['consensus'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
