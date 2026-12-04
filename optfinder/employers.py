from __future__ import annotations
import csv
import logging
import os
import sqlite3
from .ats import ADAPTERS, parse_board_url
from .db import now
from .normalize import SIZE_RANK, normalize
log = logging.getLogger('employers')
COMPANY_FIELDS = ['name', 'careers_url', 'everify', 'size', 'note']
BLOCK_FIELDS = ['ats', 'slug', 'note']

def read_table(path: str):
    with open(path, 'rb') as f:
        raw = f.read()
    if raw[:2] in (b'\xff\xfe', b'\xfe\xff'):
        text = raw.decode('utf-16')
    else:
        text = raw.decode('utf-8-sig')
    first = text.split('\n', 1)[0]
    delim = '\t' if first.count('\t') > first.count(',') else ','
    return list(csv.DictReader(text.splitlines(), delimiter=delim))

def everify_files(path) -> list[str]:
    import glob
    if isinstance(path, (list, tuple)):
        return list(path)
    return sorted(glob.glob(path)) if any((c in path for c in '*?[')) else [path]

def load_csv(conn: sqlite3.Connection, path) -> tuple[int, int]:
    merged: dict[str, dict] = {}
    ended: set[str] = set()
    rows = 0
    for fp in everify_files(path):
        for r in read_table(fp):
            rows += 1
            name = (r.get('Employer') or '').strip()
            norm = normalize(name)
            if not norm:
                continue
            status = (r.get('Account Status') or 'Open').strip().lower()
            if (r.get('Date Terminated') or '').strip() or status not in ('open', ''):
                ended.add(norm)
                continue
            size = (r.get('Workforce Size') or '').strip()
            rec = merged.get(norm)
            dba = (r.get('Doing Business As') or '').strip()
            if rec is None:
                rec = merged[norm] = {'name': name, 'dbas': [], 'size_label': size, 'size_rank': SIZE_RANK.get(size, 0), 'everify_plus': 0, 'enrolled': r.get('Date Enrolled') or '', 'hiring_sites': 0, 'states': set()}
            if dba and normalize(dba) != norm and (dba not in rec['dbas']):
                rec['dbas'].append(dba)
            if SIZE_RANK.get(size, 0) > rec['size_rank']:
                rec['size_rank'], rec['size_label'] = (SIZE_RANK[size], size)
            rec['everify_plus'] |= (r.get('Opted into E-Verify+') or '').strip().lower() == 'yes'
            try:
                rec['hiring_sites'] = max(rec['hiring_sites'], int(r.get('Number of Hiring Sites') or 0))
            except ValueError:
                pass
            rec['states'].update((s.strip() for s in (r.get('Hiring Site Locations') or '').split(',') if s.strip()))
    for n in ended:
        merged.pop(n, None)
        conn.execute("UPDATE employers SET everify=0 WHERE norm=? AND source='everify'", (n,))
    with conn:
        conn.executemany("INSERT INTO employers(norm,name,dba,size_label,size_rank,everify_plus,enrolled,hiring_sites,states,\n                                    source,everify)\n               VALUES(?,?,?,?,?,?,?,?,?,'everify',1)\n               ON CONFLICT(norm) DO UPDATE SET name=excluded.name, dba=excluded.dba,\n                 size_label=excluded.size_label, size_rank=excluded.size_rank,\n                 everify_plus=excluded.everify_plus, enrolled=excluded.enrolled,\n                 hiring_sites=excluded.hiring_sites, states=excluded.states,\n                 source='everify', everify=1", [(n, r['name'], ' | '.join(r['dbas']) or None, r['size_label'], r['size_rank'], int(r['everify_plus']), r['enrolled'], r['hiring_sites'], ','.join(sorted(r['states']))) for n, r in merged.items()])
    return (rows, len(merged))

