"""Extraction strategies (JSON-LD, microdata, semantic roots, lattice, density, noscript)."""

from __future__ import annotations

import html as html_lib
import json
import re
from typing import Any

from bs4 import BeautifulSoup, Tag

from arelis.tools.article_dom import (
    _BOILERPLATE_LINE,
    _TAG_RE,
    ArticleExtract,
    _looks_noisy,
    _Meta,
    _nearest_heading,
    _node_text,
    _normalize_ws,
    _outbound_links,
    _pack,
    _score,
)

# Pull ld+json from the raw markup — a soup parse will eat <p> inside the JSON.
_LD_JSON_RE = re.compile(
    r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
    re.I | re.S,
)


def _unwrap_html_fragment(raw: str) -> str:
    """JSON-LD articleBody is often HTML; peel tags without inventing prose."""
    text = html_lib.unescape(raw or "").strip()
    if "<" not in text:
        return _normalize_ws(text)
    frag = BeautifulSoup(text, "lxml")
    for tag in frag(["script", "style"]):
        tag.decompose()
    plain = frag.get_text("\n", strip=True)
    if len(plain) < 40:
        plain = _TAG_RE.sub(" ", text)
    return _normalize_ws(plain)


def _from_json_ld(html: str, meta: _Meta) -> ArticleExtract | None:
    blobs: list[dict[str, Any]] = []
    for match in _LD_JSON_RE.finditer(html or ""):
        raw = html_lib.unescape(match.group(1)).strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Trailing commas / multi-object dumps — salvage first object.
            try:
                data = json.loads(raw.rstrip().rstrip(","))
            except json.JSONDecodeError:
                continue
        if isinstance(data, list):
            blobs.extend(x for x in data if isinstance(x, dict))
        elif isinstance(data, dict):
            if isinstance(data.get("@graph"), list):
                blobs.extend(x for x in data["@graph"] if isinstance(x, dict))
            else:
                blobs.append(data)

    best: ArticleExtract | None = None
    for item in blobs:
        types = item.get("@type") or ""
        if isinstance(types, list):
            type_l = " ".join(str(t).lower() for t in types)
        else:
            type_l = str(types).lower()
        if not any(
            key in type_l
            for key in ("article", "newsarticle", "blogposting", "report", "techarticle")
        ):
            continue
        body = _unwrap_html_fragment(
            str(item.get("articleBody") or item.get("text") or item.get("description") or "")
        )
        # Structured data is already curated — accept shorter bodies than DOM peels.
        if len(body) < 60:
            continue
        title = str(item.get("headline") or item.get("name") or meta.title or "").strip()
        author = item.get("author")
        byline = meta.byline
        if isinstance(author, dict):
            byline = str(author.get("name") or byline)
        elif isinstance(author, list) and author:
            names = [
                str(a.get("name") if isinstance(a, dict) else a).strip()
                for a in author
            ]
            byline = ", ".join(n for n in names if n) or byline
        elif isinstance(author, str):
            byline = author
        published = str(
            item.get("datePublished") or item.get("dateCreated") or meta.published or ""
        )
        cand = _pack(
            meta,
            title=title,
            text=body,
            strategy="json-ld",
            score=_score(body, "json-ld") + 25.0,
            byline=byline,
            published=published,
        )
        if best is None or cand.score > best.score:
            best = cand
    return best


def _from_microdata(
    soup: BeautifulSoup, meta: _Meta, *, base_url: str
) -> ArticleExtract | None:
    nodes = soup.find_all(True, attrs={"itemprop": re.compile(r"articleBody|text", re.I)})
    best: ArticleExtract | None = None
    for node in nodes:
        if not isinstance(node, Tag):
            continue
        text = _node_text(node)
        if len(text) < 80:
            continue
        cand = _pack(
            meta,
            title=meta.title or _nearest_heading(node) or "",
            text=text,
            strategy="microdata",
            score=_score(text, "microdata") + 20.0,
            outbound=_outbound_links(node, base_url, limit=8),
        )
        if best is None or cand.score > best.score:
            best = cand
    return best


def _semantic_roots(soup: BeautifulSoup) -> list[tuple[Tag, str]]:
    roots: list[tuple[Tag, str]] = []
    for selector, label in (
        ("article", "article-tag"),
        ("main", "main-tag"),
        ("[role=main]", "role-main"),
        ("#content", "id-content"),
        ("#mw-content-text", "mediawiki"),
        (".post-content", "post-content"),
        (".article-body", "article-body"),
        (".entry-content", "entry-content"),
        (".story-body", "story-body"),
        (".RichTextArticleBody", "rich-text-body"),
        ("[data-testid='article-body']", "testid-body"),
        (".article__body", "article-body-bem"),
    ):
        for node in soup.select(selector):
            if isinstance(node, Tag):
                roots.append((node, label))
    return roots


