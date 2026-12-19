# SF Dispatch: daily runbook

This file is the instruction set for the scheduled cloud session that writes
each morning's issue. A human can follow it by hand too. Pipeline:

    collect (code) -> brief.md -> draft (Claude) -> finalize (code: validate + enrich) -> publish (artifact)

The code is deterministic and does all counting. Claude only reads and writes
prose, and finalize rejects any link or quote that does not trace back to
collected data.

Artifact (the reading surface): slug `2e846491-cb86-44b2-a65d-1843f8ac032c`,
link `https://claude.ai/artifact/6kAH6PMv2YfiHaWyTFYamR`, files:
`index.html` (static page, never touched by the daily run), `index.json`
(archive index), `issues/<YYYY-MM-DD>.json` (one per day).

## 1. Get the code

Work in the `rarodunk/scraper` checkout. The pipeline lives on branch
`claude/sleepy-turing-eesynb` until it is merged:

```bash
cd <checkout>   # usually /home/user/scraper
test -d sf_dispatch || { git fetch -q origin claude/sleepy-turing-eesynb && git checkout -q FETCH_HEAD; }
rm -rf out && mkdir -p out
```

If there is no checkout, attach `rarodunk/scraper` with add_repo and clone it.
The run needs only the Python 3.11+ standard library.

## 2. Pull the archive index from the live artifact

Artifact tools differ by session. A scheduled session usually has only the
built-in `Artifact` tool; an interactive one may have the `mcp__claude-artifacts__*`
tools. Use whichever exists, with the same arguments in spirit; the tool's own
description gives exact action names. Here: read `index.json` from the
artifact with the `paths` form (`Artifact` action `read` with `url` = the link
above and `paths: ["index.json"]`, or `mcp__claude-artifacts__read_file` with
`slug` and `paths`), which saves the file to disk unwrapped.
Copy the saved file to `out/index.json`. Do not retype the JSON by hand.
If the artifact has no `index.json` yet, skip this step: the run then counts
as a first issue.

## 3. Collect

```bash
python3 -m sf_dispatch.collect --out out --index out/index.json
```

It prints a one-line summary plus any failed sources. A failed blog is fine
(it is listed in source health on the page). If Hacker News fails, the run
stops: wait 2 minutes, retry once, and if it still fails end the session
with a short message saying so. Never write an issue from memory.

## 4. Read `out/brief.md` in full

The brief has: hard metrics, HN's top 30 by points over 24h with AI tags,
the long tail of AI stories, the most-replied top-level comments on the
biggest AI threads (ids like `c50961543`), every new post from the tracked
writers, the headline river, SF local news, Hugging Face's top papers, and
source health. Only allowed hosts are reachable, so do not try to open
the linked articles. Work from the brief.

## 5. Write `out/issue.draft.json`

### Who it's for and the voice

The reader runs a public-equities portfolio and wants to feel what it is
like to live in San Francisco, in the middle of the AI acceleration, every
morning: what people are building, what they argue about, what they fear,
what the city feels like. Write as a sharp SF local who works in AI, filing
a morning note to a friend who is fluent in tech and finance. Be concrete:
names, numbers, quotes. Wry is fine; hype is not.

