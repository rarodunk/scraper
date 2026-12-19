"""Registry of non-HN sources for the SF Dispatch.

Every feed here must be reachable from the "scraper" cloud environment's
network allowlist. Adding a source means: add an entry below AND add its exact
host to that environment (wildcards are not allowed there). Substack
publications on custom domains 301-redirect from <pub>.substack.com, so list
the custom domain, not the substack subdomain.

`group` drives where an item lands in the brief:
  writers  - Bay Area / AI-frontier essayists; the "what the smart people think" layer
  river    - headline firehoses (Techmeme, TechCrunch AI); "what happened"
  city     - local SF news; "what it feels like on the ground"
`max_items` caps items per run so one prolific feed can't flood the brief.
`max_chars` caps the text excerpt we hand to the synthesizer per item.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FeedSource:
    id: str
    name: str
    url: str
    group: str  # writers | river | city
    who: str  # one line of context for the synthesizer
    max_items: int = 6
    max_chars: int = 1200


FEEDS: list[FeedSource] = [
    # --- writers -----------------------------------------------------------
    FeedSource("simonw", "Simon Willison", "https://simonwillison.net/atom/everything/",
               "writers", "Hands-on LLM tinkerer; logs every model release and tool the day it ships", max_items=8, max_chars=700),
    FeedSource("latent_space", "Latent Space", "https://latent.space/feed",
               "writers", "swyx + Alessio, SF; the AI-engineer scene's house newsletter and podcast"),
    FeedSource("acx", "Astral Codex Ten", "https://www.astralcodexten.com/feed",
               "writers", "Scott Alexander, Bay Area rationalist; forecasting, AI timelines, culture"),
    FeedSource("dwarkesh", "Dwarkesh Podcast", "https://www.dwarkesh.com/feed",
               "writers", "Long-form interviews with lab researchers and founders; AGI-timelines discourse"),
    FeedSource("interconnects", "Interconnects", "https://www.interconnects.ai/feed",
               "writers", "Nathan Lambert; post-training, open models, the lab race from the inside"),
    FeedSource("hyperdimensional", "Hyperdimensional", "https://www.hyperdimensional.co/feed",
               "writers", "Dean Ball; AI policy and governance"),
    FeedSource("altman", "Sam Altman", "https://blog.samaltman.com/posts.atom",
               "writers", "OpenAI CEO's personal blog; rare posts, each one moves the discourse", max_items=3),
    FeedSource("karpathy", "Andrej Karpathy", "https://karpathy.bearblog.dev/feed/",
               "writers", "Karpathy's blog; rare, high-signal posts on how models and coding are changing", max_items=3),
    FeedSource("lesswrong", "LessWrong (curated)", "https://www.lesswrong.com/feed.xml?view=curated-rss",
               "writers", "Berkeley rationalist/alignment community's curated posts", max_items=4),
    FeedSource("semianalysis", "SemiAnalysis", "https://newsletter.semianalysis.com/feed",
               "writers", "Dylan Patel; compute, datacenters, chip supply chain economics", max_items=4),
    FeedSource("noahpinion", "Noahpinion", "https://www.noahpinion.blog/feed",
               "writers", "Noah Smith, SF; economics of AI, techno-optimism, geopolitics", max_items=4),
    FeedSource("piratewires", "Pirate Wires", "https://piratewires.substack.com/feed",
               "writers", "Mike Solana's SF tech-culture and politics outlet; the founder-class mood", max_items=5),
    FeedSource("importai", "Import AI", "https://importai.substack.com/feed",
               "writers", "Jack Clark (Anthropic co-founder); weekly research roundup with sci-fi vignettes", max_items=2),
    FeedSource("zvi", "Don't Worry About the Vase", "https://thezvi.substack.com/feed",
               "writers", "Zvi Mowshowitz; exhaustive AI roundups, safety-minded", max_items=4),
    FeedSource("stratechery", "Stratechery", "https://stratechery.com/feed/",
               "writers", "Ben Thompson; strategy and business models of big tech and AI", max_items=4, max_chars=600),
    # --- river -------------------------------------------------------------
    FeedSource("techmeme", "Techmeme", "https://www.techmeme.com/feed.xml",
               "river", "Tech industry's front page; what every SF exec read this morning", max_items=15, max_chars=350),
    FeedSource("techcrunch_ai", "TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/",
               "river", "AI funding rounds and launches", max_items=10, max_chars=300),
    # --- city --------------------------------------------------------------
    FeedSource("sfstandard", "The San Francisco Standard", "https://sfstandard.com/feed/",
               "city", "SF local news; Waymos, AI billboards, housing, parties, the street-level city", max_items=15, max_chars=300),
]

# Hugging Face daily papers: the research layer. Separate because it's a JSON API.
HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
HF_MAX_PAPERS = 8

# Hacker News via the Algolia API (one host covers search and full comment trees).
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
HN_ITEM_URL = "https://hn.algolia.com/api/v1/items/{id}"
HN_TOP_N = 30  # "the day's front page": top 30 stories by points created in the last 24h
HN_MIN_POINTS = 5
HN_THREADS_WITH_COMMENTS = 8  # how many of the biggest AI stories get comment sampling
HN_COMMENTS_PER_THREAD = 6
HN_COMMENT_MAX_CHARS = 700
