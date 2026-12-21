"""Offline tests: classifier, feed parsing, window logic, and the finalize validator.

Run: python3 -m unittest discover -s sf_dispatch/tests -t .
"""

import copy
import datetime as dt
import unittest

from sf_dispatch import feeds
from sf_dispatch.classify import classify
from sf_dispatch.collect import feed_window_start, history_deltas
from sf_dispatch.feeds import parse_feed
from sf_dispatch.finalize import DraftError, build_issue, update_index
from sf_dispatch.hn import compute_hn_metrics
from sf_dispatch.net import article_text
from sf_dispatch.sources import FeedSource

UTC = dt.timezone.utc


class Classify(unittest.TestCase):
    def test_positive(self):
        self.assertIn("ai", classify("Claude 6 is out"))
        self.assertIn("ai", classify("Show HN: 107.9 tok/s on one RTX 3090"))
        self.assertIn("ai", classify("Muse Glimmer 1.5", "https://dev.meta.ai/models/x"))
        self.assertIn("ai", classify("Ask HN: How can one help improve open models?"))
        self.assertEqual(classify("Nvidia earnings beat"), ["compute"])
        self.assertEqual(classify("Waymo expands to SFO"), ["autonomy"])

    def test_negative(self):
        # Case-sensitive acronyms and excluded ambiguous words keep these out.
        for t in ("Hawaii vacation tips", "HTML tables are fine", "Robots.txt is dead",
                  "FBI agent testifies", "Cursor-based pagination in Postgres"):
            self.assertEqual(classify(t), [], t)


SRC = FeedSource("t", "Test", "https://example.com/feed", "writers", "test", max_items=5, max_chars=50)

RSS = b"""<?xml version="1.0"?><rss xmlns:content="http://purl.org/rss/1.0/modules/content/"
xmlns:dc="http://purl.org/dc/elements/1.1/"><channel>
<item><title>New LLM post</title><link>https://example.com/a</link><pubDate>Sat, 19 Dec 2026 10:41:04 -0500</pubDate>
<dc:creator>Ann</dc:creator><description>Dek here</description><content:encoded><![CDATA[<p>Body <b>text</b> that is long enough to get clipped somewhere along the way.</p>]]></content:encoded></item>
<item><title>No date</title><link>https://example.com/b</link></item>
</channel></rss>"""

ATOM = b"""  <?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom post</title><link rel="alternate" href="https://example.com/c"/>
<published>2026-12-18T21:31:00+00:00</published><updated>2026-12-19T09:00:00Z</updated>
<author><name>Bob</name></author><summary>Hello</summary></entry></feed>"""


class Feeds(unittest.TestCase):
    def test_rss(self):
        items = parse_feed(RSS, SRC)
        self.assertEqual(len(items), 1)  # undated item dropped
        i = items[0]
        self.assertEqual(i.published, "2026-12-19T15:41:04+00:00")
        self.assertEqual(i.author, "Ann")
        self.assertTrue(i.excerpt.startswith("Dek here\nBody text"))
        self.assertTrue(i.excerpt.endswith("…"))
        self.assertIn("ai", i.ai_buckets)

    def test_atom_prefers_published_and_tolerates_leading_whitespace(self):
        (i,) = parse_feed(ATOM, SRC)
        self.assertEqual(i.published, "2026-12-18T21:31:00+00:00")
        self.assertEqual(i.url, "https://example.com/c")

    def test_thin_feed_items_get_the_post_body(self):
        # A lab feed with a one-line dek: the kept item is filled from its page.
        src = FeedSource("t", "Test", "https://example.com/feed", "labs", "test", max_items=5, max_chars=50, article_chars=120)
        page = ("<article><p>" + "The method streams expert weights from host memory over PCIe as the router picks them. " * 3
                + "</p></article>").encode()
        orig = feeds.fetch_bytes
        feeds.fetch_bytes = lambda url, **kw: ATOM if url == src.url else page
        try:
            (i,) = feeds.collect_feed(src, dt.datetime(2026, 12, 18, tzinfo=UTC))
        finally:
            feeds.fetch_bytes = orig
        self.assertEqual(i.excerpt_from, "article")
        self.assertTrue(i.excerpt.startswith("The method streams") and len(i.excerpt) <= 121)

    def test_failed_article_fetch_keeps_feed_text(self):
        src = FeedSource("t", "Test", "https://example.com/feed", "labs", "test", article_chars=500)

        def fetch(url, **kw):
            if url == src.url:
                return ATOM
            raise feeds.FetchError("HTTP 403")
        orig = feeds.fetch_bytes
        feeds.fetch_bytes = fetch
        try:
            (i,) = feeds.collect_feed(src, dt.datetime(2026, 12, 18, tzinfo=UTC))
        finally:
            feeds.fetch_bytes = orig
        self.assertEqual((i.excerpt, i.excerpt_from), ("Hello", "feed"))


