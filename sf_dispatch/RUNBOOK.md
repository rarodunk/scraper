# SF Dispatch: daily runbook

This file is the instruction set for the scheduled cloud session that writes
each morning's issue. A human can follow it by hand too. Pipeline:

    collect (code) -> brief.md -> draft (Claude) -> finalize (code: validate + enrich) -> publish (artifact)

The code is deterministic and does all counting. Claude only reads and writes
prose, and finalize rejects any link or figure that does not trace back to
collected data, any use of an HN comment as evidence, and any issue over its
word cap.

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

The brief is ordered by priority: hard metrics, then primary announcements
from the labs and chip makers, frontier research and engineering posts
(Google Research, Microsoft Research, BAIR, Ahead of AI, IEEE Spectrum, The
Robot Report), the reported-news river (Techmeme, The Information,
TechCrunch AI), the writers and analysts, Hugging Face's top 12 papers with
their abstracts, HN's top 30 stories (a discovery list), the text of
Show/Ask HN posts on AI stories (the builder's own technical account; a
Show HN that only links to a repo has no text), HN
comment samples (for consensus detection only), and source health. If the
brief says this run replaces today's earlier issue, write the full issue
again from this brief; finalize replaces the old one. Only allowed hosts are reachable, so do not try to open the linked articles. Work
from the brief.

## 5. Write `out/issue.draft.json`

### Who it's for

The reader runs a public-equities portfolio and gives this five minutes.
They want the few things that happened at the bleeding edge of AI since the
last issue that should change what they own, what they model, or what they
ask management, read by someone who understands the machine. They know the
technology and the finance; define nothing. They have no interest in San
Francisco, HN arguments, or news about news.

The issue is a brief: aim for 800 words, and finalize rejects anything over
1,000. Leaving things out is the job. If two items make the same point, keep
the stronger one. A fact appears once: a story is not retold in the
scoreboard, in use, or early signals.

### Picking the stories

Read the whole brief, list every candidate, then keep three to five, ranked.
Three strong ones beat five. Test each candidate:

1. Does it change a number someone models (revenue, margin, unit cost,
   share, capacity, capex) or the odds on a thesis? If you cannot name the
   line item and the direction, drop it.
2. Is it new since the last issue, and early? Prefer a result few investors
   have read yet with a real cost or share implication over a launch
   everyone has covered. A repeat of yesterday's story needs a new fact.
3. Is the evidence good enough to act on? A paper on one benchmark or a
   one-line summary of a claim ranks below a reported number, however
   striking. If the brief holds only a headline and a teaser, it can still
   be a story, but the catch has to say so and it should rarely lead.
4. How much value is at stake, and how soon? A move across the chip
   complex outranks a robotics benchmark that is years from revenue.

Rank by what matters most to the portfolio, not by how novel it is. At
least one story must be `frontier`, with its mechanism explained. A day
dominated by policy or prices should lead with that.

