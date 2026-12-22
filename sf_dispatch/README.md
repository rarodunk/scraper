# SF Dispatch

A short daily investor brief on bleeding-edge AI: the bottom line, the
companies helped and hurt, three to five ranked stories with the mechanism
and what it does to the money, and a short tail, capped at 1,000 words.
Figures are checked against the collected data. Built from lab and
chip-maker announcements, research and engineering blogs (Google Research,
Microsoft Research, BAIR, Ahead of AI, IEEE Spectrum, The Robot Report),
reported news (Techmeme, The Information, TechCrunch AI), AI analysts,
Hugging Face papers and Hacker News, and published as a private claude.ai
page with an archive.

Live page: https://claude.ai/artifact/6kAH6PMv2YfiHaWyTFYamR
Schedule: a Claude Code cloud scheduled task, daily at 4:44am Pacific. It wakes
the session that built this pipeline, which starts a nested session in the
`scraper` cloud environment; that session follows [RUNBOOK.md](RUNBOOK.md) and
reports back, and the parent checks the published issue.

## Pipeline

| step | who | file | output |
|---|---|---|---|
| collect | code | `collect.py` (+ `hn.py`, `feeds.py`, `classify.py`) | `out/collected.json`, `out/metrics.json`, `out/brief.md` |
| write | Claude | reads `brief.md` | `out/issue.draft.json` |
| finalize | code | `finalize.py` | `out/publish/index.json`, `out/publish/issues/<date>.json`, `out/publish/dispatch.md` |
| publish | Claude | artifact tools | patches `index.json` + one issue file into the artifact |

The page (`site/index.html`) is static and fetches `index.json` and the
selected `issues/<date>.json`; the daily run never touches it.

Feeds whose RSS carries almost no body (OpenAI, DeepMind, Google AI, Google
Research, the HF blog) get the first ~2,500 chars of each post fetched from
the post page itself (`article_chars` in `sources.py`, `article_text` in
`net.py`), so the primary source holds the mechanism and the numbers.

## What is measured

- AI share of HN attention: of the top 30 stories by points created in the
  trailing 24h, the share of points (headline number), stories and comments
  that go to AI-related stories. AI-relatedness is the regex classifier in
  `classify.py`; it is precision-biased and covers three buckets (ai,
  compute, autonomy).
- Consensus: for a thread Claude proposes, it labels every sampled comment
  (the 15 most-replied top-level comments on each of the 5 biggest AI
  threads) agree, disagree or aside; finalize counts and publishes the item
  only if at least 7 are substantive and at least 80% of those agree.
- Temperature: Claude's 0-100 judgment on the rubric in RUNBOOK.md, driven by
  the day's developments. It is the one soft number; its rationale is
  printed next to it.

## Sections (schema 7)

- Bottom line: two or three sourced sentences, shown on the billboard.
- Helped and hurt: companies rolled up by finalize from the stories'
  `exposure`. A company on both sides is shown as mixed, never netted off.
- Stories: 3-5, ranked by what matters to a portfolio, at least one from the
  frontier. Each has up to three figures, what happened and how it works, why
  it matters, when it could reach reported numbers, who it moves, and the catch.
- Scoreboard: 0-3 benchmark results, labelled best overall, beats one rival,
  or trails.
- In use: 1-2 real-life uses, in production or demonstrated.
- Early signals: 0-3 papers, each with its result and what it moves.
- Where this goes: one paragraph with a confidence word and what breaks it,
  plus 2-3 indicators to watch.
- Consensus: optional, one line, at 80% agreement or more.

Issues from schema 6 and earlier are longer; the page keeps their layout.

## Guarantees enforced by `finalize.py`

Every link must appear in `collected.json`, and HN comments are never
evidence. Every number in a figure or on the scoreboard must appear in the
text held for its cited sources, or be shown as arithmetic (`derived`) on
numbers that do (plus the unit conversions 4, 12, 52, 365 and 100); finalize
evaluates that arithmetic and rejects a value it does not produce. Numbers in
running text are checked against the same sources but only reported as
warnings. Consensus counts are computed from per-comment labels, never
asserted. An issue over 1,000 words is rejected. Source titles are filled from
data, and the Sources list is generated, never written by hand. Descriptive
claims are not machine-checked; the runbook has the writer reread them against
the brief before finalizing.

## Run by hand

```bash
python3 -m sf_dispatch.collect --out out            # add --index out/index.json for deltas
# write out/issue.draft.json per RUNBOOK.md
python3 -m sf_dispatch.finalize --run out
python3 -m unittest discover -s sf_dispatch/tests -t .
```

Standard library only (Python 3.11+). Adding a source means adding it to
`sources.py` and its exact host to the `scraper` environment's allowlist.
