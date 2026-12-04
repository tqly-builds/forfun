from __future__ import annotations
import asyncio
import logging
import sqlite3
from collections import defaultdict
import httpx
from .ats import ADAPTERS, DESCRIBE_LIMIT, BoardGone
from .classify import eligibility_flags, fingerprint, is_evergreen, is_web_url, level, needs_clearance, parse_location
from .db import now, ts
log = logging.getLogger('scrape')
USER_AGENT = 'opt-finder-bot/1.0 (job index for students)'
SLOW_HOST_LIMIT = 3
GONE_AFTER_FAILS = 3
PURGE_CLOSED_DAYS = 30
EMPTY_AFTER_DAYS = 14
EMPTY_RECHECK_DAYS = 20
FINGERPRINT_KEEP_DAYS = 365

def _remember(conn: sqlite3.Connection, employer_id: int, fp: str, posted_at: str | None, today: str) -> str:
    start = min((d for d in (posted_at, today) if d))
    conn.execute('INSERT INTO job_fingerprints(employer_id, fp, first_seen, last_seen) VALUES(?,?,?,?)\n           ON CONFLICT(employer_id, fp) DO UPDATE SET\n             first_seen=MIN(job_fingerprints.first_seen, excluded.first_seen), last_seen=excluded.last_seen', (employer_id, fp, start, today))
    return conn.execute('SELECT first_seen FROM job_fingerprints WHERE employer_id=? AND fp=?', (employer_id, fp)).fetchone()[0]

def sync_board(conn: sqlite3.Connection, board: sqlite3.Row, jobs: list, run_ts: str) -> tuple[int, int]:
    ats_name, slug = (board['ats'], board['slug'])
    seen = set()
    for j in jobs:
        if not j.title or not j.url:
            continue
        if not is_web_url(j.url):
            log.warning('skipping %s/%s job %s: not an http(s) URL: %.80r', ats_name, slug, j.job_id, j.url)
            continue
        jid = f'{ats_name}:{slug}:{j.job_id}'
        if jid in seen:
            continue
        seen.add(jid)
        loc = parse_location(j.location, j.country_code)
        flags = ','.join((f for f, on in (('evergreen', is_evergreen(j.title)), ('clearance', needs_clearance(j.title))) if on))
        orig = _remember(conn, board['employer_id'], fingerprint(j.title, j.location), j.posted_at, run_ts[:10])
        desc_checked = desc_flags = note = None
        if j.description is not None:
            found, note = eligibility_flags(j.description)
            desc_checked, desc_flags, note = (run_ts, ','.join(sorted(found)), note or None)
        elif j.desc_flags is not None:
            desc_checked, desc_flags, note = (run_ts, j.desc_flags, j.flag_note or None)
        conn.execute("INSERT INTO jobs(id,ats,slug,employer_id,title,location,department,url,remote,us,states,level,\n                                posted_at,first_seen,last_seen,closed_at,orig_seen,flags,desc_checked,desc_flags,flag_note)\n               VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL,?,?,?,COALESCE(?,''),?)\n               ON CONFLICT(id) DO UPDATE SET title=excluded.title, location=excluded.location,\n                 department=excluded.department, url=excluded.url, remote=excluded.remote, us=excluded.us,\n                 states=excluded.states, level=excluded.level,\n                 posted_at=COALESCE(excluded.posted_at, jobs.posted_at),\n                 employer_id=excluded.employer_id, last_seen=excluded.last_seen, closed_at=NULL,\n                 orig_seen=MIN(COALESCE(jobs.orig_seen, excluded.orig_seen), excluded.orig_seen),\n                 flags=excluded.flags,\n                 desc_checked=COALESCE(jobs.desc_checked, excluded.desc_checked),\n                 desc_flags=CASE WHEN jobs.desc_checked IS NULL THEN excluded.desc_flags ELSE jobs.desc_flags END,\n                 flag_note=CASE WHEN jobs.desc_checked IS NULL THEN excluded.flag_note ELSE jobs.flag_note END", (jid, ats_name, slug, board['employer_id'], j.title, j.location, j.department, j.url, int(j.remote or loc['remote']), None if loc['us'] is None else int(loc['us']), ','.join(loc['states']), level(j.title), j.posted_at, run_ts, run_ts, orig, flags, desc_checked, desc_flags, note))
    open_ids = [r[0] for r in conn.execute('SELECT id FROM jobs WHERE ats=? AND slug=? AND closed_at IS NULL', (ats_name, slug))]
    vanished = [jid for jid in open_ids if jid not in seen]
    conn.executemany('UPDATE jobs SET closed_at=? WHERE id=?', [(run_ts, jid) for jid in vanished])
    closed = len(vanished)
    conn.execute('UPDATE boards SET fail_count=0, last_ok_at=?, last_error=NULL,\n             empty_since = CASE WHEN ? = 0 THEN COALESCE(empty_since, ?) ELSE NULL END\n           WHERE ats=? AND slug=?', (run_ts, len(seen), run_ts, ats_name, slug))
    return (len(seen), closed)