Write as someone from a frontier lab's research side filing a morning note
to an investor: names, mechanisms, numbers, and what it does to the P&L.
Plain declarative sentences, present tense. No rhetorical flourishes ("It's
not X, it's Y", "Here's the thing"), no staccato fragments, no buzzwords, no
exclamation marks, no emoji, no em-dashes for effect.

### Schema

```jsonc
{
  "date": "YYYY-MM-DD",                 // must equal the brief's date
  "headline": "8-90 chars",             // the story that matters most to the portfolio
  "bottom_line": {                      // what changed today for someone with AI exposure, and which assumption it moves
    "text": "80-480 chars",             // 2-3 sentences; a view, not a table of contents
    "sources": ["url"]},                // 1-4
  "temperature": 0-100,                 // see rubric
  "mood": "1-5 words",
  "temperature_rationale": "10-200 chars",
  "stories": [                          // 3-5, ranked
    {"kind": "frontier",                // frontier | business | moat | policy
     "headline": "10-110 chars, factual, with the number if there is one",
     "figures": [                       // 0-3; label <= 40 chars, value <= 24
       {"label": "Cost vs 32-agent teams", "value": "-43%"},
       {"label": "ARR per customer", "value": "~$3.7M", "derived": "4.47B / 1,200"}],
     "what": "60-480 chars: what happened and, for frontier (160 minimum), how it works",
     "so_what": "80-420 chars: the line item, the direction, the mechanism, and who captures it",
     "timing": "quarters",              // when it could reach reported numbers: now | quarters | 1-2 years | 3+ years
     "exposure": [                      // 1-4 companies, most affected first
       {"company": "Micron", "ticker": "MU", "effect": "tailwind", "why": "5-90 chars"}],   // tailwind | headwind; ticker null if private
     "caveat": "10-180 chars: the best reason to discount it",
     "sources": ["url"]}                // 1-3; at least one primary or reported source
  ],
  "scoreboard": [                       // 0-3 benchmark results that say something about who leads or what it costs
    {"model": "Claude Opus 5.6 (max)", "benchmark": "Artificial Analysis Intelligence Index",
     "score": "65", "versus": "62", "versus_who": "Fable 5.2, the previous leader",   // both numbers must be in the sources (<= 24 chars)
     "standing": "best_overall",        // best_overall | beats_rival | trails
     "sources": ["url"]}
  ],
  "in_use": [                           // 1-2 real-life uses
    {"title": "10-100 chars", "status": "deployed",   // deployed | demo
     "what": "60-360 chars: who did what with it, and what changed against before",
     "figures": [], "caveat": "10-140 chars", "sources": ["url"]}
  ],
  "early": [                            // 0-3 papers or posts ahead of the numbers
    {"title": "5-90 chars, plain words, not the paper's title", "url": "...",
     "signal": "40-280 chars: the measured result, then what it moves if it holds"}
  ],
  "next": {                             // where today's stories lead
    "horizon": "Late 2028", "confidence": "plausible",   // likely | plausible | speculative
    "text": "100-650 chars", "breaks_if": "10-160 chars, observable"},
  "watch": [                            // 2-3 indicators for the stories above
    {"indicator": "5-90 chars", "threshold": "3-80 chars", "why": "10-140 chars"}
  ],
  "consensus": {                        // optional, usually absent; see below
    "hn_id": 50960304, "position": "20-260 chars: what they concluded and the reason",
    "votes": {"c50961543": "agree", "c50961544": "disagree", "c50961545": "aside"}}   // EVERY sampled comment of that thread
}
```

The page builds the list of companies helped and hurt from the stories'
`exposure`, so there is nothing separate to write. Use the same company name
and ticker across stories.

### Writing each part

- `what`: the event in one sentence, then the mechanism in concrete terms
  (architecture, training recipe, data, hardware, inference trick) as far as
  the source goes. Say what is undisclosed rather than filling it from memory.
- `so_what`: name the line item and the mechanism. "Bullish for chips" says
  nothing; "cost per completed task falls 43% on the same models, so fixed
  orchestration vendors lose pricing power" does. Say when the effect is
  second-order. Name the loser as readily as the winner.
- `exposure`: only companies the story itself moves, traced through money.
  Prefer listed ones. If the link is indirect, say so in `why`, or leave the
  company out. No price targets, valuation calls or buy/sell language.
- `caveat`: the strongest objection: self-reported, one benchmark, no cost
  given, summary only, matched compute not shown.
- `scoreboard`: `best_overall` only when the source reports it as the top of
  the whole benchmark. A win over one named model, or over a paper's own
  baseline, is `beats_rival`. Leave out benchmarks no investor tracks unless
  the result carries a cost or share implication. Empty is fine.
- `in_use`: one or two concrete uses, `deployed` (running for a named user)
  over `demo` (shown working by its builder or a tester). Pick what shows
  the reader something newly possible. Vendor stories need a number, and the
  caveat says vendor-reported.
- `early`: the result in numbers, then the cost curve, bottleneck or
  advantage it would move. Skip a paper if that second half is vague.
- `next`: a concrete picture of the world if today's stories compound, one
  paragraph, tied to who captures value. It must change when the news does.
- `watch`: things the reader can look up, each with a threshold that would
  confirm or break one of today's calls.
- `consensus`: only when a thread's sampled comments overwhelmingly support a
  reasoned position that matters to an investor (adoption, switching,
  pricing). Label every sampled comment `agree`, `disagree` or `aside`;
  finalize counts and needs at least 7 substantive and 80% agreement. If it
  misses the bar, drop it rather than relabel.

### Rules finalize enforces

- Every `url` must be copied exactly from the brief (story url, HN url, feed
  item url, or paper url).
- HN comment urls are not evidence anywhere, and a story whose only source
  is an HN discussion page is rejected. The exception: a `demo` in `in_use`
  may cite a Show/Ask HN page whose post has text.
- Every number in a figure's `value` must appear in the text the brief holds
  for the cited sources: title plus excerpt for feed items, abstract for
  papers, and for HN stories only the title plus any Show/Ask HN post text.
  Lab and research posts whose feeds are near-empty (OpenAI, DeepMind,
  Google, Google Research, the HF blog) carry the first ~2,500 chars of the
  post itself, and TechCrunch the first ~1,500, marked `post text` in the
  brief; those numbers are checkable. Numbers a source spells out ("five
  turns", "twice as fast", "a dozen") count as their digits; write the
  figure in digits.
  A figure from a linked article the brief does not quote cannot be
  checked: cite a feed item or paper that states it, or leave it out. Write
  figures as the source states them. If you compute something, put the
  arithmetic in `derived` (e.g. "141 / 13", "4.47B / 1,200"); finalize
  evaluates it and rejects a `value` it does not match within rounding, so
  carry units (K, M, B, T) on both sides. Every operand must be in the
  sources except the unit conversions 4, 12, 52, 365 and 100, so "850M * 4"
  annualises quarterly interest.
- Numbers in running text are checked against that entry's sources too, but
  only as a warning (`prose numbers not in its cited sources`). Keep a
  flagged number only if it is background you are certain of; otherwise cite
  a source that states it, or cut it.
- Tickers are uppercase symbols (MU, BRK.B, 2330.TW); null for private.
- Over 1,000 words is rejected, with a count per section. Cut the weakest
  story or signal first, then tighten.

### Temperature rubric

How fast is the acceleration, judged by today's developments? Weigh hard
business results and capability jumps most, adoption and moat shifts next,
and HN attention share (in the hard metrics) only as a tiebreaker. Noise,
outrage and policy theatre without a business or technical consequence do
not raise it.

- 0-20 winter: no material results or releases; the news is elsewhere
- 20-40 cool: incremental releases, no numbers that move a model
- 40-60 normal 2026 day: steady shipping, a result or two worth writing down
- 60-80 hot: a major release, a revenue or capex surprise, or a clear moat shift at a large company
- 80-100 singularity-adjacent: a frontier jump or results that reset the whole industry's numbers

The brief shows the previous issue's temperature. Move more than 15 points
day over day only when the developments clearly support it, and say why.

## 6. Reread, then finalize

Finalize checks links, figures, scores and length. It cannot tell
whether a descriptive claim is true, so before running it, reread the whole
draft against the brief, sentence by sentence:

- Cut any detail the cited source does not state: affiliations, places,
  durations, "before" conditions, who did what, how widely something is used.
- Keep a source's hedges and scope. "Some requests" is not "requests", an
  estimate is not a result, one partner's account is not the market, and a
  company's general claim is not a named person's own finding.
- Say when something is your inference. `so_what`, `exposure`, `signal`,
  `bottom_line` and `next` are inference by nature, so write them as
  consequences of the sourced fact ("if this holds, ..."), and never attach
  a motive or a magnitude the source does not give without labelling it as
  your estimate.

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
   `label` = the date, default patch mode, and the two data files (absolute paths),
   plus the unchanged live page only if the tool insists (see below):
   - `{"as": "index.json", "path": "<abs>/out/publish/index.json"}`
   - `{"as": "issues/<date>.json", "path": "<abs>/out/publish/issues/<date>.json"}`

Never edit `index.html` from the daily run. The built-in `Artifact` tool
has no `get_artifact`, `base_version` or `shared_live`: it tracks the live
version itself, and it refuses a republish until this session has viewed
the artifact. Reading `index.json` by path in step 2 does not count, so
read the artifact by its link (no `paths`) once before publishing. It also
requires the page file on every publish, so with that tool this is the
normal path, not a fallback: read the live `index.html` from the artifact
by path, send that file unchanged as the page alongside the two JSON
files, and confirm afterwards that its sha256 is the same as before. Never
send the repo's copy or an edited one. The live page's sha256 differs from
the repo's `site/index.html` because the server wraps the page in a base
style (an extra first line and closing tags); that is expected, not drift.
On a version conflict, re-read and retry once.

## 8. Final message

End with a short message: the headline, `temperature/100 · mood`, the bottom
line, each story in one line with why it matters, the companies helped and
hurt, the word count, any failed source, and the artifact link. If
publishing failed, say so in one line and paste the full contents of
`out/publish/dispatch.md` instead, so the issue still reaches the reader. Do
not commit or push anything.