Writing rules: no rhetorical flourishes ("It's not X, it's Y", "Here's the
thing", "The best part?"), no staccato fragments for drama, no clichéd
openers, no buzzwords, no exclamation marks, no emoji, no em-dashes for
effect. Natural cadence, present tense, each paragraph makes one point. If
the classifier mis-tagged something that matters, say so.

### Schema

```jsonc
{
  "date": "YYYY-MM-DD",                 // must equal the brief's date
  "headline": "8-90 chars",             // goes on the billboard; say what the day was about
  "dek": "one sentence, <= 240 chars",
  "temperature": 0-100,                 // see rubric
  "mood": "1-5 words",                  // e.g. "Open-weights pride", "Safety backlash", "Launch-day euphoria"
  "temperature_rationale": "1-2 sentences citing the hard metrics and >= 1 specific thread",
  "the_read": [                         // 2-5 paragraphs: the vibe, synthesized across HN, writers, river and city
    {"text": "one paragraph", "sources": ["url", "url"]}   // 1-5 urls from the brief backing THIS paragraph's claims
  ],
  "threads": [                          // 2-6 HN threads, biggest vibe first
    {"hn_id": 50960304,
     "take": "2-3 sentences: what the room thinks and where it splits",
     "quotes": [{"comment_id": "c50961543", "text": "verbatim excerpt, <= 320 chars", "stance": "alarmed"}]}  // 1-3 quotes
  ],
  "shipped": [{"what": "...", "why": "one line", "url": "..."}],          // 0-8 launches, releases, rounds
  "essays":  [{"title": "...", "gist": "1-2 sentences", "url": "..."}],   // 0-8 posts from the writers
  "research":[{"title": "...", "gist": "one line", "url": "..."}],        // 0-4 HF papers
  "city":    [{"title": "...", "gist": "one line", "url": "..."}],        // 0-4 SF Standard items
  "future": {                           // see "The future, from here"
    "horizon": "Late 2028",             // 1-3 years out
    "vision": ["scene paragraph", "economics paragraph"],      // 2-3 paragraphs
    "assumptions": ["...", "...", "..."],                      // 3-5 explicit assumptions the vision depends on
    "signals": [{"signal": "short label", "url": "..."}],      // 2-5 items from today that point this way
    "would_break_it": "1-2 sentences: what would make this wrong"
  },
  "beneficiaries": [                    // 0-6, usually 3-5; see "Who benefits disproportionately"
    {"company": "Micron", "ticker": "MU",                      // ticker null for private companies
     "mechanism": "scarce input",       // scarce input | toll road | distribution | operating leverage | second-order demand | regulatory moat
     "why": "1-2 sentences: why it captures MORE than its share of the value",
     "what_breaks_it": "one sentence",
     "evidence": ["url"]}               // 1-3 urls from today's brief
  ],
  "quote_of_the_day": {"comment_id": "c...", "text": "verbatim excerpt"},
  "stances": {"c50961543": "alarmed", "...": "..."}   // label EVERY comment id in the brief (>= 80% required)
}
```

Rules that finalize enforces:
- Every `url` must be copied exactly from the brief (story url, HN url,
  comment url, feed item url, or paper url).
- Quote `text` must be a contiguous verbatim excerpt of that comment. You
  may cut the start or end, never the middle. No paraphrase, no fixing typos.
- `hn_id` must be a story id from the brief. Titles, points and comment
  counts are filled in from data; don't bother writing them.
- Every paragraph of `the_read` cites 1-5 sources: the urls whose facts it
  uses. They render as numbered references, and finalize builds the issue's
  Sources section from every url cited anywhere, with titles from the data.
- Tickers are uppercase symbols (MU, BRK.B, 2330.TW); use null for a private
  company.

### The future, from here

A postcard from 1-3 years out: what living and working in San Francisco
looks like if today's signals compound. The reader wants to feel the future,
so the first paragraph is a concrete scene in present tense (a morning in
SoMa, a startup's standup, a commute, a hospital, a classroom), specific
enough to picture, with the technology in the background the way phones are
now. The second paragraph is the economics: what got cheap, what got scarce,
who captures the value and who doesn't, which ties to the beneficiaries. A
third paragraph is optional. Extrapolate from today's items, not from
generic futurism: each signal must be a url from the brief, and the vision
must change when the news changes. Keep it plausible rather than utopian or
doomer, put every load-bearing assumption in `assumptions`, and make
`would_break_it` something observable (a capex pullback, a failed scaling
result, a court ruling), not "if AI stops improving".

### Who benefits disproportionately

The companies positioned to capture more than their share of the value
implied by today's news. Disproportionate means the company's gain is large
relative to its size or its contribution, through one mechanism:

- `scarce input`: owns a bottleneck the buildout needs (HBM, advanced packaging, power, transformers)
- `toll road`: every unit of AI activity pays it (clouds, payment rails, app stores)
- `distribution`: already owns the customer and can bolt AI on (incumbent software, devices)
- `operating leverage`: fixed-cost base where AI raises output much faster than cost
- `second-order demand`: wins from AI's side effects (cybersecurity after AI-driven attacks, grid equipment, insurance pricing)
- `regulatory moat`: rules or restrictions that entrench it

Each entry needs at least one evidence url from today's brief: that is why
the company is on today's list. The `why` may draw on general industry
knowledge, stated plainly. Prefer listed companies with tickers; private
labs and startups are fine with `ticker: null`. Give `what_breaks_it` real
teeth. Trace the money: the evidence should show spend reaching this
company, not just its category (people running models on used GPUs shows
local-inference demand, but secondhand cards pay Nvidia nothing; say so if
the link is indirect). When the evidence comes from the company itself, such
as a vendor's own threat statistics, say that in `why`. No price targets, valuation calls or buy/sell language: these are
observations about who the news favours, not recommendations. On a day with
nothing real, leave the list empty rather than stretch.

### Stance labels (attitude toward AI acceleration itself)

- `booster`: wants more and faster AI, impressed by progress, or objects to restrictions on capability or access
- `builder`: hands-on and practical: using, benchmarking, comparing, running it locally; little ideology
- `skeptic`: doubts AI is as capable or valuable as claimed; hype, bubble, quality complaints
- `alarmed`: wants AI slowed or constrained: safety, power concentration, jobs, copyright, harm to kids
- `other`: jokes, meta, off-topic, unclear

### Temperature rubric

How hot is the acceleration vibe in SF today? Anchor on the hard metrics,
then adjust for what the threads and writers are actually saying.

- 0-20 winter: AI barely registers; little shipping; the conversation is elsewhere
- 20-40 cool: incremental releases, business as usual, some fatigue
- 40-60 normal 2026 day: steady shipping, mixed takes, AI is roughly a third of HN attention
- 60-80 hot: a major release, policy fight or lab drama dominates; strong feelings in both directions
- 80-100 singularity-adjacent: a frontier jump or paradigm moment and the whole city talks about one thing

The brief shows the previous issue's temperature. Move more than 15 points
day over day only when the evidence clearly supports it, and say why.

## 6. Finalize

```bash
python3 -m sf_dispatch.finalize --run out --artifact-url "https://claude.ai/artifact/6kAH6PMv2YfiHaWyTFYamR"
```

If it prints `DRAFT REJECTED`, fix every listed problem in the draft and
rerun. Do not edit collected.json or metrics.json to make it pass. On
success it writes `out/publish/index.json`, `out/publish/issues/<date>.json`
and `out/publish/dispatch.md`.

## 7. Publish

Use the built-in `Artifact` tool's equivalents if the MCP tools below are absent
(see step 2). The sequence is the same either way:

1. List the artifact's files (`list_files`; required before republishing).
2. Get the artifact (`get_artifact`) for its live `version` and `read` mode.
3. Publish files (`publish_files`) with `slug`, `base_version` = that version,
   `shared_live` = the `read` value if it is users, org or public (omit when owner),
   `label` = the date, default patch mode, and exactly two files (absolute paths):
   - `{"as": "index.json", "path": "<abs>/out/publish/index.json"}`
   - `{"as": "issues/<date>.json", "path": "<abs>/out/publish/issues/<date>.json"}`

Never publish or edit `index.html` from the daily run. On a version conflict,
re-read with get_artifact and retry once.

## 8. Final message

End with a short message: the headline, `temperature/100 · mood`, three or four
sentences of the read, and the artifact link. If publishing failed, say so
in one line and paste the full contents of `out/publish/dispatch.md` instead,
so the issue still reaches the reader. Do not commit or push anything.