async def describe_new(conn: sqlite3.Connection, client, board: sqlite3.Row, run_ts: str) -> int:
    adapter = ADAPTERS[board['ats']]
    if not hasattr(adapter, 'describe'):
        return 0
    prefix = f"{board['ats']}:{board['slug']}:"
    rows = conn.execute('SELECT id FROM jobs WHERE ats=? AND slug=? AND closed_at IS NULL AND desc_checked IS NULL LIMIT ?', (board['ats'], board['slug'], DESCRIBE_LIMIT.get(board['ats'], 500))).fetchall()
    if not rows:
        return 0
    texts = await adapter.describe(client, board['slug'], [r['id'][len(prefix):] for r in rows])
    for job_id, text in texts.items():
        found, note = eligibility_flags(text)
        conn.execute('UPDATE jobs SET desc_checked=?, desc_flags=?, flag_note=? WHERE id=?', (run_ts, ','.join(sorted(found)), note or None, prefix + job_id))
    return len(texts)

def mark_failure(conn: sqlite3.Connection, board: sqlite3.Row, err: Exception, run_ts: str) -> bool:
    gone = isinstance(err, BoardGone)
    conn.execute('UPDATE boards SET fail_count=fail_count+?, last_error=? WHERE ats=? AND slug=?', (1 if gone else 0, f'{type(err).__name__}: {err}'[:300], board['ats'], board['slug']))
    if gone and board['fail_count'] + 1 >= GONE_AFTER_FAILS:
        conn.execute('UPDATE boards SET active=0 WHERE ats=? AND slug=?', (board['ats'], board['slug']))
        conn.execute('UPDATE jobs SET closed_at=? WHERE ats=? AND slug=? AND closed_at IS NULL', (run_ts, board['ats'], board['slug']))
        conn.execute("UPDATE employers SET status='no_board', next_check_at=? WHERE id=? AND status='found'\n                          AND NOT EXISTS (SELECT 1 FROM boards WHERE employer_id=? AND active=1\n                                          AND NOT (ats=? AND slug=?))", (run_ts, board['employer_id'], board['employer_id'], board['ats'], board['slug']))
        return True
    return False

