from __future__ import annotations
import json
import os
import sqlite3
from collections import Counter
from urllib.parse import urlparse
from .ats import ADAPTERS, parse_board_url
from .db import now
from .normalize import normalize, tokens
MIN_SLUG = 5

def read_seed_dir(path: str) -> list[tuple[str, str, str | None]]:
    out: list[tuple[str, str, str | None]] = []
    for ats_name, fname in (('workday', 'workday.json'), ('icims', 'icims.json'), ('bamboohr', 'bamboohr.json'), ('paylocity', 'paylocity.json')):
        fp = os.path.join(path, fname)
        if not os.path.exists(fp):
            continue
        with open(fp, encoding='utf-8') as f:
            rows = json.load(f)
        for r in rows:
            if isinstance(r, dict):
                if r.get('guid'):
                    out.append((ats_name, r['guid'], r.get('name')))
            elif isinstance(r, str) and r.strip():
                out.append((ats_name, r.strip(), None))
    fp = os.path.join(path, 'cc_tenants.json')
    if os.path.exists(fp):
        out.extend(read_tenants_file(fp))
    return out

def read_tenants_file(path: str) -> list[tuple[str, str, str | None]]:
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    return [(ats_name, sl, None) for ats_name, slugs in data.items() if ats_name in ADAPTERS for sl in slugs]

def compact_cc(raw_path: str, out_path: str) -> dict:
    merged: dict[str, set] = {}
    if os.path.exists(out_path):
        with open(out_path, encoding='utf-8') as f:
            merged = {k: set(v) for k, v in json.load(f).items()}
    before = sum((len(v) for v in merged.values()))
    for ats_name, slug, _ in read_cc_file(raw_path):
        merged.setdefault(ats_name, set()).add(slug)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump({k: sorted(v) for k, v in sorted(merged.items())}, f, separators=(',', ':'))
    return {'tenants': sum((len(v) for v in merged.values())), 'added': sum((len(v) for v in merged.values())) - before, **{k: len(v) for k, v in merged.items()}}

def read_cc_file(path: str) -> list[tuple[str, str, str | None]]:
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    data = data.get('urls', data)
    seen, out = (set(), [])
    for urls in data.values():
        for u in urls:
            parsed = parse_board_url(u)
            if parsed and parsed[1] and (parsed[0] in ADAPTERS) and (parsed not in seen):
                seen.add(parsed)
                out.append((parsed[0], parsed[1], None))
    return out

def _tenant_key(ats_name: str, slug: str) -> str:
    key = slug.split('|')[0] if ats_name == 'workday' else slug
    return key.lower().removeprefix('careers-') if ats_name == 'icims' else key.lower()

def run(conn: sqlite3.Connection, boards: list[tuple[str, str, str | None]]) -> dict:
    by_slug: dict[str, tuple[int, int]] = {}
    by_name: dict[str, tuple[int, int]] = {}
    for r in conn.execute('SELECT id, name, dba, size_rank FROM employers'):
        toks = tokens(r['name'])
        if not toks:
            continue
        for key in {''.join(toks), '-'.join(toks)}:
            if len(key) >= MIN_SLUG and (key not in by_slug or r['size_rank'] > by_slug[key][0]):
                by_slug[key] = (r['size_rank'], r['id'])
        nn = normalize(r['name'])
        if len(nn) >= MIN_SLUG and (nn not in by_name or r['size_rank'] > by_name[nn][0]):
            by_name[nn] = (r['size_rank'], r['id'])
    have = {(r[0], r[1]) for r in conn.execute('SELECT ats, slug FROM boards')}
    stats: Counter = Counter()
    for ats_name, slug, company in boards:
        stats[f'{ats_name}:read'] += 1
        if (ats_name, slug) in have:
            stats[f'{ats_name}:already'] += 1
            continue
        hit = by_name.get(normalize(company)) if company else None
        if hit is None:
            hit = by_slug.get(_tenant_key(ats_name, slug))
        if hit is None:
            stats[f'{ats_name}:unmatched'] += 1
            continue
        conn.execute("INSERT OR IGNORE INTO boards(ats,slug,employer_id,board_name,confidence) VALUES(?,?,?,?,'seed')", (ats_name, slug, hit[1], company))
        conn.execute("UPDATE employers SET status='found', next_check_at=NULL, discovery_checked_at=? WHERE id=? AND status != 'found'", (now(), hit[1]))
        have.add((ats_name, slug))
        stats[f'{ats_name}:matched'] += 1
    conn.commit()
    return dict(sorted(stats.items()))
