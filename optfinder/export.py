from __future__ import annotations
import json
import logging
import os
import sqlite3
from datetime import date
import re
from .classify import fingerprint, is_web_url
from .db import now, ts
log = logging.getLogger('export')
MAX_AGE_DAYS = 90
REPOST_GAP_DAYS = 14
_VAGUE_LOC = re.compile('^(\\d+ locations?|multiple locations?|various locations?|remote|us|usa|united states)?$')

def _split_fp(title: str, location: str) -> tuple[str, str]:
    t, _, loc = fingerprint(title, location).partition('|')
    return (t, loc)

def merge_cross_posts(kept: list) -> tuple[list, dict]:
    cards: list = []
    by_key: dict = {}
    alts: dict = {}
    for since, r in kept:
        t, loc = _split_fp(r['title'], r['location'])
        vague = bool(_VAGUE_LOC.match(loc))
        hit = None
        for i in by_key.get((r['eid'], t), []):
            _, p = cards[i]
            if p['ats'] == r['ats'] or any((a['ats'] == r['ats'] for a in alts.get(p['id'], []))):
                continue
            ploc = _split_fp(p['title'], p['location'])[1]
            if loc == ploc or vague or _VAGUE_LOC.match(ploc):
                hit = i
                break
        if hit is None:
            by_key.setdefault((r['eid'], t), []).append(len(cards))
            cards.append((since, r))
            continue
        s0, p = cards[hit]
        if _VAGUE_LOC.match(_split_fp(p['title'], p['location'])[1]) and (not vague):
            cards[hit] = (since if since < s0 else s0, r)
            alts[r['id']] = alts.pop(p['id'], []) + [p]
        else:
            cards[hit] = (min(s0, since), p)
            alts.setdefault(p['id'], []).append(r)
    return (cards, alts)

def open_since(row) -> str:
    return min((d for d in (row['posted_at'], row['orig_seen'], row['first_seen'][:10]) if d))

def _days(a: str, b: str) -> int:
    return (date.fromisoformat(b[:10]) - date.fromisoformat(a[:10])).days

def export(conn: sqlite3.Connection, out_dir: str, include_senior: bool=False, max_age_days: int=MAX_AGE_DAYS, include_clearance: bool=False) -> dict:
    where = ['j.closed_at IS NULL', '(j.us IS NULL OR j.us = 1)', 'b.active = 1']
    if not include_senior:
        where.append("j.level != 'senior'")
    rows = conn.execute(f"SELECT j.*, e.id AS eid FROM jobs j\n            JOIN boards b ON b.ats = j.ats AND b.slug = j.slug\n            JOIN employers e ON e.id = j.employer_id\n            WHERE {' AND '.join(where)}").fetchall()
    today = date.today().isoformat()
    hidden = {'too_old': 0, 'evergreen': 0, 'clearance': 0, 'citizenship': 0}
    kept = []
    for r in rows:
        if not is_web_url(r['url']):
            log.warning('not exporting %s: not an http(s) URL', r['id'])
            continue
        flags = set(filter(None, (r['flags'] or '').split(',')))
        flags |= set(filter(None, (r['desc_flags'] or '').split(',')))
        since = open_since(r)
        if 'evergreen' in flags:
            hidden['evergreen'] += 1
        elif 'clearance' in flags and (not include_clearance):
            hidden['clearance'] += 1
        elif 'citizenship' in flags and (not include_clearance):
            hidden['citizenship'] += 1
        elif max_age_days and _days(since, today) > max_age_days:
            hidden['too_old'] += 1
        else:
            kept.append((since, r))
    kept.sort(key=lambda x: x[0], reverse=True)
    kept, alts = merge_cross_posts(kept)
    kept.sort(key=lambda x: x[0], reverse=True)
    merged_count = sum((len(v) for v in alts.values()))
    rows = [r for _, r in kept]
    since_by_id = {r['id']: s for s, r in kept}
    emp_ids = sorted({r['eid'] for r in rows})
    employers = {}
    for chunk in range(0, len(emp_ids), 900):
        ids = emp_ids[chunk:chunk + 900]
        for e in conn.execute(f"SELECT * FROM employers WHERE id IN ({','.join('?' * len(ids))})", ids):
            employers[e['id']] = {'n': e['name'], 'd': e['dba'] or '', 's': e['size_label'] or '', 'r': e['size_rank'], 'p': e['everify_plus'], 'ev': e['everify']}
    jobs = [{'t': r['title'], 'e': r['eid'], 'l': r['location'] or '', 'u': r['url'], 'v': r['level'], 'st': r['states'] or '', 'rm': r['remote'], 'dp': r['department'] or '', 'a': r['ats'], 'd': since_by_id[r['id']], 'fs': r['first_seen'][:10], **({'alt': [{'a': x['ats'], 'u': x['url']} for x in alts[r['id']]]} if r['id'] in alts else {}), **({'ns': 1} if 'no_sponsorship' in (r['desc_flags'] or '') else {}), **({'rp': 1} if r['posted_at'] and _days(since_by_id[r['id']], r['posted_at']) > REPOST_GAP_DAYS else {})} for r in rows]
    payload = {'generated_at': now(), 'max_age_days': max_age_days, 'employers': employers, 'jobs': jobs}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, 'jobs.json'), 'w', encoding='utf-8') as f:
        json.dump(payload, f, separators=(',', ':'), ensure_ascii=False)
    fresh = ts(-14)
    wd = conn.execute("SELECT b.slug, e.name, e.size_rank, e.states, b.last_ok_at FROM boards b JOIN employers e ON e.id = b.employer_id\n            WHERE b.ats = 'workday' AND b.active = 1 AND e.everify = 1 ORDER BY e.size_rank DESC, e.name").fetchall()
    boards = [{'s': r['slug'], 'n': r['name'], 'sz': r['size_rank'], 'st': r['states'] or '', 'ok': 1 if r['last_ok_at'] and r['last_ok_at'] > fresh else 0} for r in wd]
    with open(os.path.join(out_dir, 'boards.json'), 'w', encoding='utf-8') as f:
        json.dump({'generated_at': payload['generated_at'], 'ats': 'workday', 'boards': boards}, f, separators=(',', ':'), ensure_ascii=False)
    stats = {'generated_at': payload['generated_at'], 'jobs': len(jobs), 'hidden_jobs': hidden, 'merged_cross_posts': merged_count, 'max_age_days': max_age_days, 'no_sponsorship_jobs': sum((1 for j in jobs if j.get('ns'))), 'employers_with_jobs': len(employers), 'employers_total': conn.execute('SELECT COUNT(*) FROM employers').fetchone()[0], 'boards_active': conn.execute('SELECT COUNT(*) FROM boards WHERE active=1').fetchone()[0], 'employers_by_status': dict(conn.execute('SELECT status, COUNT(*) FROM employers GROUP BY 1').fetchall())}
    with open(os.path.join(out_dir, 'stats.json'), 'w', encoding='utf-8') as f:
        json.dump(stats, f, indent=1)
    return stats
