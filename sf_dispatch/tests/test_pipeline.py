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
from sf_dispatch.finalize import WORD_CAP, DraftError, build_issue, to_markdown, update_index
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

    def test_previous_stories_reach_the_writer(self):
        new, legacy = {"date": "2026-12-19", "headline": "H", "stories": ["A", "B"]}, {"date": "2026-12-19", "headline": "H", "frontier": ["F"]}
        for row, want in ((new, ["H", "A", "B"]), (legacy, ["H", "F"])):
            self.assertEqual(history_deltas({"issues": [row]}, "2026-12-20", {"ai_share_points": 0.4})["prev_stories"], want)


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
BLOG, X1, HN1 = "https://blog.example/p", "https://x.com/1", "https://news.ycombinator.com/item?id=1"
DRAFT = {
    "date": "2026-12-19", "headline": "Open weights have a day", "temperature": 60, "mood": "Builder optimism",
    "temperature_rationale": "Strong revenue and one real serving trick.",
    "bottom_line": {"text": "Acme's AI revenue is real and contracted, while a serving trick puts mid-tier inference on hardware "
                            "people already own. Own the memory, question the mid-tier API.", "sources": [BLOG, X1]},
    "stories": [
        {"kind": "frontier", "headline": "Streaming experts from host RAM puts a large model on one consumer GPU",
         "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}],
         "what": "Only attention and the router stay in VRAM. Expert weights stream from host RAM over PCIe as the router "
                 "picks them, with a cache of the hottest experts, so the card holds a fraction of the 95B parameters.",
         "so_what": "If it holds for batched serving, mid-tier inference moves off rented GPUs and API pricing for that tier loses its floor.",
         "timing": "1-2 years",
         "exposure": [{"company": "Micron", "ticker": "MU", "effect": "tailwind", "why": "System RAM becomes part of inference."},
                      {"company": "Acme", "ticker": None, "effect": "headwind", "why": "Sells mid-tier API access."}],
         "caveat": "One builder's benchmark on short prompts.", "sources": [X1]},
        {"kind": "business", "headline": "Acme's AI ARR reaches $4.47B",
         "figures": [{"label": "AI ARR", "value": "$4.47B"}, {"label": "Enterprise customers", "value": "1,200"}],
         "what": "Acme reports the figure itself and says enterprise customers are up 3x from a year ago.",
         "so_what": "Growth is coming from contracted customers rather than pilots, which makes next year's number easier to underwrite.",
         "timing": "now", "exposure": [{"company": "Acme", "ticker": None, "effect": "tailwind", "why": "Contracted growth."}],
         "caveat": "Self-reported, with no margin given.", "sources": [BLOG]},
        {"kind": "moat", "headline": "Acme's revenue per customer implies lock-in",
         "figures": [{"label": "ARR per customer", "value": "~$3.7M", "derived": "4.47B / 1,200"}],
         "what": "Dividing reported ARR by reported customers gives a contract size that few software vendors reach.",
         "so_what": "Contracts this large are embedded in workflows, so switching costs should hold up even as model prices fall.",
         "timing": "quarters", "exposure": [{"company": "Micron", "ticker": "MU", "effect": "tailwind", "why": "Usage pulls memory."}],
         "caveat": "An average hides concentration.", "sources": [BLOG]},
    ],
    "scoreboard": [{"model": "Chonk 95B", "benchmark": "Decode speed, one consumer GPU", "score": "107.9 tok/s",
                    "versus": "107.9 tok/s", "versus_who": "Rival 4", "standing": "beats_rival", "sources": [X1]}],
    "in_use": [{"title": "A developer runs a frontier-class model on one gaming card", "status": "demo",
                "what": "The builder streams expert weights from host RAM and gets interactive speed at home with no cloud bill.",
                "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}], "caveat": "One machine, short prompts.", "sources": [X1]}],
    "early": [{"title": "Host-RAM expert streaming", "url": X1,
               "signal": "If it generalises, serving cost for mid-tier models falls toward the price of system RAM."}],
    "next": {"horizon": "Late 2028", "confidence": "plausible", "breaks_if": "Batch serving over PCIe never gets fast enough.",
             "text": "Most coding tokens never leave the building. Mid-tier models run on machines companies already own, API spend "
                     "concentrates at the frontier, and memory rather than compute sets the price of everyday inference."},
    "watch": [{"indicator": "Used RTX 3090 prices", "threshold": "up 30% in a quarter", "why": "Local demand is outrunning supply."},
              {"indicator": "Open-weight lag to the frontier", "threshold": "under 6 months", "why": "The closed moat is narrowing."}],
    "consensus": {"hn_id": 1, "position": "Local open models are good enough for daily coding, because the hardware pays back in months.",
                  "votes": {"c11": "agree", "c12": "agree", "13": "agree", "c14": "agree", "c15": "disagree", "c16": "aside",
                            "c17": "agree", "c18": "agree", "c19": "aside"}},
}


class Finalize(unittest.TestCase):
    def _problems(self, mutate, collected=COLLECTED):
        d = copy.deepcopy(DRAFT)
        mutate(d)
        with self.assertRaises(DraftError) as cm:
            build_issue(d, collected, METRICS)
        return " | ".join(cm.exception.problems)

    def test_valid_draft_is_enriched_from_data(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        self.assertEqual(issue["schema"], 7)
        self.assertEqual([st["rank"] for st in issue["stories"]], [1, 2, 3])
        self.assertEqual(issue["stories"][1]["sources"][0]["source"], "Blog")  # from data, not draft
        self.assertEqual(issue["stories"][2]["figures"][0]["derived"], "4.47B / 1,200")
        # Consensus counts are computed here, from the labels.
        self.assertEqual((issue["consensus"]["agree"], issue["consensus"]["substantive"], issue["consensus"]["title"]), (6, 7, "s1"))
        # Sources: numbered in order of first citation, titles from data, no internal fields.
        cited = issue["sources"]["cited"]
        self.assertEqual([c["url"] for c in cited], [BLOG, X1, HN1])
        self.assertEqual(issue["bottom_line"]["refs"], [1, 2])
        self.assertTrue(all("text" not in c and "builder_post" not in c for c in cited))
        md = to_markdown(issue)
        for part in ("Helped: MU", "Cuts both ways: Acme", "Why it matters:", "## Scoreboard", "## Where this goes: Late 2028 (plausible)"):
            self.assertIn(part, md)

    def test_moves_roll_up_from_stories(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        # Acme is hurt by story 1 and helped by story 2: shown as mixed, never netted off.
        self.assertEqual([(m["ticker"] or m["company"], m["net"], m["stories"]) for m in issue["moves"]],
                         [("MU", "tailwind", [1, 3]), ("Acme", "mixed", [1, 2])])
        row = update_index({"issues": []}, issue)["issues"][0]
        self.assertEqual((row["beneficiaries"], row["hurt"], len(row["stories"])), (["MU"], [], 3))

    def test_word_cap_rejects_a_long_issue_and_says_where(self):
        self.assertLess(build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)[0]["words"], WORD_CAP)
        def bloat(d):  # every field within its own limit, the issue as a whole over budget
            d["stories"] = [copy.deepcopy(d["stories"][k % 3]) for k in range(5)]
            for st in d["stories"]:
                st["what"], st["so_what"] = ("a b " * 119).strip(), ("a b " * 104).strip()
        p = self._problems(bloat)
        self.assertRegex(p, r"issue is \d+ words; the cap is 1000\. .*\(stories \d+, ")

    def test_story_shape(self):
        def m(d):
            d["stories"][0].update(what="It is faster than before, by a lot, and the builder says it works well at home.", timing="soon")
            d["stories"][1].update(kind="vibes", exposure=[])
            d["stories"][2]["exposure"][0].update(ticker="mu", effect="bullish")
        p = self._problems(m)
        self.assertIn("stories[0].what must be 160-480 chars", p)  # frontier has to explain the mechanism
        self.assertIn("stories[0]: timing 'soon' not in", p)
        self.assertIn("stories[1]: kind 'vibes' not in", p)
        self.assertIn("stories[1]: name 1-4 companies", p)
        self.assertIn("stories[2].exposure[0]: ticker must be an uppercase symbol", p)
        self.assertIn("effect 'bullish' not in", p)
        self.assertIn("stories must have 3-5 entries", self._problems(lambda d: d["stories"].pop()))
        self.assertIn("at least one must be kind 'frontier'", self._problems(lambda d: d["stories"][0].update(kind="business")))

    def test_hn_comments_are_not_evidence(self):
        def m(d):
            d["bottom_line"]["sources"] = ["https://news.ycombinator.com/item?id=11"]
            d["stories"][0]["sources"] = [HN1]
        p = self._problems(m)
        self.assertIn("bottom_line.sources[0]: HN comments are not evidence", p)
        self.assertIn("stories[0]: needs a primary or reported source", p)

    def test_rejects_invented_url(self):
        p = self._problems(lambda d: d["early"][0].update(url="https://made.up/"))
        self.assertIn("early[0].sources[0]: url not in collected data", p)

    def test_figures_must_trace_to_sources(self):
        def m(d):
            d["stories"][1]["figures"][0]["value"] = "$9.9B"
            d["stories"][2]["figures"][0]["derived"] = "5B / 1,200"
            d["scoreboard"][0]["versus"] = "90 tok/s"
        p = self._problems(m)
        self.assertIn("stories[1].figures[0]: ['9.9'] not found", p)
        self.assertIn("stories[2].figures[0]: ['5'] not found", p)
        self.assertIn("scoreboard[0].figures[1]: ['90'] not found", p)
        # A story's text backs only itself: story 2's page never mentions the speed.
        p = self._problems(lambda d: d["stories"][0].update(sources=["https://x.com/2"]))
        self.assertIn("['107.9'] not found", p)

    def test_scoreboard_standing_is_explicit(self):
        p = self._problems(lambda d: d["scoreboard"][0].update(standing="new_best"))
        self.assertIn("scoreboard[0]: standing 'new_best' not in ('best_overall', 'beats_rival', 'trails')", p)

    def test_derived_arithmetic_must_match_value(self):
        p = self._problems(lambda d: d["stories"][2]["figures"][0].update(value="~$37M"))
        self.assertIn("derived evaluates to 3.725e+06", p)
        p = self._problems(lambda d: d["stories"][2]["figures"][0].update(derived="4.47B / 1,200 + open('x')"))
        self.assertIn("derived must be arithmetic", p)

    def test_derived_may_use_unit_constants_but_no_other_unsourced_number(self):
        def use(expr, value):
            return lambda d: d["stories"][2]["figures"][0].update(value=value, derived=expr)
        d = copy.deepcopy(DRAFT)
        use("4.47B / 12", "~$373M")(d)  # monthly from annual: 12 needs no source
        issue, _ = build_issue(d, COLLECTED, METRICS)
        self.assertEqual(issue["stories"][2]["figures"][0]["derived"], "4.47B / 12")
        self.assertIn("['7'] not found", self._problems(use("4.47B / 7", "~$639M")))

    def test_source_number_words_back_digit_figures(self):
        c = copy.deepcopy(COLLECTED)
        c["feeds"][0]["excerpt"] += " Setup takes roughly five turns and runs twice as fast."
        d = copy.deepcopy(DRAFT)
        d["stories"][1]["figures"].append({"label": "Turns", "value": "~5"})
        d["stories"][2]["figures"].append({"label": "Speed", "value": "2x"})
        issue, _ = build_issue(d, c, METRICS)
        self.assertEqual(issue["stories"][1]["figures"][2]["value"], "~5")
        self.assertIn("['6'] not found", self._problems(lambda d: d["stories"][1]["figures"].append({"label": "Turns", "value": "~6"}), c))

    def test_prose_numbers_are_flagged_not_rejected(self):
        # The fixture's first story says 95B; its source does not.
        _, w = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        self.assertEqual([x.split(". ")[0] for x in w], ["stories[0]: prose numbers not in its cited sources: 95"])
        # Figure values may be repeated anywhere; small counts and years are free; the rest is flagged.
        d = copy.deepcopy(DRAFT)
        d["bottom_line"]["text"] = "In 2026, 3 labs saw ~$3.7M per customer and 107.9 tok/s locally, and 61% of them agreed on the reason."
        _, w = build_issue(d, COLLECTED, METRICS)
        self.assertIn("bottom_line: prose numbers not in its cited sources: 61. ", " ".join(w))

    def test_in_use_must_have_happened(self):
        p = self._problems(lambda d: d["in_use"][0].update(status="enabled"))
        self.assertIn("in_use[0]: status 'enabled' not in ('deployed', 'demo')", p)
        self.assertIn("in_use must have 1-2 entries", self._problems(lambda d: d.update(in_use=[])))

    def test_show_hn_post_backs_a_demo_but_nothing_else(self):
        # Story 1's HN page carries the builder's post text: enough for a demo, not for a deployment or a story.
        d = copy.deepcopy(DRAFT)
        d["in_use"][0]["sources"] = [HN1]
        issue, _ = build_issue(d, COLLECTED, METRICS)
        self.assertEqual(issue["in_use"][0]["sources"][0]["source"], "Hacker News")
        p = self._problems(lambda d: d["in_use"][0].update(status="deployed", sources=[HN1]))
        self.assertIn("in_use[0]: needs a primary or reported source", p)

    def test_outlook_needs_confidence_break_and_watch(self):
        def m(d):
            d["next"].update(confidence="certain", breaks_if="")
            d["watch"] = d["watch"][:1]
        p = self._problems(m)
        self.assertIn("next: confidence 'certain' not in", p)
        self.assertIn("next.breaks_if must be", p)
        self.assertIn("watch must have 2-3 entries", p)

    def test_consensus_is_optional_and_counted_here(self):
        d = copy.deepcopy(DRAFT)
        del d["consensus"]
        self.assertIsNone(build_issue(d, COLLECTED, METRICS)[0]["consensus"])
        p = self._problems(lambda d: d["consensus"]["votes"].update({"c12": "disagree"}))  # 5 agree, 2 disagree
        self.assertIn("5 of 7 substantive comments agree (71%); below the 80% bar", p)
        p = self._problems(lambda d: d["consensus"].update(votes={"c11": "agree", "c12": "agree", "c13": "agree", "c14": "aside"}))
        self.assertIn("missing c15, c16, c17, c18, c19", p)
        self.assertIn("only 3 substantive comments", p)

    def test_index_same_day_replaces(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        idx = update_index({"issues": [{"date": "2026-12-19", "headline": "old"}, {"date": "2026-12-18", "headline": "y"}]}, issue)
        self.assertEqual([r["date"] for r in idx["issues"]], ["2026-12-19", "2026-12-18"])
        self.assertEqual(idx["issues"][0]["headline"], "Open weights have a day")


if __name__ == "__main__":
    unittest.main()
