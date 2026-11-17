"""Page fetcher for OutreachAgent research (Build 5.0). Deliberately dumb and bounded.

* public http(s) URLs only, no credentials, no cookies, one GET each, 10 s, 400 kB cap
* HTML → text (tags stripped, scripts/styles dropped, mailto: addresses kept as text) — the agent
  never sees markup, and every e-mail it may propose must appear in this text
* never raises: an unreachable page becomes {url, text: "", error}
This is the ONLY network path in the outreach chair, and it only reads.
"""
from __future__ import annotations

import html
import re

MAX_BYTES = 400_000
TIMEOUT_S = 10.0
_BLOCK = re.compile(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", re.S | re.I)
_MAILTO = re.compile(r'href=["\']mailto:([^"\'?]+)', re.I)
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")


def html_to_text(raw: str) -> str:
    mails = _MAILTO.findall(raw)
    txt = _BLOCK.sub(" ", raw)
    txt = re.sub(r"<br\s*/?>|</(p|div|li|tr|h\d)>", "\n", txt, flags=re.I)
    txt = _TAG.sub(" ", txt)
    txt = html.unescape(txt)
    txt = _WS.sub(" ", txt)
    txt = re.sub(r"\n\s*\n+", "\n", txt).strip()
    if mails:
        txt += "\n" + " ".join(sorted(set(mails)))
    return txt


def fetch_pages(urls: list[str]) -> list[dict]:
    out = []
    for url in urls[:5]:
        u = str(url).strip()
        if not re.match(r"^https?://", u):
            out.append({"url": u, "text": "", "error": "only http(s) URLs"})
            continue
        try:
            import httpx
            r = httpx.get(u, timeout=TIMEOUT_S, follow_redirects=True, headers={"User-Agent": "nansen-outreach/1.0 (student research; read-only)"})
            body = r.text[:MAX_BYTES]
            out.append({"url": str(r.url), "text": html_to_text(body), "status": r.status_code})
        except Exception as exc:  # noqa: BLE001 — fetch failures are data, not crashes
            out.append({"url": u, "text": "", "error": str(exc)[:200]})
    return out
