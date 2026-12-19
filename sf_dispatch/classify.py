"""Keyword classifier: is a headline about AI acceleration, and which bucket?

Deliberately a transparent regex, not a model, so the "AI share of HN" series
is reproducible and auditable day over day. Precision > recall: ambiguous words
("agent", "model", "alignment", "tokens", "cursor") are excluded unless
qualified, because a false positive inflates the headline metric.

Buckets:
  ai       - models, labs, LLM tooling, AI policy
  compute  - GPUs, accelerators, AI datacenters
  autonomy - robotaxis, humanoids, robotics
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

# Acronyms must match case-sensitively ("AI" yes, "ai" inside "Hawaii" no;
# "RL" yes, "url" no).
_ACRONYMS = re.compile(
    r"\b(AI|AGI|ASI|LLMs?|SLMs?|GPT[\w.\-]*|RAG|MCP|RLHF|RLVR|MoE|VLMs?|VLAs?|ML|NLP)\b"
)

_AI_TERMS = re.compile(
    r"\b("
    r"openai|anthropic|claude|gemini|deepmind|chatgpt|copilot|llama|mistral|deepseek|qwen|kimi|"
    r"grok|xai|perplexity|hugging ?face|ollama|llama\.cpp|vllm|sglang|midjourney|stable diffusion|"
    r"sora|veo|whisper|codex|cerebras|groq|"
    r"transformers?|diffusion models?|neural (net|network)s?|machine learning|deep learning|"
    r"llms?|language models?|foundation models?|frontier models?|reasoning models?|open[- ]weights?|open models?|"
    r"next[- ]token|world models?|"
    r"fine-?tun\w*|embeddings?|inference|agentic|coding agents?|ai agents?|chatbots?|prompts?|"
    r"vibe[- ]cod\w*|superintelligen\w*|interpretability|jailbreak\w*|"
    r"tok/s|tokens/s|tokens per second|benchmarks? for (ai|llms?)|arc-agi"
    r")\b",
    re.IGNORECASE,
)

_COMPUTE_TERMS = re.compile(
    r"\b(nvidia|cuda|gpus?|tpus?|npus?|hbm\d?e?|h100|h200|b200|gb200|gb300|blackwell|rubin|"
    r"ai (data ?center|datacenter)s?|data ?centers?|datacenters?|gigawatt\w*|stargate|colossus)\b",
    re.IGNORECASE,
)

_AUTONOMY_TERMS = re.compile(
    r"\b(waymo|robotaxis?|self-driving|autonomous (vehicles?|cars?|driving)|humanoids?|"
    r"robots?(?!\.txt)|robotics|optimus|figure 0\d|zoox|tesla fsd|fsd)\b",
    re.IGNORECASE,
)

# Domains whose links are AI news regardless of headline wording.
_AI_DOMAINS = (
    "openai.com", "anthropic.com", "deepmind.google", "huggingface.co", "ai.meta.com",
    "mistral.ai", "x.ai", "meta.ai", "ollama.com", "claude.ai", "claude.com", "ai.google.dev",
    "deepseek.com", "qwenlm.github.io", "thinkingmachines.ai", "ssi.inc",
)


def _domain(url: str | None) -> str:
    if not url:
        return ""
    host = urlparse(url).netloc.lower()
    return host[4:] if host.startswith("www.") else host


def classify(title: str, url: str | None = None, extra_text: str = "") -> list[str]:
    """Return the AI buckets a headline falls into ([] if not AI-related).

    `extra_text` (e.g. a feed summary) is only used for the `ai` bucket, so a
    passing mention of "GPUs" in a body doesn't tag an article as compute news.
    """
    buckets: list[str] = []
    dom = _domain(url)
    if (
        _ACRONYMS.search(title)
        or _AI_TERMS.search(title)
        or any(dom == d or dom.endswith("." + d) for d in _AI_DOMAINS)
        or (extra_text and (_ACRONYMS.search(extra_text[:400]) or _AI_TERMS.search(extra_text[:400])))
    ):
        buckets.append("ai")
    if _COMPUTE_TERMS.search(title):
        buckets.append("compute")
    if _AUTONOMY_TERMS.search(title):
        buckets.append("autonomy")
    return buckets


def domain(url: str | None) -> str:
    return _domain(url)
