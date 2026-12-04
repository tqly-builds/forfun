from __future__ import annotations
import re
import unicodedata
from difflib import SequenceMatcher
LEGAL_SUFFIXES = {'inc', 'incorporated', 'llc', 'l l c', 'corp', 'corporation', 'co', 'company', 'ltd', 'limited', 'lp', 'llp', 'pc', 'pllc', 'plc', 'pa', 'na', 'the', 'dba', 'usa', 'us', 'america', 'of', 'and'}
GENERIC_WORDS = {'technologies', 'technology', 'tech', 'labs', 'lab', 'systems', 'software', 'solutions', 'services', 'group', 'holdings', 'international', 'global', 'consulting', 'partners', 'enterprises', 'industries', 'health', 'ai', 'io', 'hq', 'app', 'apps', 'digital', 'data', 'networks', 'studio', 'studios'}
MIN_SINGLE_TOKEN_LEN = 4
SIZE_RANK = {'1 to 4': 1, '5 to 9': 2, '10 to 19': 3, '20 to 99': 4, '100 to 499': 5, '500 to 999': 6, '1,000 to 2,499': 7, '2,500 to 4,999': 8, '5,000 to 9,999': 9, '10,000 and over': 10}

def _ascii(s: str) -> str:
    return unicodedata.normalize('NFKD', s).encode('ascii', 'ignore').decode()

def tokens(name: str) -> list[str]:
    s = _ascii(name or '').lower().replace('&', ' and ')
    s = re.sub("[’'`]", '', s)
    s = re.sub('[^a-z0-9]+', ' ', s)
    toks = s.split()
    joined = ' '.join(toks).replace('l l c', 'llc').replace('l p', 'lp')
    return [t for t in joined.split() if t not in LEGAL_SUFFIXES]

def normalize(name: str) -> str:
    return ' '.join(tokens(name))

def slug_candidates(name: str, max_n: int=3) -> list[str]:
    toks = tokens(name)
    if not toks:
        return []
    out: list[str] = []

    def add(s: str) -> None:
        if s and len(s) >= 2 and (s not in out):
            out.append(s)
    add(''.join(toks))
    if len(toks) > 1:
        add('-'.join(toks))
    core = [t for t in toks if t not in GENERIC_WORDS]
    if core and core != toks:
        add(''.join(core))
    if len(toks) > 1 and len(toks[0]) >= MIN_SINGLE_TOKEN_LEN and (toks[0] not in GENERIC_WORDS):
        add(toks[0])
    return out[:max_n]

def is_strict_slug(name: str, slug: str) -> bool:
    toks = tokens(name)
    return slug in (''.join(toks), '-'.join(toks))

def name_similarity(a: str, b: str) -> float:
    na, nb = (normalize(a), normalize(b))
    if not na or not nb:
        return 0.0
    if na == nb or na.replace(' ', '') == nb.replace(' ', ''):
        return 1.0
    ratio = SequenceMatcher(None, na, nb).ratio()
    ta, tb = (set(na.split()), set(nb.split()))
    overlap = len(ta & tb) / min(len(ta), len(tb))
    return max(ratio, overlap if min(len(ta), len(tb)) > 0 else 0)

def names_match(a: str, b: str, threshold: float=0.85) -> bool:
    return name_similarity(a, b) >= threshold
