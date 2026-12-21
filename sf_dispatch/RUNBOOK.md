# SF Dispatch: daily runbook

This file is the instruction set for the scheduled cloud session that writes
each morning's issue. A human can follow it by hand too. Pipeline:

    collect (code) -> brief.md -> draft (Claude) -> finalize (code: validate + enrich) -> publish (artifact)

The code is deterministic and does all counting. Claude only reads and writes
prose, and finalize rejects any link, figure or quote that does not trace back
to collected data, and any use of an HN comment as evidence.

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

### Who it's for and what matters

The reader runs a public-equities portfolio and wants an investor's read on
AI at the bleeding edge: to know what people inside Anthropic, OpenAI and
Google DeepMind are talking about this morning, understand how it works,
and see what it does to costs, demand, market share and margins before the
market has priced it. They have no interest in San Francisco as a city, its
politics or its culture. What they care about, in order:

1. The bleeding edge: results from the last day or two that are not yet
   consensus. New model capabilities, training and inference methods, eval
   results that move the state of the art, papers that change a cost curve,
   compute and chip advances, and what each lab is gating, pricing or
   releasing. Prefer the primary source (lab post, paper, repo) to a recap.
   Something every newsletter covered last week is context, not a lead.
2. What it means for the money. Every frontier item ends in an investor
   read: which cost falls, which demand rises, whose share or margin moves,
   and through which mechanism, with the companies on each side.
3. Business results: revenue, ARR, growth rates, margins, customer counts,
   usage, capex, pricing, big contracts. Numbers a company reported or a
   credible outlet reported about it.
4. What AI is actually doing in real life: specific people and companies
   using a specific capability on a real task, and what changed. When a
   capability lands, they want to see what someone does with it on a Monday,
   not only the benchmark. This is the Now possible section.
5. Moats: evidence that a company's advantage is widening or narrowing
   (switching costs, data or distribution advantages, scale economics,
   regulation, an open-weights release that erodes a closed lead), and
   customer outcomes with numbers. Vendor marketing without a number does
   not count.
6. Vision: where this goes. A concrete picture of the next few years, the
   milestones on the way with honest confidence, and the indicators that
   would confirm or kill it.

What they do not want is commentary about commentary. HN arguments,
outrage cycles and comment counts are not developments. HN opinion earns a
place only when a thread reaches an overwhelming consensus for stated
reasons (see Consensus below). A controversy is worth covering only through
its business or technical consequence, with that consequence sourced.

Write as someone who works on a frontier lab's research side and files a
morning note to an investor who is fluent in both the technology and the
numbers: names, mechanisms, eval caveats, and what it does to the P&L. Wry is fine;
hype is not. Writing rules: no rhetorical flourishes ("It's not X, it's Y",
"Here's the thing", "The best part?"), no staccato fragments for drama, no
clichéd openers, no buzzwords, no exclamation marks, no emoji, no em-dashes
for effect. Natural cadence, present tense, one point per paragraph.

### Schema