async def run(conn: sqlite3.Connection, per_host: int=8, fetcher=None, transport=None, describe=True) -> dict:
    run_ts = now()
    all_active = conn.execute('SELECT * FROM boards WHERE active=1').fetchall()
    empty_cutoff, recheck_cutoff = (ts(-EMPTY_AFTER_DAYS), ts(-EMPTY_RECHECK_DAYS))
    boards = [b for b in all_active if not (b['empty_since'] and b['empty_since'] < empty_cutoff and b['last_ok_at'] and (b['last_ok_at'] > recheck_cutoff))]
    sems = defaultdict(lambda: asyncio.Semaphore(per_host))
    for slow in ('workday', 'paylocity'):
        sems[slow] = asyncio.Semaphore(min(per_host, SLOW_HOST_LIMIT))
    stats = {'boards': len(boards), 'skipped_empty': len(all_active) - len(boards), 'ok': 0, 'failed': 0, 'open_jobs': 0, 'closed': 0, 'retired': 0, 'described': 0}

    async def default_fetch(ats_name, slug):
        return await ADAPTERS[ats_name].fetch(client, slug)

    async def one(board):
        async with sems[board['ats']]:
            try:
                jobs = await (fetcher or default_fetch)(board['ats'], board['slug'])
            except Exception as e:
                if mark_failure(conn, board, e, run_ts):
                    stats['retired'] += 1
                stats['failed'] += 1
                log.warning('fail %s/%s: %s', board['ats'], board['slug'], e)
                return
        n_open, n_closed = sync_board(conn, board, jobs, run_ts)
        if (describe(board) if callable(describe) else describe) and client is not None:
            async with sems[board['ats']]:
                try:
                    stats['described'] += await describe_new(conn, client, board, run_ts)
                except Exception as e:
                    log.warning('describe fail %s/%s: %s', board['ats'], board['slug'], e)
        stats['ok'] += 1
        stats['open_jobs'] += n_open
        stats['closed'] += n_closed
    client = httpx.AsyncClient(timeout=60, headers={'User-Agent': USER_AGENT}, follow_redirects=True, transport=transport, http2=transport is None)
    try:
        await asyncio.gather(*(one(b) for b in boards))
    finally:
        await client.aclose()
    conn.execute('DELETE FROM jobs WHERE closed_at IS NOT NULL AND closed_at < ?', (ts(-PURGE_CLOSED_DAYS),))
    conn.execute('DELETE FROM job_fingerprints WHERE last_seen < ?', (ts(-FINGERPRINT_KEEP_DAYS)[:10],))
    conn.commit()
    return stats

def load_shards(path: str) -> dict:
    import glob
    import gzip
    import json
    import os
    boards: dict = {}
    for fp in sorted(glob.glob(os.path.join(path, 'shard-*.json.gz'))):
        with gzip.open(fp, 'rt', encoding='utf-8') as f:
            for b in json.load(f)['boards']:
                boards[b['a'], b['s']] = b
    return boards

def raw_to_jobs(entry: dict) -> list:
    from .ats import RawJob
    return [RawJob(job_id=j['i'], title=j['t'], url=j['u'], location=j.get('l', ''), department=j.get('dp', ''), posted_at=j.get('p'), remote=bool(j.get('r')), country_code=j.get('c'), desc_flags=j.get('f'), flag_note=j.get('n')) for j in entry['jobs']]

async def run_ingest(conn: sqlite3.Connection, path: str, per_host: int=8, transport=None, describe: bool=True) -> dict:
    shards = load_shards(path)
    live = httpx.AsyncClient(timeout=60, headers={'User-Agent': USER_AGENT}, follow_redirects=True, transport=transport)
    counts = {'from_shards': 0, 'live': 0}
    fetched_live = set()

    async def fetcher(ats_name, slug):
        entry = shards.get((ats_name, slug))
        if entry is None:
            counts['live'] += 1
            fetched_live.add((ats_name, slug))
            return await ADAPTERS[ats_name].fetch(live, slug)
        counts['from_shards'] += 1
        if not entry['ok']:
            if entry.get('e') == 'gone':
                raise BoardGone(f'{ats_name}/{slug}')
            raise RuntimeError(entry.get('e') or 'failed in the raw-data run')
        return raw_to_jobs(entry)
    try:

        def wants(board):
            return describe and ((board['ats'], board['slug']) in fetched_live or board['ats'] == 'smartrecruiters')
        stats = await run(conn, per_host=per_host, fetcher=fetcher, transport=transport, describe=wants)
    finally:
        await live.aclose()
    return {**stats, **counts, 'shard_boards': len(shards)}
