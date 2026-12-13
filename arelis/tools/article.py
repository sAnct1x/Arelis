"""Article extraction that beats naive get_text().

A personal research assistant does not need a headless Chrome farm. It needs
to pull the *story* out of a messy HTML document: kill the nav, keep the
paragraphs, notice paywalls, and when the main URL is a JS shell, try the AMP
or print twin before giving up.

Strategies (best score wins; near-ties can merge unique paragraphs):

1. JSON-LD NewsArticle / Article / BlogPosting (HTML bodies unwrapped)
2. Microdata ``itemprop=articleBody``
3. ``<article>`` / ``<main>`` / common CMS content classes
4. Paragraph lattice (longest run of consecutive prose ``<p>`` blocks)
5. Density scoring over block nodes (readability-style)
6. ``<noscript>`` rescue when the live DOM is a JS shell
7. Open Graph description as a short fallback
8. Cleaned full-body text (worst, but better than nothing)

No new dependencies, BeautifulSoup + lxml already in the project.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse
from xml.etree import ElementTree as ET

from bs4 import BeautifulSoup

from arelis.tools.article_dom import (
    _BOILERPLATE_LINE,
    _CHALLENGE_MARKERS,
    _NOISE_ATTR,
    _NOISE_TAGS,
    _PAYWALL_MARKERS,
    _PRINT_HINT,
    _TAG_RE,
    ArticleExtract,
    _diagnose,
    _looks_noisy,
    _Meta,
    _meta_bundle,
    _meta_content,
    _nearest_heading,
    _node_text,
    _normalize_ws,
    _outbound_links,
    _pack,
    _score,
    _scrub_boilerplate,
    _strip_noise,
)
from arelis.tools.article_strategies import (
    _LD_JSON_RE,
    _from_density,
    _from_json_ld,
    _from_microdata,
    _from_noscript,
    _from_paragraph_lattice,
    _merge_unique_paragraphs,
    _semantic_roots,
    _unwrap_html_fragment,
)
from arelis.tools.html_text import thin_readable

# Chrome-ish enough that a few CDNs stop serving the "please enable JS" stub.
BROWSER_ACCEPT = (
    "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/avif,image/webp,*/*;q=0.8"
)
BROWSER_ACCEPT_LANGUAGE = "en-US,en;q=0.9"

_AMP_HINT = re.compile(r"(/amp/?$|/amp/|[?&](amp|outputtype=amp)=)", re.I)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")

__all__ = [
    "BROWSER_ACCEPT",
    "BROWSER_ACCEPT_LANGUAGE",
    "_AMP_HINT",
    "_BOILERPLATE_LINE",
    "_CHALLENGE_MARKERS",
    "_LD_JSON_RE",
    "_NOISE_ATTR",
    "_NOISE_TAGS",
    "_PAYWALL_MARKERS",
    "_PRINT_HINT",
    "_SENTENCE_END",
    "_TAG_RE",
    "ArticleExtract",
    "_Meta",
    "_diagnose",
    "_from_density",
    "_from_json_ld",
    "_from_microdata",
    "_from_noscript",
    "_from_paragraph_lattice",
    "_looks_noisy",
    "_merge_unique_paragraphs",
    "_meta_bundle",
    "_meta_content",
    "_nearest_heading",
    "_node_text",
    "_normalize_ws",
    "_outbound_links",
    "_pack",
    "_score",
    "_scrub_boilerplate",
    "_semantic_roots",
    "_strip_noise",
    "_strip_xml_tags",
    "_truncate_at_sentence",
    "_unwrap_html_fragment",
    "_xml_text",
    "extract_article",
    "format_article",
    "looks_like_feed",
    "parse_feed",
    "scrape_headers",
    "sibling_urls",
]


def scrape_headers(user_agent: str) -> dict[str, str]:
    return {
        "User-Agent": user_agent,
        "Accept": BROWSER_ACCEPT,
        "Accept-Language": BROWSER_ACCEPT_LANGUAGE,
        "Cache-Control": "no-cache",
        "Upgrade-Insecure-Requests": "1",
    }


def extract_article(html: str, *, base_url: str = "") -> ArticleExtract:
    """Run every strategy and return the best article-shaped extract."""
    raw = html or ""
    soup = BeautifulSoup(raw, "lxml")
    meta = _meta_bundle(soup, base_url=base_url)
    candidates: list[ArticleExtract] = []

    json_ld = _from_json_ld(raw, meta)
    if json_ld is not None:
        candidates.append(json_ld)
    micro = _from_microdata(soup, meta, base_url=base_url)
    if micro is not None:
        candidates.append(micro)

    for node, label in _semantic_roots(soup):
        text = _node_text(node)
        if not text:
            continue
        candidates.append(
            _pack(
                meta,
                title=meta.title or _nearest_heading(node) or "",
                text=text,
                strategy=label,
                score=_score(text, label),
                outbound=_outbound_links(node, base_url, limit=8),
            )
        )

    lattice = _from_paragraph_lattice(soup, meta, base_url=base_url)
    if lattice is not None:
        candidates.append(lattice)

    density = _from_density(soup, meta, base_url=base_url)
    if density is not None:
        candidates.append(density)

    noscript = _from_noscript(soup, meta, base_url=base_url)
    if noscript is not None:
        candidates.append(noscript)

    if meta.description and not thin_readable(meta.description):
        # A non-thin OG/twitter description is enough to count as a read on a
        # JS shell. Do not discount it below a scrap of chrome, or the teaser
        # loses ranking and the page looks empty.
        candidates.append(
            _pack(
                meta,
                title=meta.title,
                text=meta.description,
                strategy="og-description",
                score=_score(meta.description, "og-description"),
            )
        )

    # Last resort: cleaned body (noisy, but sometimes the only prose).
    body = soup.body or soup
    cleaned = _strip_noise(body)
    fallback_text = _node_text(cleaned)
    if fallback_text:
        candidates.append(
            _pack(
                meta,
                title=meta.title,
                text=fallback_text,
                strategy="full-body",
                score=_score(fallback_text, "full-body") * 0.35,
                outbound=_outbound_links(cleaned, base_url, limit=8),
            )
        )

    if not candidates:
        empty = ArticleExtract(
            title=meta.title,
            site=meta.site,
            amp_url=meta.amp_url,
            print_url=meta.print_url,
            canonical_url=meta.canonical_url,
            feed_urls=list(meta.feed_urls),
            diagnosis=_diagnose(html, ""),
        )
        return empty

    # Soft-merge near-ties: a density hit often has paragraphs JSON-LD dropped.
    ranked = sorted(candidates, key=lambda c: c.score, reverse=True)
    best = ranked[0]
    if len(ranked) > 1 and ranked[1].score >= best.score * 0.82:
        merged = _merge_unique_paragraphs(best, ranked[1])
        if merged.score >= best.score:
            best = merged

    best.text = _scrub_boilerplate(best.text)
    best.word_count = len(best.text.split())
    if not best.title:
        best.title = meta.title
    if not best.byline:
        best.byline = meta.byline
    if not best.published:
        best.published = meta.published
    if not best.site:
        best.site = meta.site
    if not best.amp_url:
        best.amp_url = meta.amp_url
    if not best.print_url:
        best.print_url = meta.print_url
    if not best.canonical_url:
        best.canonical_url = meta.canonical_url
    best.feed_urls = list(meta.feed_urls)
    # Re-score after scrub — paywall CTAs shouldn't inflate length.
    best.score = _score(best.text, best.strategy.split("+")[0])
    if (
        best.strategy.split("+")[0] == "og-description"
        and not thin_readable(best.text)
    ):
        best.score = max(best.score, 40.0)
    if not best.ok:
        best.diagnosis = _diagnose(html, best.text)
    return best


def format_article(extract: ArticleExtract, *, max_chars: int) -> str:
    """Model-facing document: metadata header + body + extraction footer."""
    lines: list[str] = []
    if extract.title:
        lines.append(f"# {extract.title}")
        lines.append("")
    meta_bits: list[str] = []
    if extract.site:
        meta_bits.append(f"Site: {extract.site}")
    if extract.byline:
        meta_bits.append(f"By: {extract.byline}")
    if extract.published:
        meta_bits.append(f"Published: {extract.published}")
    words = extract.word_count or len(extract.text.split())
    if words:
        minutes = max(1, round(words / 220))
        meta_bits.append(f"Length: ~{words} words ({minutes} min read)")
    if meta_bits:
        lines.extend(meta_bits)
        lines.append("")
    body = extract.text.strip()
    truncated, was_cut = _truncate_at_sentence(body, max_chars)
    lines.append(truncated)
    if was_cut:
        lines.append("")
        lines.append(f"[truncated to {max_chars} chars]")
    lines.append("")
    lines.append(f"[extracted via {extract.strategy or 'unknown'}]")
    if extract.outbound:
        lines.append("On-page links:")
        for label, href in extract.outbound[:6]:
            tip = label[:80] if label else href
            lines.append(f"- {tip} -> {href}")
    return "\n".join(lines).strip() + "\n"


def sibling_urls(extract: ArticleExtract, *, page_url: str) -> list[str]:
    """Alternate URLs worth a second fetch when the primary extract is thin."""
    out: list[str] = []

    def _add(candidate: str) -> None:
        if not candidate:
            return
        absolute = urljoin(page_url, candidate)
        if absolute.rstrip("/") == page_url.rstrip("/"):
            return
        if absolute not in out:
            out.append(absolute)

    for candidate in (extract.amp_url, extract.print_url):
        _add(candidate)
    for feed in extract.feed_urls:
        _add(feed)

    parsed = urlparse(page_url)
    if parsed.scheme in {"http", "https"} and parsed.path:
        path = parsed.path.rstrip("/")
        if not _AMP_HINT.search(page_url):
            _add(urlunparse(parsed._replace(path=f"{path}/amp")))
            _add(urlunparse(parsed._replace(path=f"{path}.amp")))
            _add(urlunparse(parsed._replace(path=f"{path}/amp.html")))
            # Query-flag AMP used by some publishers.
            q = dict(parse_qsl(parsed.query, keep_blank_values=True))
            if "amp" not in q and "outputType" not in q:
                q["amp"] = "1"
                _add(urlunparse(parsed._replace(query=urlencode(q))))
    return out[:8]


def looks_like_feed(body: str, content_type: str = "") -> bool:
    """True when this response is RSS or Atom, not an HTML article."""
    main = (content_type or "").split(";", 1)[0].strip().lower()
    sample = (body or "").lstrip()[:1200].lower()
    if "rss+xml" in main or "atom+xml" in main:
        return True
    if main in {"application/xml", "text/xml", "application/rss+xml"}:
        return "<rss" in sample or "<feed" in sample
    return sample.startswith("<?xml") and ("<rss" in sample or "<feed" in sample)


def parse_feed(xml: str, *, page_url: str = "", limit: int = 8) -> ArticleExtract:
    """Turn a small RSS/Atom document into article-shaped text."""
    raw = (xml or "").strip()
    if not raw:
        return ArticleExtract(diagnosis="Feed was empty.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return ArticleExtract(diagnosis="Feed XML did not parse.")
    tag = root.tag.lower()
    entries: list[tuple[str, str, str, str]] = []
    title = ""
    if tag.endswith("rss") or tag == "rss":
        channel = root.find("channel")
        if channel is None:
            channel = root
        title = _xml_text(channel.find("title"))
        for item in channel.findall("item")[:limit]:
            entries.append(
                (
                    _xml_text(item.find("title")),
                    _xml_text(item.find("link")),
                    _strip_xml_tags(_xml_text(item.find("description"))),
                    _xml_text(item.find("pubDate")),
                )
            )
    elif tag.endswith("feed"):
        ns = ""
        if root.tag.startswith("{"):
            ns = root.tag.split("}", 1)[0] + "}"
        title = _xml_text(root.find(f"{ns}title"))
        for item in root.findall(f"{ns}entry")[:limit]:
            link_el = item.find(f"{ns}link")
            href = ""
            if link_el is not None:
                href = str(link_el.get("href") or "").strip() or _xml_text(link_el)
            summary = _xml_text(item.find(f"{ns}summary")) or _xml_text(
                item.find(f"{ns}content")
            )
            entries.append(
                (
                    _xml_text(item.find(f"{ns}title")),
                    href,
                    _strip_xml_tags(summary),
                    _xml_text(item.find(f"{ns}updated"))
                    or _xml_text(item.find(f"{ns}published")),
                )
            )
    if not entries:
        return ArticleExtract(title=title, diagnosis="Feed had no entries.")
    lines: list[str] = []
    if title:
        lines.append(f"Feed: {title}")
        lines.append("")
    for item_title, href, summary, when in entries:
        stamp = f"{when} " if when else ""
        lines.append(f"- {stamp}{item_title or href}".strip())
        if summary:
            lines.append(f"  {summary[:400]}")
        if href:
            lines.append(f"  URL: {href}")
    text = "\n".join(lines).strip()
    return ArticleExtract(
        title=title or (urlparse(page_url).netloc if page_url else "Feed"),
        text=text,
        strategy="rss-feed",
        score=_score(text, "rss-feed"),
        canonical_url=page_url,
        word_count=len(text.split()),
    )


def _xml_text(node: ET.Element | None) -> str:
    if node is None or node.text is None:
        return ""
    return " ".join(str(node.text).split()).strip()


def _strip_xml_tags(raw: str) -> str:
    return " ".join(_TAG_RE.sub(" ", raw or "").split()).strip()


def _truncate_at_sentence(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    window = text[:max_chars]
    # Prefer cutting after a sentence end in the last 20% of the window.
    floor = int(max_chars * 0.8)
    best = -1
    for match in re.finditer(r"[.!?][\"')\]]?\s", window):
        if match.end() >= floor:
            best = match.end()
    if best > floor:
        return window[:best].rstrip(), True
    # Fall back to last whitespace so we don't bisect a word.
    space = window.rfind(" ")
    if space > floor:
        return window[:space].rstrip() + "…", True
    return window.rstrip() + "…", True
