from __future__ import annotations
import re
from urllib.parse import urljoin, urlparse
import httpx
from .ats import ADAPTERS, parse_board_url
_URL = re.compile('(?:href|src|action|data-src)\\s*=\\s*["\']([^"\'#]+)', re.I)
_ABS = re.compile('https?://[A-Za-z0-9.-]+\\.[a-z]{2,}[^\\s"\\\'<>)\\\\]*', re.I)
_ROLES = re.compile('(open[- ]?roles|openings|positions|jobs|careers?|join[- ]us|search)', re.I)
_JSONLD = re.compile('"@type"\\s*:\\s*"JobPosting"', re.I)

def _scan(base: str, html: str) -> tuple[tuple[str, str | None] | None, list[str]]:
    cands = [urljoin(base, m) for m in _URL.findall(html)] + _ABS.findall(html)
    best = None
    for u in cands:
        p = parse_board_url(u)
        if p and p[1] and (p[0] in ADAPTERS):
            return (p, [])
        best = best or (p if p else None)
    host = urlparse(base).hostname
    hops = [u for u in cands if urlparse(u).hostname == host and _ROLES.search(urlparse(u).path or '')]
    return (best, list(dict.fromkeys(hops))[:3])

async def detect(client: httpx.AsyncClient, url: str) -> dict:
    r = await client.get(url if '://' in url else 'https://' + url, follow_redirects=True)
    final = str(r.url)
    direct = parse_board_url(final)
    if direct and direct[1] and (direct[0] in ADAPTERS):
        return {'ats': direct[0], 'slug': direct[1], 'supported': True, 'url': final}
    found, hops = _scan(final, r.text)
    seen_jsonld = bool(_JSONLD.search(r.text))
    for h in hops:
        if found and found[1] and (found[0] in ADAPTERS):
            break
        try:
            r2 = await client.get(h, follow_redirects=True)
        except httpx.HTTPError:
            continue
        direct = parse_board_url(str(r2.url))
        f2, _ = (direct, []) if direct else _scan(str(r2.url), r2.text)
        seen_jsonld = seen_jsonld or bool(_JSONLD.search(r2.text))
        if f2 and (not found or (f2[1] and f2[0] in ADAPTERS)):
            found = f2
    if found:
        return {'ats': found[0], 'slug': found[1], 'supported': bool(found[1] and found[0] in ADAPTERS), 'url': final}
    return {'ats': 'jsonld' if seen_jsonld else 'unknown', 'slug': None, 'supported': False, 'url': final}