class Fetch(unittest.TestCase):
    def test_unrequested_gzip_body_is_decompressed(self):
        import gzip, urllib.request
        from sf_dispatch import net

        class Resp:  # what urllib hands back when a CDN gzips without being asked
            def __init__(self, body, enc):
                self.body, self.headers = body, {"Content-Encoding": enc} if enc else {}
            def read(self):
                return self.body
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        orig = urllib.request.urlopen
        try:
            for enc in ("gzip", None):  # with the header, and with only the magic bytes
                urllib.request.urlopen = lambda req, timeout=None: Resp(gzip.compress(b"<rss/>"), enc)
                self.assertEqual(net.fetch_bytes("https://example.com/feed"), b"<rss/>")
        finally:
            urllib.request.urlopen = orig


class Article(unittest.TestCase):
    def test_keeps_article_prose_and_lists_drops_chrome(self):
        html = ('<nav><p>Research. Products. Business. Developers. Company. Foundation. Log in to try it, then explore.</p></nav>'
                '<p>Outside the article: a sidebar teaser that is long enough to pass the length floor easily.</p>'
                '<article><p>We trained the model on 7,227 hours of human and robot video\u2060(opens in a new window), mapping hands and grippers to keypoints.</p>'
                '<ul><li><p>Result one: the policy completes 98% of the parts-sequencing task inside a live plant.</p></li>'
                '<li>Result two is plain list text without a nested paragraph, long enough to keep, with a period.</li></ul>'
                '<p>Posted December 19, 2026</p></article>')
        out = article_text(html, 2000).split("\n")
        self.assertEqual(len(out), 3)  # nav, sidebar and the dateline are gone
        self.assertEqual(out[0], "We trained the model on 7,227 hours of human and robot video, mapping hands and grippers to keypoints.")
        self.assertTrue(out[1].startswith("Result one") and out[2].startswith("Result two"))


class Windows(unittest.TestCase):
    now = dt.datetime(2026, 12, 20, 12, 45, tzinfo=UTC)  # 4:45am PT on Dec 20

    def test_first_run(self):
        self.assertEqual(feed_window_start({"issues": []}, self.now), self.now - dt.timedelta(hours=26))

    def test_continues_from_last_run(self):
        last = "2026-12-19T12:47:00+00:00"
        idx = {"issues": [{"date": "2026-12-19", "generated_at": last}]}
        self.assertEqual(feed_window_start(idx, self.now), dt.datetime.fromisoformat(last))

    def test_clamps_after_missed_runs(self):
        idx = {"issues": [{"date": "2026-12-10", "generated_at": "2026-12-10T12:00:00+00:00"}]}
        self.assertEqual(feed_window_start(idx, self.now), self.now - dt.timedelta(hours=72))

    def test_same_day_rerun_reuses_window(self):
        idx = {"issues": [{"date": "2026-12-20", "generated_at": "2026-12-20T12:40:00+00:00",
                           "feeds_since": "2026-12-19T12:47:00+00:00"}]}
        self.assertEqual(feed_window_start(idx, self.now), dt.datetime(2026, 12, 19, 12, 47, tzinfo=UTC))

    def test_same_day_rerun_reports_replaced_temperature(self):
        idx = {"issues": [{"date": "2026-12-20", "temperature": 66}, {"date": "2026-12-19", "temperature": 70, "ai_share_points": 0.4}]}
        d = history_deltas(idx, "2026-12-20", {"ai_share_points": 0.45})
        self.assertEqual((d["replacing_temperature"], d["prior_issues"], d["prev_temperature"]), (66, 1, 70))

    def test_deltas(self):
        idx = {"issues": [{"date": "2026-12-19", "ai_share_points": 0.40, "temperature": 74},
                          {"date": "2026-12-18", "ai_share_points": 0.30}]}
        d = history_deltas(idx, "2026-12-20", {"ai_share_points": 0.45})
        self.assertEqual(d["ai_share_points_change_pp"], 5.0)
        self.assertEqual(d["ai_share_points_7issue_avg"], 0.35)


