# SF Dispatch

A daily morning read on the mood of AI acceleration in San Francisco, built
from Hacker News, Bay Area AI writers, tech headlines and local SF news, and
published as a private claude.ai page with an archive.

Live page: https://claude.ai/artifact/6kAH6PMv2YfiHaWyTFYamR
Schedule: a Claude Code cloud scheduled task, daily at 4:44am Pacific, in the
`scraper` cloud environment. It follows [RUNBOOK.md](RUNBOOK.md).

## Pipeline

| step | who | file | output |
|---|---|---|---|
| collect | code | `collect.py` (+ `hn.py`, `feeds.py`, `classify.py`) | `out/collected.json`, `out/metrics.json`, `out/brief.md` |
| write | Claude | reads `brief.md` | `out/issue.draft.json` |
| finalize | code | `finalize.py` | `out/publish/index.json`, `out/publish/issues/<date>.json`, `out/publish/dispatch.md` |
| publish | Claude | artifact tools | patches `index.json` + one issue file into the artifact |

The page (`site/index.html`) is static and fetches `index.json` and the
selected `issues/<date>.json`; the daily run never touches it.

## What is measured

- AI share of HN attention: of the top 30 stories by points created in the
  trailing 24h, the share of points (headline number), stories and comments
  that go to AI-related stories. AI-relatedness is the regex classifier in
  `classify.py`; it is precision-biased and covers three buckets (ai,
  compute, autonomy).
- How the room split: Claude labels each sampled comment (the most-replied
  top-level comments on the 8 biggest AI threads) as booster, builder,
  skeptic, alarmed or other; finalize computes the shares.
- Temperature: Claude's 0-100 judgment on the rubric in RUNBOOK.md,
  anchored to the numbers above. It is the one soft number; its rationale is
  printed next to it.

## Sections beyond the news

- The future, from here: a 1-3 year scenario for life in SF, built from the
  day's signals, with its assumptions, linked signals, and what would break it.
- Who benefits disproportionately: 3-5 companies (ticker, or null if private),
  each with a mechanism (scarce input, toll road, distribution, operating
  leverage, second-order demand, regulatory moat), evidence links from the
  day's data, and what breaks the thesis. The page tallies the most-named
  companies across the last 30 issues.
- Sources: every paragraph of the read carries numbered references, and each
  issue lists everything it cites plus every feed read that morning.

## Guarantees enforced by `finalize.py`

Every link must appear in `collected.json`; every quote must be a contiguous
verbatim excerpt of the cited comment; every paragraph of the read cites 1-5
sources and every beneficiary 1-3 evidence links; titles, points, comment
counts, authors and permalinks are filled from data rather than taken from
the draft; the Sources list is generated, never written by hand; at least
80% of sampled comments must carry a stance label.

## Run by hand

```bash
python3 -m sf_dispatch.collect --out out            # add --index out/index.json for deltas
# write out/issue.draft.json per RUNBOOK.md
python3 -m sf_dispatch.finalize --run out
python3 -m unittest discover -s sf_dispatch/tests -t .
```

Standard library only (Python 3.11+). Adding a source means adding it to
`sources.py` and its exact host to the `scraper` environment's allowlist.
