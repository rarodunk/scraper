"""Small stdlib HTTP + text helpers (no third-party deps, so the daily cloud
session needs no setup script). urllib honours HTTPS_PROXY and the ssl default
context honours SSL_CERT_FILE, which is how the cloud proxy's CA gets trusted."""

from __future__ import annotations

import html
import json
import re
import time
import urllib.error
import urllib.request
from html.parser import HTMLParser

USER_AGENT = "sf-dispatch/1.0 (personal daily reader; stdlib urllib)"


class FetchError(Exception):
    pass


def fetch_bytes(url: str, timeout: float = 30.0, retries: int = 2) -> bytes:
    """GET with small exponential backoff. Raises FetchError with the last status.

    4xx other than 429 is not retried: a 403 from the egress proxy means the host
    is not on the environment allowlist, and retrying it never helps.
    """
    last_err = ""
    for attempt in range(retries + 1):
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            last_err = f"HTTP {e.code}"
            if 400 <= e.code < 500 and e.code != 429:
                break
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
            last_err = f"{type(e).__name__}: {getattr(e, 'reason', e)}"
        if attempt < retries:
            time.sleep(1.5 * (2**attempt))
    raise FetchError(f"{last_err} for {url}")


def fetch_json(url: str, timeout: float = 30.0) -> object:
    return json.loads(fetch_bytes(url, timeout=timeout))


class _Stripper(HTMLParser):
    """Collects text, turning block-level tags into line breaks so paragraphs
    in HN comments / feed bodies stay readable once flattened."""

    BLOCK = {"p", "br", "div", "li", "blockquote", "pre", "h1", "h2", "h3", "h4", "tr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip = 0  # depth inside <script>/<style>

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def strip_html(raw: str | None) -> str:
    if not raw:
        return ""
    p = _Stripper()
    try:
        p.feed(raw)
        p.close()
        text = "".join(p.parts)
    except Exception:
        # Malformed markup: fall back to a crude tag strip rather than lose the item.
        text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def clip(text: str, max_chars: int) -> str:
    """Truncate on a word boundary and mark the cut, so the synthesizer knows
    it is reading an excerpt and never quotes past the end as if complete."""
    text = text.strip()
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars].rsplit(" ", 1)[0]
    return cut.rstrip(",;:") + " …"


def normalize_ws(text: str) -> str:
    """Whitespace/quote-normalised form used to verify that quotes in the
    finished issue are verbatim excerpts of collected text."""
    text = text.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    text = text.replace("…", "").replace("...", "")
    return re.sub(r"\s+", " ", text).strip().lower()