def _rows(path: str):
    if not os.path.exists(path):
        return
    with open(path, encoding='utf-8-sig', newline='') as f:
        for r in csv.DictReader(f):
            first = next(iter(r.values()), '') or ''
            if first.strip().startswith('#'):
                continue
            yield {k: (v or '').strip() for k, v in r.items() if k}

def _yes(v: str) -> bool:
    return v.strip().lower() in ('yes', 'y', 'true', '1')

def load_companies(conn: sqlite3.Connection, path: str) -> dict:
    stats = {'rows': 0, 'new_companies': 0, 'boards': 0, 'unsupported': []}
    for r in _rows(path):
        name = r.get('name', '')
        norm = normalize(name)
        if not norm:
            continue
        stats['rows'] += 1
        url = r.get('careers_url', '')
        size = r.get('size', '')
        emp = conn.execute('SELECT id, status FROM employers WHERE norm=?', (norm,)).fetchone()
        if emp is None:
            cur = conn.execute("INSERT INTO employers(norm,name,size_label,size_rank,source,everify,careers_url,status)\n                   VALUES(?,?,?,?,'manual',?,?,'pending')", (norm, name, size, SIZE_RANK.get(size, 0), int(_yes(r.get('everify', ''))), url or None))
            emp_id, status = (cur.lastrowid, 'pending')
            stats['new_companies'] += 1
        else:
            emp_id, status = (emp['id'], emp['status'])
            if url:
                conn.execute('UPDATE employers SET careers_url=? WHERE id=?', (url, emp_id))
        parsed = parse_board_url(url) if url else None
        if parsed and parsed[1] and (parsed[0] in ADAPTERS):
            ats_name, slug = parsed
            conn.execute("INSERT INTO boards(ats,slug,employer_id,confidence) VALUES(?,?,?,'manual')\n                   ON CONFLICT(ats,slug) DO UPDATE SET employer_id=excluded.employer_id, confidence='manual',\n                     active=1, fail_count=0", (ats_name, slug, emp_id))
            conn.execute("UPDATE employers SET status='found' WHERE id=?", (emp_id,))
            stats['boards'] += 1
        elif url:
            what = parsed[0] if parsed else 'unrecognized site'
            stats['unsupported'].append(f'{name}: {what} ({url})')
            if status == 'gave_up':
                conn.execute("UPDATE employers SET status='pending', attempts=0 WHERE id=?", (emp_id,))
    conn.commit()
    for u in stats['unsupported']:
        log.warning('careers URL not scrapeable yet -> %s', u)
    return stats

def apply_blocklist(conn: sqlite3.Connection, path: str) -> int:
    n = 0
    for r in _rows(path):
        ats_name, slug = (r.get('ats', ''), r.get('slug', ''))
        if not ats_name or not slug:
            continue
        board = conn.execute('SELECT * FROM boards WHERE ats=? AND slug=?', (ats_name, slug)).fetchone()
        if board is None:
            conn.execute("INSERT INTO boards(ats,slug,employer_id,confidence,active) VALUES(?,?,0,'blocked',0)", (ats_name, slug))
            n += 1
            continue
        if board['confidence'] == 'blocked':
            continue
        conn.execute("UPDATE boards SET active=0, confidence='blocked' WHERE ats=? AND slug=?", (ats_name, slug))
        conn.execute('UPDATE jobs SET closed_at=COALESCE(closed_at, ?) WHERE ats=? AND slug=?', (now(), ats_name, slug))
        conn.execute("UPDATE employers SET status='no_board', next_check_at=? WHERE id=? AND status='found'", (now(), board['employer_id']))
        n += 1
    conn.commit()
    return n

def append_company(path: str, name: str, careers_url: str='', everify: str='', size: str='', note: str='') -> None:
    new = not os.path.exists(path) or os.path.getsize(path) == 0
    with open(path, 'a', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COMPANY_FIELDS)
        if new:
            w.writeheader()
        w.writerow({'name': name, 'careers_url': careers_url, 'everify': everify, 'size': size, 'note': note})
