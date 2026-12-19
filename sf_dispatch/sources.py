"""Registry of non-HN sources for the SF Dispatch.

Every feed here must be reachable from the "scraper" cloud environment's
network allowlist. Adding a source means: add an entry below AND add its exact
host to that environment (wildcards are not allowed there). Substack
publications on custom domains 301-redirect from <pub>.substack.com, so list
the custom domain, not the substack subdomain.

`group` drives where an item lands in the brief (and its order there):
  labs     - primary announcements from the labs and chip makers; "what shipped", in their words
  frontier - research labs and technical writers; "how it works" and what is newly possible
  river    - reported news (Techmeme, The Information, TechCrunch AI); "what happened",
             including business results: revenue, ARR, customers, capex, deals
  writers  - Bay Area / AI-frontier analysts and essayists; "what it means", moats included
  city     - local SF news; "what it feels like on the ground"
`max_items` caps items per run so one prolific feed can't flood the brief.
`max_chars` caps the text excerpt we hand to the synthesizer per item.
`article_chars` > 0 marks a feed whose RSS carries little or no body (OpenAI,
DeepMind, Google and the HF blog ship a one-line dek or nothing; Google
Research ships only a category label). For those, when an item's feed text is
shorter than ARTICLE_THIN_CHARS, the collector fetches the post page itself
(same host, so no new allowlist entry) and keeps that many chars of its prose.
These are the primary sources for frontier items, so their body is where the
mechanism and the numbers are.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FeedSource:
    id: str
    name: str
    url: str
    group: str  # labs | frontier | river | writers | city
    who: str  # one line of context for the synthesizer
    max_items: int = 6
    max_chars: int = 1200
    article_chars: int = 0  # >0: fetch the post page when the feed text is thin (see module doc)


# Article fetch for thin feeds. 2,500 chars is roughly the first six to eight
# paragraphs of a lab post: the claim, the method and the headline numbers, before
# the acknowledgements. Up to 21 items/day across the five feeds, ~50 KB of brief.
# TechCrunch (128-char deks) gets a smaller budget: ten items a day, mostly news.
# Spectrum and The Robot Report ship full posts in the feed, so they need no
# fetch, only a larger max_chars: deployments carry their numbers past the dek.
ARTICLE_THIN_CHARS = 400
ARTICLE_CHARS = 2500

FEEDS: list[FeedSource] = [
    # --- labs: primary sources for releases, benchmarks and the numbers companies choose to disclose
    FeedSource("openai", "OpenAI News", "https://openai.com/news/rss.xml",
               "labs", "OpenAI's own announcements: models, products, usage and revenue disclosures", max_items=6, max_chars=600, article_chars=ARTICLE_CHARS),
    FeedSource("deepmind", "Google DeepMind", "https://deepmind.google/blog/rss.xml",
               "labs", "DeepMind research and model releases (Gemini, science results)", max_items=4, max_chars=600, article_chars=ARTICLE_CHARS),
    FeedSource("google_ai", "Google AI blog", "https://blog.google/technology/ai/rss/",
               "labs", "Google's AI product launches and adoption figures", max_items=5, max_chars=500, article_chars=ARTICLE_CHARS),
    FeedSource("nvidia_news", "NVIDIA Newsroom", "https://nvidianews.nvidia.com/releases.xml",
               "labs", "NVIDIA press releases: earnings, platforms, partnerships", max_items=5, max_chars=600),
    FeedSource("hf_blog", "Hugging Face blog", "https://huggingface.co/blog/feed.xml",
               "labs", "Open-model releases and tooling from the open-weights hub", max_items=4, max_chars=500, article_chars=ARTICLE_CHARS),
    # --- frontier: research and engineering detail, robotics; where the technical depth comes from
    FeedSource("google_research", "Google Research", "https://research.google/blog/rss/",
               "frontier", "Google Research blog: methods, results, numbers", max_items=4, max_chars=700, article_chars=ARTICLE_CHARS),
    FeedSource("msr", "Microsoft Research", "https://www.microsoft.com/en-us/research/feed/",
               "frontier", "Microsoft Research blog: models, systems, science", max_items=4, max_chars=600),
    FeedSource("bair", "Berkeley AI Research", "https://bair.berkeley.edu/blog/feed.xml",
               "frontier", "BAIR blog; Bay Area academic frontier (robotics, RL, LLMs)", max_items=2, max_chars=700),
    FeedSource("raschka", "Ahead of AI", "https://magazine.sebastianraschka.com/feed",
               "frontier", "Sebastian Raschka; how new LLM architectures and training recipes actually work", max_items=2, max_chars=900),
    FeedSource("spectrum_ai", "IEEE Spectrum AI", "https://spectrum.ieee.org/feeds/topic/artificial-intelligence.rss",
               "frontier", "Engineering-grade reporting on AI, chips and compute", max_items=5, max_chars=1500),
    FeedSource("robot_report", "The Robot Report", "https://www.therobotreport.com/feed/",
               "frontier", "Robotics and physical AI: deployments, funding, humanoids", max_items=5, max_chars=2000),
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
               "river", "Tech industry's front page; what every SF exec read this morning", max_items=15, max_chars=600),
    FeedSource("theinformation", "The Information", "https://www.theinformation.com/feed",
               "river", "Scoops on private-company revenue, ARR, customers and deals (paywalled; headline + teaser)", max_items=10, max_chars=500),
    FeedSource("techcrunch_ai", "TechCrunch AI", "https://techcrunch.com/category/artificial-intelligence/feed/",
               "river", "AI funding rounds, launches and deployments", max_items=10, max_chars=300, article_chars=1500),
    # --- city --------------------------------------------------------------
    FeedSource("sfstandard", "The San Francisco Standard", "https://sfstandard.com/feed/",
               "city", "SF local news; Waymos, AI billboards, housing, parties, the street-level city", max_items=15, max_chars=300),
]

# Hugging Face daily papers: the research layer. Separate because it's a JSON API.
HF_DAILY_PAPERS_URL = "https://huggingface.co/api/daily_papers"
HF_MAX_PAPERS = 12
HF_SUMMARY_MAX_CHARS = 2000  # the whole abstract for nearly all papers: method AND results

# Hacker News via the Algolia API (one host covers search and full comment trees).
HN_SEARCH_URL = "https://hn.algolia.com/api/v1/search"
HN_ITEM_URL = "https://hn.algolia.com/api/v1/items/{id}"
HN_TOP_N = 30  # "the day's front page": top 30 stories by points created in the last 24h
HN_MIN_POINTS = 5
# Comments are sampled only to detect an overwhelming consensus (see RUNBOOK), so few
# threads with deep samples: with 15 per thread, one judgment call on a single comment
# can't decide whether a thread clears the bar (finalize needs >= 7 substantive).
HN_THREADS_WITH_COMMENTS = 5  # how many of the biggest AI stories get comment sampling
HN_COMMENTS_PER_THREAD = 15
HN_COMMENT_MAX_CHARS = 500
HN_STORY_TEXT_MAX_CHARS = 600  # Show/Ask HN body: often the most technical description of a launch
