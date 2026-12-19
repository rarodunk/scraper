"""Offline tests: classifier, feed parsing, window logic, and the finalize validator.

Run: python3 -m unittest discover -s sf_dispatch/tests -t .
"""

import copy
import datetime as dt
import unittest

from sf_dispatch.classify import classify
from sf_dispatch.collect import feed_window_start, history_deltas
from sf_dispatch.feeds import parse_feed
from sf_dispatch.finalize import DraftError, build_issue, update_index
from sf_dispatch.hn import compute_hn_metrics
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


COLLECTED = {
    "hn": {
        "stories": [_story(1, 300, True), _story(2, 100, False)],
        "threads": [{"story_id": 1, "comments": [
            {"id": 11, "story_id": 1, "author": "ann", "replies": 9, "text": "Open weights are taking off.\nVRAM is the limit.",
             "url": "https://news.ycombinator.com/item?id=11"},
            {"id": 12, "story_id": 1, "author": "bob", "replies": 3, "text": "This is all hype and it will crash.",
             "url": "https://news.ycombinator.com/item?id=12"},
        ]}],
    },
    "feeds": [{"url": "https://blog.example/p", "title": "A post", "source_name": "Blog", "published": "2026-12-19T10:00:00+00:00"}],
    "papers": [],
}
METRICS = {"date": "2026-12-19", "generated_at": "2026-12-19T12:45:00+00:00", "feeds_since": "2026-12-18T10:45:00+00:00",
           "source_health": [{"source": "Test", "id": "t", "ok": True, "items": 1}],
           "hn": compute_hn_metrics(COLLECTED["hn"]["stories"]), "feeds": {"writers_posts": 1}}
DRAFT = {
    "date": "2026-12-19", "headline": "Open weights have a day", "dek": "Short dek.", "temperature": 60,
    "mood": "Builder optimism", "temperature_rationale": "Because.",
    "the_read": [{"text": "One.", "sources": ["https://news.ycombinator.com/item?id=1"]},
                 {"text": "Two.", "sources": ["https://blog.example/p", "https://news.ycombinator.com/item?id=11"]}],
    "threads": [
        {"hn_id": 1, "take": "Room is upbeat.", "quotes": [{"comment_id": "c11", "text": "Open weights are taking off. VRAM is the limit.", "stance": "booster"}]},
        {"hn_id": "2", "take": "Not AI but big.", "quotes": []},
    ],
    "shipped": [], "essays": [{"title": "Post", "gist": "Gist.", "url": "https://blog.example/p"}],
    "research": [], "city": [],
    "beneficiaries": [{"company": "Micron", "ticker": "MU", "mechanism": "scarce input", "why": "HBM is the bottleneck.",
                       "what_breaks_it": "HBM oversupply.", "evidence": ["https://blog.example/p"]},
                      {"company": "Example Labs", "ticker": None, "mechanism": "distribution", "why": "Private.",
                       "what_breaks_it": "x", "evidence": ["https://x.com/1"]}],
    "future": {"horizon": "Late 2028", "vision": ["Scene.", "Economics."], "assumptions": ["a", "b", "c"],
               "signals": [{"signal": "s1", "url": "https://x.com/1"}, {"signal": "s2", "url": "https://blog.example/p"}],
               "would_break_it": "A capex bust."},
    "quote_of_the_day": {"comment_id": 12, "text": "all hype and it will crash"},
    "stances": {"c11": "booster", "12": "skeptic"},
}


class Finalize(unittest.TestCase):
    def test_valid_draft_is_enriched_from_data(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        t = issue["threads"][0]
        self.assertEqual((t["title"], t["points"]), ("s1", 300))  # from data, not draft
        self.assertEqual(t["quotes"][0]["author"], "ann")
        self.assertEqual(issue["essays"][0]["source"], "Blog")
        self.assertEqual(issue["stance_shares"]["booster"], 0.5)
        # Sources: numbered in order of first citation, titles taken from data.
        cited = issue["sources"]["cited"]
        self.assertEqual(cited[0]["url"], "https://news.ycombinator.com/item?id=1")
        self.assertEqual(issue["the_read"][0]["refs"], [1])
        self.assertEqual(len({c["url"] for c in cited}), len(cited))
        self.assertEqual(issue["beneficiaries"][0]["evidence"][0]["source"], "Blog")
        self.assertEqual(issue["beneficiaries"][1]["ticker"], None)
        self.assertEqual(issue["future"]["signals"][1]["ref"], issue["beneficiaries"][0]["refs"][0])
        self.assertEqual(update_index({"issues": []}, issue)["issues"][0]["beneficiaries"], ["MU", "Example Labs"])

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

    def _problems(self, mutate):
        d = copy.deepcopy(DRAFT)
        mutate(d)
        with self.assertRaises(DraftError) as cm:
            build_issue(d, COLLECTED, METRICS)
        return " | ".join(cm.exception.problems)

    def test_rejects_invented_url(self):
        p = self._problems(lambda d: d["essays"].__setitem__(0, {"title": "x", "gist": "y", "url": "https://made.up/"}))
        self.assertIn("url not in collected data", p)

    def test_rejects_paraphrased_quote(self):
        p = self._problems(lambda d: d["threads"][0]["quotes"][0].__setitem__("text", "Open models are really taking off now."))
        self.assertIn("not a verbatim excerpt", p)

    def test_rejects_quote_spliced_across_gap(self):
        p = self._problems(lambda d: d["quote_of_the_day"].__setitem__("text", "This is all ... crash."))
        self.assertIn("not a verbatim excerpt", p)

    def test_rejects_unknown_story_and_low_stance_coverage(self):
        def m(d):
            d["threads"][1]["hn_id"] = 999
            d["stances"] = {"c11": "booster"}
        p = self._problems(m)
        self.assertIn("hn_id 999", p)
        self.assertIn("stances cover 50%", p)

    def test_rejects_quote_from_other_story(self):
        p = self._problems(lambda d: d["threads"][1]["quotes"].append({"comment_id": "c12", "text": "all hype and it will crash"}))
        self.assertIn("belongs to a different story", p)

    def test_index_same_day_replaces(self):
        issue, _ = build_issue(copy.deepcopy(DRAFT), COLLECTED, METRICS)
        idx = update_index({"issues": [{"date": "2026-12-19", "headline": "old"}, {"date": "2026-12-18", "headline": "y"}]}, issue)
        self.assertEqual([r["date"] for r in idx["issues"]], ["2026-12-19", "2026-12-18"])
        self.assertEqual(idx["issues"][0]["headline"], "Open weights have a day")


if __name__ == "__main__":
    unittest.main()