def _story(i, pts, ai):
    return {"id": i, "rank": i, "title": f"s{i}", "url": f"https://x.com/{i}", "hn_url": f"https://news.ycombinator.com/item?id={i}",
            "domain": "x.com", "points": pts, "num_comments": pts // 2, "ai_buckets": ["ai"] if ai else []}


class Metrics(unittest.TestCase):
    def test_points_share(self):
        m = compute_hn_metrics([_story(1, 300, True), _story(2, 100, False)])
        self.assertEqual(m["ai_share_points"], 0.75)
        self.assertEqual(m["ai_share_count"], 0.5)


def _comment(i, text, replies=1):
    return {"id": i, "story_id": 1, "author": f"u{i}", "replies": replies, "text": text,
            "url": f"https://news.ycombinator.com/item?id={i}"}


STORY1 = {**_story(1, 300, True), "text": "We get 107.9 tok/s by streaming expert weights from host RAM."}

COLLECTED = {
    "hn": {
        "stories": [STORY1, _story(2, 100, False)],
        "threads": [{"story_id": 1, "comments": [
            _comment(11, "Open weights are taking off.\nVRAM is the limit.", 9),
            _comment(12, "Agreed, local inference is good enough for most coding work now."),
            _comment(13, "Same here: the 3090 box paid for itself in two months."),
            _comment(14, "Yes, and the quantization gains compound."),
            _comment(15, "This is all hype and it will crash."),
            _comment(16, "lol"),
            _comment(17, "Running a 30B model locally covers 90% of what I used the API for."),
            _comment(18, "Our team moved most completions to a local box last month."),
            _comment(19, "What GPU are you using?"),
        ]}],
    },
    "feeds": [{"url": "https://blog.example/p", "title": "Acme AI ARR hits $4.47B", "source_name": "Blog",
               "published": "2026-12-19T10:00:00+00:00", "excerpt": "Acme now serves 1,200 enterprise customers, up 3x."}],
    "papers": [],
}
METRICS = {"date": "2026-12-19", "generated_at": "2026-12-19T12:45:00+00:00", "feeds_since": "2026-12-18T10:45:00+00:00",
           "source_health": [{"source": "Test", "id": "t", "ok": True, "items": 1}],
           "hn": compute_hn_metrics(COLLECTED["hn"]["stories"]), "feeds": {"writers_posts": 1}}
DRAFT = {
    "date": "2026-12-19", "headline": "Open weights have a day", "dek": "Short dek.", "temperature": 60,
    "mood": "Builder optimism", "temperature_rationale": "Because.",
    "the_read": [{"text": "One.", "sources": ["https://news.ycombinator.com/item?id=1"]},
                 {"text": "Two.", "sources": ["https://blog.example/p"]}],
    "developments": [
        {"kind": "business", "company": "Acme", "ticker": None, "headline": "Acme's AI ARR reaches $4.47B",
         "figures": [{"label": "AI ARR", "value": "$4.47B"}, {"label": "Enterprise customers", "value": "1,200"}],
         "so_what": "Revenue, not pilots.", "sources": ["https://blog.example/p"]},
        {"kind": "tech", "headline": "A launch worth reading about", "so_what": "New capability.",
         "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}],
         "sources": ["https://x.com/1", "https://news.ycombinator.com/item?id=1"]},
        {"kind": "moat", "company": "Acme", "ticker": None, "direction": "widening",
         "headline": "Acme's revenue per customer implies lock-in",
         "figures": [{"label": "ARR per customer", "value": "~$3.7M", "derived": "4.47B / 1,200"}],
         "so_what": "Big contracts are sticky.", "sources": ["https://blog.example/p"]},
    ],
    "use_cases": [
        {"title": "Acme's enterprise customers run their back office on its agents", "status": "deployed", "domain": "work",
         "who": "Acme's enterprise customers", "capability": "Acme agents",
         "scene": "A finance team hands month-end reconciliation to Acme's agent: it pulls the ledger, matches every "
                  "payment to an invoice and leaves only the exceptions for a person to clear before lunch.",
         "before": "Reconciliation took the team most of the first week of the month.",
         "after": "Acme now serves 1,200 enterprise customers on this, up 3x.",
         "figures": [{"label": "Enterprise customers", "value": "1,200"}, {"label": "Growth", "value": "3x"}],
         "caveat": "Vendor-reported; no customer-side time savings are published.", "sources": ["https://blog.example/p"]},
        {"title": "A developer runs a 95B model on one gaming card at home", "status": "demo", "domain": "code",
         "who": "A Show HN builder", "capability": "Expert streaming from host RAM",
         "scene": "On a single consumer card, the builder streams expert weights from host RAM as the router picks them "
                  "and gets interactive speed from a model that would not fit in VRAM, with no cloud bill.",
         "before": "A model this size needed a multi-GPU workstation or an API.",
         "after": "107.9 tok/s on one card.", "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}],
         "caveat": "One builder's benchmark on short prompts.", "sources": ["https://x.com/1"]},
        {"title": "Private coding assistants that never leave the laptop", "status": "enabled", "domain": "code",
         "who": "Any team with an unreleased codebase", "capability": "Local open-weight inference",
         "scene": "A team keeps its coding model on the machine under the desk, so the unreleased product's code never "
                  "touches a third-party API while the assistant still answers at interactive speed.",
         "before": "Teams with strict data rules could not use hosted assistants.",
         "after": "The same assistance runs on hardware they own.",
         "caveat": "Nobody in today's sources has shown this at team scale yet.", "sources": ["https://x.com/1"]},
    ],
    "frontier": [{
        "title": "Streaming experts from host RAM makes 95B usable on one consumer GPU", "area": "models",
        "org": "Example Labs", "ticker": None,
        "what_happened": "A Show HN runs a 95B mixture-of-experts model on a single 24GB card.",
        "how_it_works": "Only the attention layers and the router stay resident in VRAM; expert weights are streamed "
                        "from host RAM over PCIe as the router selects them, with a cache of the hottest experts, so "
                        "the card holds a fraction of the parameters at any moment.",
        "whats_new": "Prior local runs of this class needed two or more cards or heavy quantization.",
        "limits": "Throughput depends on PCIe bandwidth and expert locality; batch serving is unproven.",
        "unlocks": "Frontier-adjacent models on hardware a solo developer already owns.",
        "investor_read": "If host-RAM streaming holds up at useful speeds, mid-tier inference moves off rented GPUs and "
                         "API pricing for that tier loses its floor; memory vendors gain, API margins thin.",
        "exposure": [{"company": "Micron", "ticker": "MU", "effect": "tailwind", "why": "System RAM becomes part of inference."},
                     {"company": "Example Labs", "ticker": None, "effect": "headwind", "why": "Mid-tier API pricing."}],
        "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}],
        "sources": ["https://x.com/1"],
    }],
    "consensus": [{
        "hn_id": 1, "position": "Local open models are good enough for daily coding.",
        "reasoning": "Commenters report payback in months on consumer GPUs.",
        "votes": {"c11": "agree", "c12": "agree", "13": "agree", "c14": "agree", "c15": "disagree", "c16": "aside",
                  "c17": "agree", "c18": "agree", "c19": "aside"},
        "quote": {"comment_id": "c13", "text": "the 3090 box paid for itself in two months"},
    }],
    "essays": [{"title": "Post", "gist": "Gist.", "url": "https://blog.example/p"}],
    "evals": [{"model": "Chonk 95B", "lab": "Example Labs", "ticker": None, "benchmark": "Decode speed, one consumer GPU",
               "score": "107.9 tok/s", "standing": "first_result", "sources": ["https://x.com/1"]}],
    "research": [{"title": "Streaming experts from host RAM", "url": "https://x.com/1",
                  "result": "Streams expert weights from host RAM as the router selects them and reaches 107.9 tok/s on one card.",
                  "signal": "If it generalises, serving cost for mid-tier models falls toward the price of system RAM.",
                  "caveat": "One builder's numbers on short prompts."}],
    "beneficiaries": [{"company": "Micron", "ticker": "MU", "mechanism": "scarce input", "why": "HBM is the bottleneck.",
                       "what_breaks_it": "HBM oversupply.", "evidence": ["https://blog.example/p"]},
                      {"company": "Example Labs", "ticker": None, "mechanism": "distribution", "why": "Private.",
                       "what_breaks_it": "x", "evidence": ["https://x.com/1"]}],
    "future": {"horizon": "Late 2028", "vision": ["Scene.", "Economics."], "assumptions": ["a", "b", "c"],
               "signals": [{"signal": "s1", "url": "https://x.com/1"}, {"signal": "s2", "url": "https://blog.example/p"}],
               "would_break_it": "A capex bust.",
               "timeline": [{"when": "2027", "milestone": "Local 100B-class models are a default dev setup", "confidence": "likely"},
                            {"when": "2028", "milestone": "Most coding tokens never leave the building", "confidence": "plausible"},
                            {"when": "2031", "milestone": "Inference spend shifts from API bills to capex", "confidence": "speculative"}],
               "watch": [{"indicator": "Used RTX 3090 prices", "threshold": "rise 30% in a quarter", "why": "Local demand outruns supply."},
                         {"indicator": "Open-weight lag to frontier", "threshold": "under 6 months on SWE-bench", "why": "Closed moat narrowing."}]},
}


class Finalize(unittest.TestCase):
    def _problems(self, mutate):
        d = copy.deepcopy(DRAFT)
        mutate(d)
        with self.assertRaises(DraftError) as cm:
            build_issue(d, COLLECTED, METRICS)
        return " | ".join(cm.exception.problems)

    def test_valid_draft_is_enriched_from_data(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        self.assertEqual(issue["schema"], 6)
        self.assertNotIn("city", issue)
        self.assertEqual([x["effect"] for x in issue["frontier"][0]["exposure"]], ["tailwind", "headwind"])
        self.assertEqual((issue["evals"][0]["score"], issue["evals"][0]["standing"]), ("107.9 tok/s", "first_result"))
        uc = issue["use_cases"]
        self.assertEqual([u["status"] for u in uc], ["deployed", "demo", "enabled"])
        self.assertEqual(uc[0]["sources"][0]["source"], "Blog")
        self.assertNotIn("builder_post", str(issue["sources"]["cited"]))
        fr = issue["frontier"][0]
        self.assertEqual((fr["area"], fr["sources"][0]["source"], fr["figures"][0]["value"]), ("models", "x.com", "107.9 tok/s"))
        self.assertEqual(issue["future"]["timeline"][2]["confidence"], "speculative")
        self.assertEqual(len(issue["future"]["watch"]), 2)
        dev = issue["developments"]
        self.assertEqual([d["rank"] for d in dev], [1, 2, 3])
        self.assertEqual(dev[0]["sources"][0]["source"], "Blog")  # from data, not draft
        self.assertEqual(dev[2]["direction"], "widening")
        self.assertEqual(dev[2]["figures"][0]["derived"], "4.47B / 1,200")
        self.assertNotIn("direction", dev[0])
        # Consensus counts are computed here, from the labels.
        c = issue["consensus"][0]
        self.assertEqual((c["agree"], c["disagree"], c["aside"], c["sample"], c["share"]), (6, 1, 2, 9, 0.857))
        self.assertEqual((c["title"], c["points"], c["quote"]["author"]), ("s1", 300, "u13"))
        self.assertEqual(issue["essays"][0]["source"], "Blog")
        # Sources: numbered in order of first citation, titles from data, no internal text field.
        cited = issue["sources"]["cited"]
        self.assertEqual(cited[0]["url"], "https://news.ycombinator.com/item?id=1")
        self.assertEqual(issue["the_read"][0]["refs"], [1])
        self.assertEqual(len({x["url"] for x in cited}), len(cited))
        self.assertTrue(all("text" not in x for x in cited))
        self.assertEqual(issue["beneficiaries"][1]["ticker"], None)
        self.assertEqual(issue["future"]["signals"][1]["ref"], issue["beneficiaries"][0]["refs"][0])
        row = update_index({"issues": []}, issue)["issues"][0]
        self.assertEqual(row["beneficiaries"], ["MU", "Example Labs"])
        self.assertEqual(row["developments"], {"business": 1, "tech": 1, "customer": 0, "moat": 1})
        self.assertEqual(row["frontier"], [fr["title"]])

    def test_hn_comments_are_not_evidence(self):
        def m(d):
            d["the_read"][1]["sources"] = ["https://news.ycombinator.com/item?id=11"]
            d["developments"][1]["sources"] = ["https://news.ycombinator.com/item?id=1"]
        p = self._problems(m)
        self.assertIn("the_read[1].sources[0]: HN comments are not evidence", p)
        self.assertIn("developments[1]: needs a primary or reported source", p)

    def test_figures_must_trace_to_sources(self):
        def m(d):
            d["developments"][0]["figures"][0]["value"] = "$9.9B"
            d["developments"][2]["figures"][0]["derived"] = "5B / 1,200"
        p = self._problems(m)
        self.assertIn("developments[0].figures[0]: ['9.9'] not found", p)
        self.assertIn("developments[2].figures[0]: ['5'] not found", p)

    def test_development_shape(self):
        def m(d):
            d["developments"][2]["direction"] = "sideways"
            d["developments"][1]["kind"] = "vibes"
            d["developments"][0]["ticker"] = "acme"
        p = self._problems(m)
        self.assertIn("developments[1]: kind 'vibes'", p)
        self.assertIn("developments[0]: ticker must be an uppercase symbol", p)
        self.assertIn("developments[2]: a moat development needs direction", p)
        self.assertIn("developments must have 3-12", self._problems(lambda d: d["developments"].pop()))

    def test_moat_needs_direction(self):
        p = self._problems(lambda d: d["developments"][2].pop("direction"))
        self.assertIn("developments[2]: a moat development needs direction", p)

    def test_consensus_below_bar_is_rejected(self):
        def m(d):
            d["consensus"][0]["votes"].update({"c12": "disagree", "c14": "disagree"})  # 4 agree, 3 disagree
        p = self._problems(m)
        self.assertIn("4 of 7 substantive comments agree (57%); below the 75% bar", p)

    def test_consensus_needs_every_label_and_enough_substance(self):
        def m(d):
            d["consensus"][0]["votes"] = {"c11": "agree", "c12": "agree", "c13": "agree", "c14": "aside"}
        p = self._problems(m)
        self.assertIn("missing c15, c16, c17, c18, c19", p)
        self.assertIn("only 3 substantive comments", p)

    def test_consensus_quote_must_agree_and_be_verbatim(self):
        p = self._problems(lambda d: d["consensus"][0].__setitem__("quote", {"comment_id": "c15", "text": "all hype and it will crash"}))
        self.assertIn("must come from a comment labelled agree", p)
        p = self._problems(lambda d: d["consensus"][0]["quote"].__setitem__("text", "the 3090 ... two months"))
        self.assertIn("not a verbatim excerpt", p)

    def test_derived_arithmetic_must_match_value(self):
        p = self._problems(lambda d: d["developments"][2]["figures"][0].__setitem__("value", "~$37M"))
        self.assertIn("derived evaluates to 3.725e+06", p)
        p = self._problems(lambda d: d["developments"][2]["figures"][0].__setitem__("derived", "4.47B / 1,200 + open('x')"))
        self.assertIn("derived must be arithmetic", p)

    def test_derived_may_use_unit_constants_but_no_other_unsourced_number(self):
        def use(expr, value):
            return lambda d: d["developments"][2]["figures"][0].update(value=value, derived=expr)
        d = copy.deepcopy(DRAFT)
        use("4.47B / 12", "~$373M")(d)  # monthly from annual: 12 needs no source
        issue, _ = build_issue(d, COLLECTED, METRICS)
        self.assertEqual(issue["developments"][2]["figures"][0]["derived"], "4.47B / 12")
        p = self._problems(use("4.47B / 7", "~$639M"))
        self.assertIn("['7'] not found", p)

    def test_source_number_words_back_digit_figures(self):
        c = copy.deepcopy(COLLECTED)
        c["feeds"][0]["excerpt"] += " Setup takes roughly five turns and runs twice as fast."
        d = copy.deepcopy(DRAFT)
        d["developments"][0]["figures"].append({"label": "Turns", "value": "~5"})
        d["developments"][2]["figures"].append({"label": "Speed", "value": "2x"})
        issue, _ = build_issue(d, c, METRICS)
        self.assertEqual(issue["developments"][0]["figures"][2]["value"], "~5")
        d["developments"][0]["figures"][2]["value"] = "~6"
        with self.assertRaises(DraftError) as cm:
            build_issue(d, c, METRICS)
        self.assertIn("['6'] not found", " | ".join(cm.exception.problems))

    def test_prose_numbers_are_flagged_not_rejected(self):
        # The fixture's frontier prose says 95B and a 24GB card; its source says neither.
        _, w = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        flagged = [x for x in w if "prose numbers" in x]
        self.assertEqual(len(flagged), 1)
        self.assertTrue(flagged[0].startswith("frontier[0]: prose numbers not in its cited sources: 24, 95."))
        # Figure values may be repeated anywhere; small counts and years are free; the rest is flagged.
        d = copy.deepcopy(DRAFT)
        d["the_read"][0]["text"] = "In 2026, 3 labs saw ~$3.7M per customer and 107.9 tok/s locally, and 61% agreed."
        _, w = build_issue(d, COLLECTED, METRICS)
        self.assertIn("the_read[0]: prose numbers not in its cited sources: 61. ", " ".join(w))

    def test_use_cases_must_be_mostly_real(self):
        def all_enabled(d):
            for u in d["use_cases"]:
                u["status"] = "enabled"
        p = self._problems(all_enabled)
        self.assertIn("at least 2 must be deployed or demo", p)
        self.assertIn("at most 2 may be enabled", p)
        p = self._problems(lambda d: d["use_cases"][0].update(status="rumoured", domain="vibes", scene="AI helps."))
        self.assertIn("status 'rumoured' not in", p)
        self.assertIn("domain 'vibes' not in", p)
        self.assertIn("use_cases[0].scene must be 120-700 chars", p)
        p = self._problems(lambda d: d.__setitem__("use_cases", d["use_cases"][:2]))
        self.assertIn("use_cases must have 3-6 entries", p)

    def test_show_hn_post_backs_a_demo_but_nothing_else(self):
        # Story 1's HN page carries the builder's post text: enough for a demo, not for a development.
        hn = "https://news.ycombinator.com/item?id=1"
        d = copy.deepcopy(DRAFT)
        d["use_cases"][1]["sources"] = [hn]
        issue, _ = build_issue(d, COLLECTED, METRICS)
        self.assertEqual(issue["use_cases"][1]["sources"][0]["source"], "Hacker News")
        p = self._problems(lambda d: d["use_cases"][0].update(status="deployed", sources=[hn], figures=[]))
        self.assertIn("use_cases[0]: needs a primary or reported source", p)
        p = self._problems(lambda d: d["developments"][1].__setitem__("sources", [hn]))
        self.assertIn("developments[1]: needs a primary or reported source", p)

    def test_hn_story_text_backs_figures_but_only_its_own(self):
        p = self._problems(lambda d: d["developments"][1].__setitem__("sources", ["https://x.com/2"]))
        self.assertIn("['107.9'] not found", p)

    def test_frontier_needs_mechanism_and_valid_area(self):
        def m(d):
            d["frontier"][0]["how_it_works"] = "It is faster."
            d["frontier"][0]["area"] = "vibes"
            d["frontier"][0]["sources"] = ["https://news.ycombinator.com/item?id=1"]
        p = self._problems(m)
        self.assertIn("frontier[0].how_it_works must be 160-1000 chars", p)
        self.assertIn("area 'vibes'", p)
        self.assertIn("frontier[0]: needs a primary or reported source", p)
        self.assertIn("frontier must have 1-4", self._problems(lambda d: d.__setitem__("frontier", [])))

    def test_investor_read_and_exposure(self):
        p = self._problems(lambda d: d["frontier"][0].update(investor_read="Good for Nvidia."))
        self.assertIn("frontier[0].investor_read must be 60-500 chars", p)
        p = self._problems(lambda d: d["frontier"][0]["exposure"][0].update(effect="bullish", ticker="mu"))
        self.assertIn("effect 'bullish' not in", p)
        self.assertIn("exposure[0]: ticker must be an uppercase symbol", p)

    def test_evals_scores_must_trace_and_name_a_prior(self):
        p = self._problems(lambda d: d["evals"][0].update(score="120 tok/s"))
        self.assertIn("evals[0].figures[0]: ['120'] not found", p)
        p = self._problems(lambda d: d["evals"][0].update(standing="new_best"))
        self.assertIn("needs prior_best", p)
        p = self._problems(lambda d: d["evals"][0].update(standing="new_best", prior_best="90 tok/s"))
        self.assertIn("evals[0].figures[1]: ['90'] not found", p)

    def test_research_signals_carry_result_signal_and_caveat(self):
        p = self._problems(lambda d: d["research"][0].pop("caveat"))
        self.assertIn("research[0]: missing caveat", p)
        d = copy.deepcopy(DRAFT)
        d["research"][0]["signal"] = "If it generalises, serving cost for this tier falls by 73% within a year."
        _, w = build_issue(d, COLLECTED, METRICS)
        self.assertIn("research[0]: prose numbers not in its cited sources: 73.", " ".join(w))

    def test_future_needs_timeline_and_watch(self):
        def m(d):
            d["future"]["timeline"] = d["future"]["timeline"][:2]
            d["future"]["timeline"][0]["confidence"] = "certain"
            d["future"]["watch"] = []
        p = self._problems(m)
        self.assertIn("future.timeline must have 3-5", p)
        self.assertIn("confidence 'certain'", p)
        self.assertIn("future.watch must have 2-4", p)

    def test_rejects_unsourced_paragraph_and_bad_beneficiary(self):
        def m(d):
            d["the_read"][0] = "plain string paragraph"
            d["beneficiaries"][0]["mechanism"] = "vibes"
            d["beneficiaries"][0]["evidence"] = ["https://made.up/"]
            d["beneficiaries"][1]["ticker"] = "mu"
        p = self._problems(m)
        self.assertIn("the_read[0]", p)
        self.assertIn("mechanism 'vibes'", p)
        self.assertIn("beneficiaries[0].evidence[0]: url not in collected data", p)
        self.assertIn("beneficiaries[1]: ticker", p)

    def test_rejects_thin_future(self):
        def m(d):
            d["future"]["assumptions"] = ["only one"]
            d["future"]["signals"] = [{"signal": "s", "url": "https://made.up/"}]
            del d["future"]["would_break_it"]
        p = self._problems(m)
        self.assertIn("future.assumptions", p)
        self.assertIn("future.signals must have 2-5", p)
        self.assertIn("future.signals[0]: url not in collected data", p)
        self.assertIn("would_break_it", p)

    def test_rejects_invented_url(self):
        p = self._problems(lambda d: d["essays"].__setitem__(0, {"title": "x", "gist": "y", "url": "https://made.up/"}))
        self.assertIn("url not in collected data", p)

    def test_index_same_day_replaces(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        idx = update_index({"issues": [{"date": "2026-12-19", "headline": "old"}, {"date": "2026-12-18", "headline": "y"}]}, issue)
        self.assertEqual([r["date"] for r in idx["issues"]], ["2026-12-19", "2026-12-18"])
        self.assertEqual(idx["issues"][0]["headline"], "Open weights have a day")


if __name__ == "__main__":
    unittest.main()
