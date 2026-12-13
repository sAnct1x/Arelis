"""Embedded JavaScript snippets and DOM helpers for PlaywrightDriver."""

from __future__ import annotations

from typing import Any

from arelis.browser.driver_types import GLOW_S
from arelis.browser.hold import cooperative_wait

SETTLE_HAS_RESULT_JS = r"""() => {
  const root = document.querySelector('main, [role="main"], #content, ytd-app')
    || document.body;
  if (!root) return false;
  const links = root.querySelectorAll('a[href]');
  for (const a of links) {
    const href = a.href || '';
    const text = (a.innerText || a.getAttribute('aria-label') || '').trim();
    if (href.startsWith('http') && text.length >= 4
        && !/^(go to channel|subscribe)\b/i.test(text)
        && !/(?:youtube\.com|youtu\.be)\/(?:channel\/|@|c\/|user\/|results)/i.test(href)
        && (!(href.toLowerCase().includes('youtube.com') || href.toLowerCase().includes('youtu.be'))
            || href.toLowerCase().includes('/watch')
            || href.toLowerCase().includes('/shorts/'))) {
      const host = a.closest(
        'header, nav, footer, [role="banner"], [role="navigation"], [role="contentinfo"]'
      );
      if (!host) return true;
    }
  }
  return false;
}"""

WALL_SIGNALS_JS = """() => {
  const text = ((document.body && document.body.innerText) || '').slice(0, 2500);
  return {
    url: location.href,
    title: document.title || '',
    heading: ((document.querySelector('h1') || {}).innerText || '')
      .trim().slice(0, 120),
    recaptcha: !!(document.querySelector(
      'iframe[src*="recaptcha"], .g-recaptcha, [data-sitekey]'
    )),
    hcaptcha: !!(document.querySelector(
      'iframe[src*="hcaptcha"], .h-captcha'
    )),
    turnstile: !!(document.querySelector(
      'iframe[src*="challenges.cloudflare"], .cf-turnstile'
    )),
    password: !!(document.querySelector('input[type="password"]')),
    otp: !!(document.querySelector(
      'input[autocomplete*="one-time"], input[name*="otp"]'
    )),
    card: !!(document.querySelector(
      'input[autocomplete*="cc-"], input[name*="cardnumber"]'
    )),
    text: text,
  };
}"""

READ_PAGE_JS = """() => {
  const root = document.querySelector('main, article, [role="main"]')
    || document.body;
  const clone = root ? root.cloneNode(true) : null;
  if (clone) {
    clone.querySelectorAll(
      'script, style, noscript, svg, nav, footer, [hidden], [aria-hidden="true"]'
    ).forEach((el) => el.remove());
    clone.querySelectorAll('table').forEach((tbl) => {
      const rows = [];
      tbl.querySelectorAll('tr').forEach((tr) => {
        const cells = [];
        tr.querySelectorAll('th, td').forEach((cell) => {
          cells.push((cell.innerText || '').replace(/\\s+/g, ' ').trim());
        });
        if (cells.some((c) => c.length > 0)) {
          rows.push('| ' + cells.join(' | ') + ' |');
        }
      });
      if (rows.length > 0) {
        const pre = document.createElement('div');
        pre.textContent = '\\n' + rows.join('\\n') + '\\n';
        tbl.replaceWith(pre);
      }
    });
  }
  const text = ((clone && (clone.innerText || clone.textContent)) || '')
    .replace(/\\u00a0/g, ' ');
  return {
    title: document.title || '',
    url: location.href,
    heading: ((document.querySelector('h1') || {}).innerText || '')
      .trim().slice(0, 160),
    text: text,
  };
}"""

SCROLL_FALLBACK_JS = """([dx, dy]) => {
  const bX = window.scrollX, bY = window.scrollY;
  window.scrollBy(dx, dy);
  if (window.scrollX !== bX || window.scrollY !== bY) return;
  const canScroll = (el) => {
    if (!el || el === document.body || el === document.documentElement) {
      return false;
    }
    const st = window.getComputedStyle(el);
    const oy = st.overflowY;
    const ox = st.overflowX;
    if (dy !== 0 && (oy === 'auto' || oy === 'scroll' || oy === 'overlay')
        && el.scrollHeight > el.clientHeight + 4) return true;
    if (dx !== 0 && (ox === 'auto' || ox === 'scroll' || ox === 'overlay')
        && el.scrollWidth > el.clientWidth + 4) return true;
    return false;
  };
  let cur = document.activeElement;
  while (cur && cur !== document.body) {
    if (canScroll(cur)) { cur.scrollBy(dx, dy); return; }
    cur = cur.parentElement;
  }
  let best = null;
  let bestArea = 0;
  const sel = 'main, [role="main"], div, section, ul, article';
  for (const el of document.querySelectorAll(sel)) {
    if (!canScroll(el)) continue;
    const r = el.getBoundingClientRect();
    const area = r.width * r.height;
    if (area > bestArea) { bestArea = area; best = el; }
  }
  if (best) best.scrollBy(dx, dy);
}"""

PAGE_NEEDLES_JS = """() => {
  const heading = ((document.querySelector('h1') || {}).innerText || '')
    .trim().slice(0, 120);
  const text = ((document.body && document.body.innerText) || '')
    .slice(0, 2500);
  return {
    url: location.href,
    title: document.title || '',
    heading,
    text,
  };
}"""


async def _glow_ref(page: Any, ref: str) -> bool:
    """Outline the target in-page. No wait when GLOW_S is 0."""
    if GLOW_S <= 0:
        return False
    try:
        ok = await page.evaluate(
            """(ref) => {
              const el = document.querySelector('[data-arelis-ref="' + ref + '"]');
              if (!el) return false;
              el.scrollIntoView({block: 'center', inline: 'nearest'});
              el.style.setProperty('outline', '3px solid #5ad4ff', 'important');
              el.style.setProperty('outline-offset', '2px', 'important');
              return true;
            }""",
            ref,
        )
    except Exception:
        return False
    if ok and GLOW_S > 0:
        await cooperative_wait(GLOW_S)
    return bool(ok)


async def _glow_xy(page: Any, x: float, y: float) -> bool:
    """Dot the pixel target in-page. No wait when GLOW_S is 0."""
    if GLOW_S <= 0:
        return False
    try:
        ok = await page.evaluate(
            """([x, y]) => {
              let mark = document.getElementById('arelis-xy-glow');
              if (!mark) {
                mark = document.createElement('div');
                mark.id = 'arelis-xy-glow';
                mark.style.cssText = (
                  'position:fixed;width:16px;height:16px;margin:-8px 0 0 -8px;'
                  + 'border:2px solid #5ad4ff;border-radius:50%;'
                  + 'pointer-events:none;z-index:' + (0x7fffffff) + ';'
                );
                document.documentElement.appendChild(mark);
              }
              mark.style.left = x + 'px';
              mark.style.top = y + 'px';
              return true;
            }""",
            [float(x), float(y)],
        )
    except Exception:
        ok = False
    if GLOW_S > 0:
        await cooperative_wait(GLOW_S)
    return bool(ok)


async def _page_heading(page: Any) -> str:
    try:
        text = await page.evaluate(
            """() => ((document.querySelector('h1') || {}).innerText || '')
              .trim().slice(0, 120)"""
        )
    except Exception:
        return ""
    return str(text or "").strip()
