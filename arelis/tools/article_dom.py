"""DOM cleaning, metadata extraction, scoring, and diagnosis for article extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup, NavigableString, Tag

from arelis.tools.html_text import thin_readable

_NOISE_TAGS = (
    "script",
    "style",
    "noscript",
    "svg",
    "iframe",
    "form",
    "nav",
    "footer",
    "header",
    "aside",
    "button",
)
_NOISE_ATTR = re.compile(
    r"(nav|menu|sidebar|footer|header|cookie|consent|banner|promo|share|"
    r"social|comment|related|recommend|advert|sponsor|modal|popup|subscribe|"
    r"newsletter|breadcrumb|toolbar|byline-tools)",
    re.I,
)
_PAYWALL_MARKERS = (
    "subscribe to continue",
    "subscription required",
    "create a free account",
    "sign in to read",
    "sign in to continue",
    "already a subscriber",
    "metered paywall",
    "for subscribers only",
    "this article is for subscribers",
    "register to continue",
    "become a member to read",
    "members only",
)
_CHALLENGE_MARKERS = (
    "just a moment",
    "attention required",
    "checking your browser",
    "cf-browser-verification",
    "enable javascript and cookies",
    "please enable cookies",
    "captcha",
    "verify you are human",
)
_BOILERPLATE_LINE = re.compile(
    r"^(share this|share on|follow us|sign up for|subscribe to our|"
    r"advertisement|skip to (content|main)|cookie (policy|settings)|"
    r"we use cookies|accept (all )?cookies|newsletter|"
    r"read more:?|related (stories|articles)|most (read|popular)|"
    r"log ?in|sign ?in|create (an )?account)\b",
    re.I,
)
_PRINT_HINT = re.compile(r"(print|printable|printview)", re.I)
_TAG_RE = re.compile(r"<[^>]+>")


@dataclass
class ArticleExtract:
    title: str = ""
    text: str = ""
    byline: str = ""
    published: str = ""
    site: str = ""
    description: str = ""
    strategy: str = ""
    score: float = 0.0
    diagnosis: str = ""  # set when extraction is weak
    amp_url: str = ""
    print_url: str = ""
    canonical_url: str = ""
    feed_urls: list[str] = field(default_factory=list)
    outbound: list[tuple[str, str]] = field(default_factory=list)  # (text, url)
    word_count: int = 0

    @property
    def ok(self) -> bool:
        return not thin_readable(self.text) and self.score >= 40.0


@dataclass
class _Meta:
    title: str = ""
    description: str = ""
    byline: str = ""
    published: str = ""
    site: str = ""
    amp_url: str = ""
    print_url: str = ""
    canonical_url: str = ""
    feed_urls: list[str] = field(default_factory=list)


def _pack(
    meta: _Meta,
    *,
    title: str,
    text: str,
    strategy: str,
    score: float,
    outbound: list[tuple[str, str]] | None = None,
    byline: str | None = None,
    published: str | None = None,
) -> ArticleExtract:
    return ArticleExtract(
        title=title,
        text=_scrub_boilerplate(_normalize_ws(text)),
        byline=byline if byline is not None else meta.byline,
        published=published if published is not None else meta.published,
        site=meta.site,
        description=meta.description,
        strategy=strategy,
        score=score,
        amp_url=meta.amp_url,
        print_url=meta.print_url,
        canonical_url=meta.canonical_url,
        feed_urls=list(meta.feed_urls),
        outbound=outbound or [],
        word_count=len(text.split()),
    )


def _meta_content(soup: BeautifulSoup, *keys: str) -> str:
    for key in keys:
        tag = soup.find("meta", attrs={"property": key}) or soup.find(
            "meta", attrs={"name": key}
        )
        if tag and tag.get("content"):
            return str(tag["content"]).strip()
    return ""


def _meta_bundle(soup: BeautifulSoup, *, base_url: str) -> _Meta:
    title = _meta_content(soup, "og:title", "twitter:title")
    if not title and soup.title and soup.title.string:
        title = soup.title.string.strip()
    description = _meta_content(
        soup, "og:description", "twitter:description", "description"
    )
    byline = _meta_content(soup, "author", "article:author", "og:article:author")
    published = _meta_content(
        soup,
        "article:published_time",
        "og:article:published_time",
        "pubdate",
        "publishdate",
        "date",
    )
    site = _meta_content(soup, "og:site_name", "application-name")
    amp = ""
    amp_link = soup.find("link", rel=lambda v: v and "amphtml" in str(v).lower())
    if amp_link and amp_link.get("href"):
        amp = urljoin(base_url, str(amp_link["href"]).strip())
    print_url = ""
    for link in soup.find_all("a", href=True):
        href = str(link.get("href") or "")
        label = link.get_text(" ", strip=True)
        if _PRINT_HINT.search(href) or _PRINT_HINT.search(label):
            print_url = urljoin(base_url, href)
            break
    canonical = ""
    canon = soup.find("link", rel=lambda v: v and "canonical" in str(v).lower())
    if canon and canon.get("href"):
        canonical = urljoin(base_url, str(canon["href"]).strip())
    feed_urls: list[str] = []
    for link in soup.find_all("link", href=True):
        rel = link.get("rel")
        rel_text = " ".join(rel) if isinstance(rel, list) else str(rel or "")
        typ = str(link.get("type") or "").lower()
        if "alternate" not in rel_text.lower():
            continue
        if "rss+xml" not in typ and "atom+xml" not in typ:
            continue
        href = str(link.get("href") or "").strip()
        if href:
            absolute = urljoin(base_url, href)
            if absolute not in feed_urls:
                feed_urls.append(absolute)
    return _Meta(
        title=title,
        description=description,
        byline=byline,
        published=published,
        site=site,
        amp_url=amp,
        print_url=print_url,
        canonical_url=canonical,
        feed_urls=feed_urls,
    )


def _looks_noisy(node: Tag) -> bool:
    if not isinstance(node, Tag):
        return False
    attrs = getattr(node, "attrs", None) or {}
    classes = attrs.get("class") or []
    if isinstance(classes, str):
        classes = [classes]
    identity = " ".join(
        filter(
            None,
            [
                " ".join(str(c) for c in classes),
                str(attrs.get("id") or ""),
                str(attrs.get("role") or ""),
            ],
        )
    )
    return bool(_NOISE_ATTR.search(identity))


def _strip_noise(node: Tag) -> Tag:
    clone = BeautifulSoup(str(node), "lxml")
    root = clone.body or clone
    for tag in list(root.find_all(_NOISE_TAGS)):
        if isinstance(tag, Tag):
            tag.decompose()
    # Snapshot first — decomposing while iterating can leave half-dead tags.
    noisy = [
        tag
        for tag in root.find_all(True)
        if isinstance(tag, Tag) and _looks_noisy(tag)
    ]
    for tag in noisy:
        tag.decompose()
    return root  # type: ignore[return-value]


def _node_text(node: Tag | BeautifulSoup) -> str:
    cleaned = _strip_noise(node) if isinstance(node, Tag) else node
    parts: list[str] = []
    for child in cleaned.descendants:
        if isinstance(child, NavigableString):
            parent = child.parent
            if parent and parent.name in _NOISE_TAGS:
                continue
            chunk = str(child).strip()
            if chunk:
                parts.append(chunk)
        elif isinstance(child, Tag) and child.name in {"p", "br", "li", "h1", "h2", "h3"}:
            parts.append("\n")
    text = _normalize_ws(" ".join(parts))
    text = re.sub(r"\n{3,}", "\n\n", text)
    return _scrub_boilerplate(text.strip())


def _normalize_ws(text: str) -> str:
    text = text.replace("\xa0", " ").replace("\u200b", "")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip()


def _scrub_boilerplate(text: str) -> str:
    kept: list[str] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            if kept and kept[-1] != "":
                kept.append("")
            continue
        if _BOILERPLATE_LINE.search(stripped) and len(stripped) < 120:
            continue
        kept.append(stripped)
    # Collapse accidental blank runs.
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return out


def _nearest_heading(node: Tag) -> str:
    for tag in node.find_all(["h1", "h2"], limit=3):
        text = tag.get_text(" ", strip=True)
        if text:
            return text
    prev = node.find_previous(["h1", "h2"])
    if prev:
        return prev.get_text(" ", strip=True)
    return ""


def _outbound_links(
    node: Tag | BeautifulSoup | None, base_url: str, *, limit: int
) -> list[tuple[str, str]]:
    if node is None:
        return []
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    base_host = urlparse(base_url).netloc.lower().removeprefix("www.")
    for link in node.find_all("a", href=True):
        href = str(link.get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:")):
            continue
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in {"http", "https"}:
            continue
        host = parsed.netloc.lower().removeprefix("www.")
        label = link.get_text(" ", strip=True)
        if len(label) < 4 and host == base_host:
            continue
        if absolute in seen:
            continue
        seen.add(absolute)
        out.append((label, absolute))
        if len(out) >= limit:
            break
    return out


def _score(text: str, strategy: str) -> float:
    text = text.strip()
    if not text:
        return 0.0
    words = text.split()
    sentences = max(1, text.count(". ") + text.count("? ") + text.count("! "))
    score = len(text) * 0.05 + len(words) * 0.15 + sentences * 4.0
    if strategy == "json-ld":
        score += 40.0
    elif strategy == "microdata":
        score += 35.0
    elif strategy in {
        "article-tag",
        "main-tag",
        "role-main",
        "article-body",
        "story-body",
        "mediawiki",
        "rich-text-body",
        "testid-body",
        "article-body-bem",
    }:
        score += 30.0
    elif strategy == "paragraph-lattice":
        score += 28.0
    elif strategy == "density":
        score += 20.0
    elif strategy == "noscript":
        score += 18.0
    elif strategy == "og-description":
        score += 25.0
    elif strategy == "rss-feed":
        score += 32.0
    elif strategy == "full-body":
        score -= 15.0
    # Penalize nav-ish dumps heavy on pipes / short tokens.
    short = sum(1 for w in words if len(w) <= 2)
    if words and short / len(words) > 0.35:
        score *= 0.6
    return score


def _diagnose(html: str, text: str) -> str:
    blob = f"{html[:8000]}\n{text}".lower()
    if any(m in blob for m in _CHALLENGE_MARKERS):
        return (
            "Page looks like a bot-check or cookie wall. "
            "Try another source, or open the URL in a browser yourself."
        )
    if any(m in blob for m in _PAYWALL_MARKERS):
        return (
            "Page looks paywalled or subscriber-only. "
            "The visible teaser may be all that loaded. Try AMP if offered, "
            "or a different outlet covering the same story."
        )
    if thin_readable(text):
        return (
            "Almost no readable HTML text, likely a JavaScript app shell. "
            "Scrape cannot run site JS. Prefer a different URL, an AMP/print "
            "link if available, or browser(action=open) with this URL. "
            "Do not invent what the page says."
        )
    return (
        "Extraction was weak (nav noise or short body). "
        "Try a different URL for the same story."
    )