```jsonc
{
  "date": "YYYY-MM-DD",                 // must equal the brief's date
  "headline": "8-90 chars",             // the day's most important frontier or business development, not the loudest argument
  "dek": "one sentence, <= 240 chars",
  "temperature": 0-100,                 // see rubric
  "mood": "1-5 words",                  // the day's theme, e.g. "Inference gets cheap", "Revenue catches up"
  "temperature_rationale": "1-2 sentences citing the developments that set it",
  "the_read": [                         // 2-4 paragraphs: what today's developments add up to
    {"text": "one paragraph", "sources": ["url", "url"]}   // 1-5 urls backing THIS paragraph; no HN comments
  ],
  "use_cases": [                        // 3-6, most striking first; see "Now possible"
    {"title": "10-110 chars: who does what with AI, concretely",
     "status": "deployed",              // deployed | demo | enabled  (>= 2 deployed or demo; <= 2 enabled)
     "domain": "work",                  // work | code | science | health | physical | consumer | creative | security | education
     "who": "Qodo's code-review customers",            // 2-90 chars: the person, team or company doing it
     "capability": "GPT-5.x in Codex code review",     // 2-140 chars: what makes it work
     "scene": "120-700 chars, present tense: the task as it plays out, what the person does, what the AI does, what comes back",
     "before": "how this was done before, 10-260 chars",
     "after": "what changed, 10-260 chars, with the number when there is one",
     "figures": [{"label": "Review speed", "value": "1.5x"}],   // 0-3, same rules as developments
     "caveat": "10-300 chars: vendor-reported, one customer, demo only, not yet shown, ...",
     "sources": ["url"]}                // 1-3; a demo may cite only a Show HN self-post
  ],
  "frontier": [                         // 1-4 technical deep dives, usually 3; see "Frontier, explained"
    {"title": "10-110 chars",
     "area": "models",                  // models | research | chips | robotics | agents | science | infrastructure
     "org": "Mistral", "ticker": null,  // both optional
     "what_happened": "1-2 sentences",
     "how_it_works": "160-1000 chars: the mechanism (architecture, training, data, hardware, inference)",
     "whats_new": "the delta vs the prior state of the art, with a number when the sources give one",
     "limits": "what is unproven, narrow, expensive or benchmark-specific",
     "unlocks": "what becomes possible next if it holds",
     "investor_read": "60-500 chars: which cost, demand, share or margin moves, for whom, through what mechanism",
     "exposure": [                      // 0-5 companies this helps or hurts
       {"company": "Micron", "ticker": "MU", "effect": "tailwind", "why": "5-140 chars"}   // tailwind | headwind; ticker null if private
     ],
     "figures": [{"label": "Decode speed", "value": "107.9 tok/s"}],   // 0-4, same rules as developments
     "sources": ["url"]}                // 1-3; at least one primary or reported source
  ],
  "evals": [                            // 0-10 benchmark results that landed today; see "Evals board"
    {"model": "GPT-6.2 Cyber", "lab": "OpenAI", "ticker": null,
     "benchmark": "ExploitBench Plus",
     "score": "82.7%",                  // <= 24 chars; must appear in the sources
     "prior_best": "63.5%", "prior_holder": "Gemini Titanium",   // required unless standing is first_result
     "standing": "new_best",            // new_best | matches | trails | first_result
     "note": "optional, <= 200 chars: harness, cost, vendor-reported, ...",
     "sources": ["url"]}                // 1-3
  ],
  "developments": [                     // 3-12, ranked most important first; see "Developments"
    {"kind": "business",                // business | tech | customer | moat
     "company": "Alibaba", "ticker": "BABA",    // both optional; ticker null if private or not applicable
     "headline": "Alibaba's AI ARR passes ~$4.47B, three months ahead of its target",   // 10-140 chars, factual
     "figures": [                       // 0-3; the numbers a PM would write down (label <= 40 chars, value <= 24)
       {"label": "AI ARR", "value": "~$4.47B"},
       {"label": "Claims vs 2025 avg", "value": "10.8x", "derived": "141 / 13"}   // arithmetic on sourced numbers
     ],
     "so_what": "1-2 sentences: what it changes about value capture, growth or durability",
     "direction": "widening",           // REQUIRED for kind "moat": widening | narrowing
     "sources": ["url"]}                // 1-3; at least one primary or reported source
  ],
  "consensus": [                        // 0-2, usually empty; see "Consensus"
    {"hn_id": 50960304,
     "position": "one sentence: what the room concluded",
     "reasoning": "1-2 sentences: the strongest argument behind it",
     "votes": {"c50961543": "agree", "c50961544": "disagree", "c50961545": "aside"},   // EVERY sampled comment of that thread
     "quote": {"comment_id": "c50961543", "text": "verbatim excerpt, <= 320 chars, from an agree comment"}}
  ],
  "essays":  [{"title": "...", "gist": "1-2 sentences", "url": "..."}],   // 0-6 analyst/writer posts worth reading
  "research":[{"title": "...", "url": "...",                              // 0-6 papers or lab posts; see "Research signals"
               "result": "40-500 chars: what they did and the measured result",
               "signal": "30-350 chars: what it does to cost, capability or competitive position if it holds",
               "caveat": "10-220 chars: why it might not"}],
  "future": {                           // see "The future, from here"
    "horizon": "Late 2028",
    "vision": ["scene", "technology", "economics"],            // 2-4 paragraphs
    "assumptions": ["...", "...", "..."],                      // 3-5
    "signals": [{"signal": "short label", "url": "..."}],      // 2-5 items from today
    "would_break_it": "1-2 sentences: what would make this wrong",
    "timeline": [                                              // 3-5 milestones, in time order
      {"when": "H2 2027", "milestone": "10-220 chars, concrete and checkable", "confidence": "likely"}   // likely | plausible | speculative
    ],
    "watch": [                                                 // 2-4 leading indicators
      {"indicator": "Open-weight lag to the frontier on SWE-bench", "threshold": "under 3 months", "why": "what crossing it would mean"}
    ]
  },
  "beneficiaries": [                    // 0-6, usually 3-5; see "Who benefits disproportionately"
    {"company": "Micron", "ticker": "MU",
     "mechanism": "scarce input",       // scarce input | toll road | distribution | operating leverage | second-order demand | regulatory moat
     "why": "1-2 sentences: why it captures MORE than its share of the value",
     "what_breaks_it": "one sentence",
     "evidence": ["url"]}               // 1-3 urls from today's brief
  ]
}
```