def _from_paragraph_lattice(
    soup: BeautifulSoup, meta: _Meta, *, base_url: str
) -> ArticleExtract | None:
    """Longest run of consecutive prose paragraphs under one parent.

    Many blogs never wrap content in ``<article>``; they just stack ``<p>``
    tags. Density scoring often picks a comments widget instead. Walking
    sibling paragraphs finds the actual essay.
    """
    body = soup.body
    if body is None:
        return None
    best_text = ""
    best_parent: Tag | None = None
    for parent in body.find_all(["div", "section", "article", "main", "td"]):
        if not isinstance(parent, Tag) or _looks_noisy(parent):
            continue
        # Direct-ish children paragraphs (and p wrapped in one level).
        paras: list[str] = []
        for child in parent.children:
            if not isinstance(child, Tag):
                continue
            target = child if child.name == "p" else None
            if target is None and child.name in {"div", "section"}:
                only_p = [c for c in child.children if isinstance(c, Tag)]
                if len(only_p) == 1 and only_p[0].name == "p":
                    target = only_p[0]
            if target is None or target.name != "p":
                if paras and len(" ".join(paras)) >= 200:
                    break  # lattice broken
                paras = []
                continue
            chunk = target.get_text(" ", strip=True)
            if len(chunk) < 40:
                continue
            if _BOILERPLATE_LINE.search(chunk):
                continue
            paras.append(chunk)
        text = _normalize_ws("\n\n".join(paras))
        if len(text) > len(best_text):
            best_text = text
            best_parent = parent
    if len(best_text) < 200:
        return None
    return _pack(
        meta,
        title=meta.title or (best_parent and _nearest_heading(best_parent)) or "",
        text=best_text,
        strategy="paragraph-lattice",
        score=_score(best_text, "paragraph-lattice") + 15.0,
        outbound=_outbound_links(best_parent, base_url, limit=8) if best_parent else [],
    )


def _from_density(
    soup: BeautifulSoup, meta: _Meta, *, base_url: str
) -> ArticleExtract | None:
    body = soup.body
    if body is None:
        return None
    best_node: Tag | None = None
    best_score = 0.0
    for node in body.find_all(["div", "section", "article", "main", "td"]):
        if not isinstance(node, Tag):
            continue
        if _looks_noisy(node):
            continue
        text = _node_text(node)
        if len(text) < 200:
            continue
        paras = text.count(". ") + text.count("? ") + text.count("! ")
        link_text = sum(len(a.get_text(" ", strip=True)) for a in node.find_all("a"))
        density = (len(text) - link_text * 0.8) / max(1, len(list(node.descendants)))
        score = len(text) * 0.02 + paras * 8.0 + density * 40.0
        if score > best_score:
            best_score = score
            best_node = node
    if best_node is None:
        return None
    text = _node_text(best_node)
    return _pack(
        meta,
        title=meta.title or _nearest_heading(best_node) or "",
        text=text,
        strategy="density",
        score=_score(text, "density"),
        outbound=_outbound_links(best_node, base_url, limit=8),
    )


def _from_noscript(
    soup: BeautifulSoup, meta: _Meta, *, base_url: str
) -> ArticleExtract | None:
    """Some publishers dump the real article into ``<noscript>`` for crawlers."""
    chunks: list[str] = []
    for tag in soup.find_all("noscript"):
        raw = tag.decode_contents() if hasattr(tag, "decode_contents") else str(tag)
        if "<" in raw:
            inner = BeautifulSoup(raw, "lxml")
            text = _node_text(inner)
        else:
            text = _normalize_ws(tag.get_text(" ", strip=True))
        if len(text) >= 120:
            chunks.append(text)
    if not chunks:
        return None
    text = max(chunks, key=len)
    return _pack(
        meta,
        title=meta.title,
        text=text,
        strategy="noscript",
        score=_score(text, "noscript") + 10.0,
    )


def _merge_unique_paragraphs(primary: ArticleExtract, secondary: ArticleExtract) -> ArticleExtract:
    """Keep primary prose; append secondary paragraphs that add new sentences."""
    secondary_paras = [p.strip() for p in re.split(r"\n\s*\n", secondary.text) if p.strip()]
    if not secondary_paras:
        return primary
    primary_blob = primary.text.lower()
    extras: list[str] = []
    for para in secondary_paras:
        if len(para) < 80:
            continue
        # Fingerprint: first 60 chars of normalized para.
        tip = re.sub(r"\s+", " ", para.lower())[:60]
        if tip and tip in primary_blob:
            continue
        extras.append(para)
        if len(extras) >= 4:
            break
    if not extras:
        return primary
    merged_text = primary.text.rstrip() + "\n\n" + "\n\n".join(extras)
    strategy = f"{primary.strategy}+{secondary.strategy}"
    return ArticleExtract(
        title=primary.title or secondary.title,
        text=merged_text,
        byline=primary.byline or secondary.byline,
        published=primary.published or secondary.published,
        site=primary.site or secondary.site,
        description=primary.description or secondary.description,
        strategy=strategy,
        score=_score(merged_text, primary.strategy.split("+")[0]) + 8.0,
        amp_url=primary.amp_url or secondary.amp_url,
        print_url=primary.print_url or secondary.print_url,
        canonical_url=primary.canonical_url or secondary.canonical_url,
        feed_urls=list(primary.feed_urls or secondary.feed_urls),
        outbound=(primary.outbound or secondary.outbound)[:8],
        word_count=len(merged_text.split()),
    )