Rules that finalize enforces:
- Every `url` must be copied exactly from the brief (story url, HN url, feed
  item url, or paper url).
- HN comment urls are not evidence anywhere. They appear only inside a
  consensus item. A development whose only source is an HN discussion page
  is rejected: cite the story's own url or a feed item.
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
- Numbers in prose (`the_read`, development headlines and `so_what`, the
  frontier text) are checked against that entry's cited sources too, but
  only as a warning: finalize prints `prose numbers not in its cited
  sources`. Small counts, years and any figure value are exempt. For each
  flagged number, keep it only if it is background you are certain of (a
  GPU's VRAM, a well-known spec) and the sentence reads as background;
  otherwise cite a source that states it, or cut it.
- A consensus item needs every sampled comment of its thread labelled
  (15 are sampled), at least 7 substantive (agree or disagree), and at least
  75% agree.
  Finalize counts; if the bar is missed, drop the item rather than relabel.
- Quote `text` must be a contiguous verbatim excerpt. You may cut the start
  or end, never the middle.
- Every paragraph of `the_read` cites 1-5 sources. They render as numbered
  references, and finalize builds the Sources section from every url cited.
- Tickers are uppercase symbols (MU, BRK.B, 2330.TW); null for private.

### Developments

The core of the issue. Rank by what a portfolio manager would most want to
know, not by HN points. The bar is high: a development changes a number
someone models (revenue, margin, cost, share, capacity) or changes what the
technology can do. Funding rounds count only with a number that matters
(valuation step-up, revenue multiple, strategic investor). Product launches
count only with a capability, price or adoption figure. If nothing in a kind
clears the bar, leave it empty; the page says so.

- `business`: reported results and disclosures. Prefer the company's own
  release (labs section) or a named outlet in the river. Say whether a
  number is reported, guided, or leaked.
- `tech`: what is newly possible or newly cheap, with the delta (tokens per
  second, cost per token, benchmark score, context length, parameter count
  on given hardware). Put the technical specifics in the headline and
  figures; the most important tech items also get a deep dive in `frontier`.
- `customer`: outcomes at customers, with numbers. Jaw-dropping means a
  result that would change a buyer's budget: an order-of-magnitude
  productivity gain, retention or expansion rates far above software norms,
  a usage curve going vertical, a customer replacing a whole function.
- `moat`: evidence that an advantage is widening or narrowing, and through
  which mechanism (switching costs, data, distribution, scale, regulation,
  ecosystem). An open-weights model matching a closed one narrows a moat; a
  restriction on competitors' use of a model is an attempt to widen one.

`so_what` is the analyst's sentence: why this moves value, for whom, and
how durable it is. Be explicit when evidence comes from an interested party
(a vendor's own threat statistics, a company's self-reported metric).

### Now possible

3-6 real-life use cases, the most striking first. Each is one specific
person, team or company doing one specific task with AI, written as a scene
the reader can picture: who they are, what they ask for, what the system
does on its own, what comes back and how long it takes. Then `before` (how
the task was done until recently) and `after` (what changed, with the
number when the source gives one). A good one makes the reader think "that
is possible now?".

Status is the honesty label, and finalize checks the mix:
- `deployed`: running for a named user, ideally with a measured outcome. The
  labs' customer stories (OpenAI, Google), The Robot Report's deployments,
  and reported news in the river are the main sources. Vendor customer
  stories are marketing: keep them when they carry a concrete number or task,
  and say "vendor-reported" in the caveat.
- `demo`: shown working by its builder or a hands-on tester, not yet in
  production. Show HN posts (the HN page is enough when the post has text),
  Simon Willison's experiments, Latent Space's and the writers' hands-on
  tests, papers with a real-world evaluation.
- `enabled`: a capability that shipped in this brief makes a specific task
  newly possible, and nobody in the brief has shown it yet. This is how a
  launch like continuous-screen computer use becomes concrete: describe one
  task it now makes possible, using only what the launch post says the
  capability does (input types, latency, tools, price), and say in the
  caveat that it is an extrapolation. At most 2, and at least 2 of the
  section must be deployed or demo.

Prefer variety across `domain` (work, code, science, health, physical,
consumer, creative, security, education) over five coding tools. Skip
use cases whose only content is "uses AI to improve efficiency": no scene,
no entry. A use case and a development may share a source; the use case
tells what someone does with it, the development what it means for the
company.

### Frontier, explained

One to four deep dives, usually three, on the most bleeding-edge
developments of the day, written for a reader who wants to understand the
machine and then its economics. Choose by significance to the frontier (a
capability first, a step change in cost or speed, a new training or
inference method, a robotics or science result) and by how early it is, not
by attention. A paper few people have read yet with a real cost implication
beats a product launch everyone has covered. A deep dive may expand a `tech`
development; that overlap is expected.

- `how_it_works` is the heart: the mechanism in concrete terms. Name the
  architecture (dense, mixture-of-experts, active vs total parameters), the
  training recipe (data, RL, distillation, synthetic data), the hardware and
  the inference trick, as far as the sources say. Explain one level deeper
  than the headline and define nothing the reader would know. Do not invent
  details the brief does not support; say what is undisclosed.
- `whats_new` is the delta against the previous state of the art, with the
  comparison point named.
- `limits` is the skeptic's paragraph: benchmark-specific, cherry-picked,
  expensive, unreplicated, closed, or untested outside the lab. Say how the
  eval was run when the source says (harness, contamination risk, whether
  the comparison matched compute), and say when it does not.
- `unlocks` connects to the vision: what product, cost curve or research
  direction this opens if it holds.

- `investor_read` translates the mechanism into money: which cost line
  falls and by roughly how much, which input gets scarcer, whose pricing
  power or share changes, and how soon it could show up in reported
  numbers. Name the mechanism, not a mood ("bullish for chips" says
  nothing). If the effect is second-order or years out, say so.
- `exposure` names companies on both sides, headwinds as well as tailwinds,
  each with the reason. Prefer listed companies with tickers. No price
  targets, valuation calls or buy/sell language.

Where to find mechanism: the lab and research posts marked `post text`
(the primary source; cite it over a newsletter's summary of it), paper
abstracts, and Show HN post text when the post has any. When the brief holds
no mechanism for an item, say what is undisclosed rather than filling the
gap from memory.

### Evals board

The benchmark results that landed today, so the reader can see who moved
the state of the art, on what, and by how much. Only results the sources
state with a number; finalize checks every score and prior best against
the cited text. `standing`: `new_best` beats the prior best the sources
report, `matches` ties it, `trails` is a notable result behind the best
(an open model closing on a closed one), `first_result` has no comparable
prior. Capability, cost per task and speed benchmarks all count. Put the
harness, the cost, or "vendor-reported" in `note`. Leave it empty on a day
with no results rather than padding it with old scores.

### Research signals

Three to six papers or lab posts chosen for what they would do to costs,
capabilities or competitive position if they hold, not for upvotes.
`result` is what they did and the measured result. `signal` is the
investor's sentence: the cost curve, bottleneck or advantage it would
move. `caveat` is the reason it might not (scale, benchmark, replication,
compute). Skip papers whose signal you cannot state in one concrete
sentence.

### Consensus

Usually empty. Include a thread only if the sampled comments show an
overwhelming majority for a position that is argued, not just felt
(numbers, experience, mechanism). Label every sampled comment of that thread:
`agree` with your stated position, `disagree`, or `aside` (jokes, tangents,
questions, pure sentiment). The sample is the most-replied top-level
comments, which tilts toward disagreement, so a consensus that clears 75%
here is real. State the position so that the labels are unambiguous, and
quote the comment that carries the best argument.

### The future, from here

A postcard from 1-3 years out: what working with these systems looks like
if today's signals compound. The reader wants to feel the future, so the
first paragraph is a concrete scene in present tense (a researcher's
morning at a frontier lab, a trading desk, a hospital, a factory floor, a
software company with ten people), specific enough to picture, with the technology in the background the way
phones are now. Build it from today's Now possible items carried forward:
the deployed ones at scale, the demos in production, the enabled ones routine. The second paragraph is the technology: what the systems in
that scene can do and roughly how (model scale, autonomy, cost, hardware),
extrapolated from today's frontier items. The third is the economics: what
got cheap, what got scarce, who captures the value and who doesn't, which
ties to the beneficiaries. A fourth is optional.

The `timeline` runs from the next year to past the horizon: 3-5 milestones,
each concrete enough that someone could check it on the date (a capability,
a price, a deployment count, a market structure), with a confidence word
used honestly: `likely` (you would bet on it), `plausible` (a real chance),
`speculative` (the bold end of the range). At least one milestone should be
`speculative`; that is where the vision lives. The `watch` list names 2-4
indicators the reader can track, each with a threshold that would confirm
or break the vision and why it matters. Extrapolate from today's developments, not from
generic futurism: each signal must be a url from the brief (not an HN comment), and the vision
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

Finalize checks links, figures, quotes and eval scores. It cannot tell
whether a descriptive claim is true, so before running it, reread the whole
draft against the brief, sentence by sentence:

- Cut any detail the cited source does not state: affiliations, places,
  durations, "before" conditions, who did what, how widely something is used.
- Keep a source's hedges and scope. "Some requests" is not "requests", an
  estimate is not a result, one partner's account is not the market, and a
  company's general claim is not a named person's own finding.
- Say when something is your inference. `investor_read`, `exposure`,
  `signal`, `so_what` and `future` are inference by nature, so write them as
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

End with a short message: the headline, `temperature/100 · mood`, the
frontier deep dives by title with the investor read in one line each, any
`new_best` on the evals board, the Now possible use cases by title with
their status, the top three developments in one line each (with their
figures), the Postcard horizon and its most speculative milestone, whether
any consensus item made it, and the artifact link. If publishing failed, say so
in one line and paste the full contents of `out/publish/dispatch.md` instead,
so the issue still reaches the reader. Do not commit or push anything.
