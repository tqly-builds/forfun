from __future__ import annotations
import asyncio
import logging
import sqlite3
import time
from collections import defaultdict
import httpx
from .ats import ADAPTERS, PROBE_ORDER
from .db import now, ts
from .normalize import is_strict_slug, names_match, slug_candidates, tokens
log = logging.getLogger('discover')
USER_AGENT = 'opt-finder-bot/1.0 (job index for students)'
MAX_ATTEMPTS = 3
RETRY_AFTER_DAYS = [60, 180]
ERROR_RETRY_DAYS = 1

def _names(emp: sqlite3.Row) -> list[str]:
    return [emp['name']] + [d for d in (emp['dba'] or '').split(' | ') if d]

def _distinctive(name: str) -> bool:
    toks = tokens(name)
    return len(toks) >= 2 or (len(toks) == 1 and len(toks[0]) >= 6)

def accept(adapter, emp_names: list[str], slug: str, board_name: str) -> str | None:
    if board_name:
        return 'verified' if any((names_match(n, board_name) for n in emp_names)) else None
    for n in emp_names:
        if is_strict_slug(n, slug) and _distinctive(n):
            return 'slug'
    return None

async def _discover_one(client, sems, emp, claimed: set) -> tuple[tuple | None, bool]:
    names = _names(emp)
    slugs: list[str] = []
    for n in names:
        for s in slug_candidates(n):
            if s not in slugs:
                slugs.append(s)
    had_error = False
    for ats_name in PROBE_ORDER:
        adapter = ADAPTERS[ats_name]
        for slug in slugs:
            if not adapter.verifies_name and (not any((is_strict_slug(n, slug) for n in names))):
                continue
            if (ats_name, slug) in claimed:
                continue
            async with sems[ats_name]:
                try:
                    board_name = await adapter.probe(client, slug)
                except (httpx.HTTPError, ValueError) as e:
                    log.debug('probe error %s/%s: %s', ats_name, slug, e)
                    had_error = True
                    continue
            if board_name is None:
                continue
            conf = accept(adapter, names, slug, board_name)
            if conf:
                return ((ats_name, slug, board_name, conf), had_error)
    return (None, had_error)

def record_result(conn: sqlite3.Connection, emp: sqlite3.Row, hit, had_error: bool, claimed: set) -> str:
    ts_now = now()
    if hit:
        ats_name, slug, board_name, conf = hit
        claimed.add((ats_name, slug))
        conn.execute('INSERT OR IGNORE INTO boards(ats,slug,employer_id,board_name,confidence) VALUES(?,?,?,?,?)', (ats_name, slug, emp['id'], board_name, conf))
        conn.execute("UPDATE employers SET status='found', next_check_at=NULL, discovery_checked_at=? WHERE id=?", (ts_now, emp['id']))
        log.info('found %-15s %-30s -> %s (%s)', ats_name, slug, emp['name'], conf)
        return 'found'
    if had_error:
        conn.execute('UPDATE employers SET next_check_at=?, discovery_checked_at=? WHERE id=?', (ts(ERROR_RETRY_DAYS), ts_now, emp['id']))
        return emp['status']
    attempts = (emp['attempts'] or 0) + 1
    if attempts >= MAX_ATTEMPTS:
        status, next_at = ('gave_up', None)
    else:
        status, next_at = ('no_board', ts(RETRY_AFTER_DAYS[attempts - 1]))
    conn.execute('UPDATE employers SET status=?, attempts=?, next_check_at=?, discovery_checked_at=? WHERE id=?', (status, attempts, next_at, ts_now, emp['id']))
    return status

async def run(conn: sqlite3.Connection, budget_s: int=3600, per_host: int=12, min_size_rank: int=0, limit: int | None=None, transport=None) -> dict:
    deadline = time.monotonic() + budget_s
    rows = conn.execute(f"SELECT * FROM employers\n            WHERE status IN ('pending', 'no_board')\n              AND (next_check_at IS NULL OR next_check_at <= ?)\n              AND (size_rank >= ? OR source = 'manual')\n            ORDER BY source = 'manual' DESC, size_rank DESC, status = 'pending' DESC, id\n            {('LIMIT ' + str(int(limit)) if limit else '')}", (now(), min_size_rank)).fetchall()
    claimed = {(r['ats'], r['slug']) for r in conn.execute('SELECT ats, slug FROM boards')}
    sems = defaultdict(lambda: asyncio.Semaphore(per_host))
    stats = {'queued': len(rows), 'checked': 0, 'found': 0, 'no_board': 0, 'gave_up': 0, 'errors': 0}
    queue: asyncio.Queue = asyncio.Queue()
    for r in rows:
        queue.put_nowait(r)

    async def worker(client):
        while time.monotonic() < deadline:
            try:
                emp = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            hit, had_error = await _discover_one(client, sems, emp, claimed)
            status = record_result(conn, emp, hit, had_error, claimed)
            if not hit and had_error:
                stats['errors'] += 1
            elif status in stats:
                stats[status] += 1
            stats['checked'] += 1
            if stats['checked'] % 500 == 0:
                conn.commit()
                log.info('progress: %d/%d checked, %d boards found', stats['checked'], stats['queued'], stats['found'])
    limits = httpx.Limits(max_connections=per_host * len(ADAPTERS), max_keepalive_connections=per_host * len(ADAPTERS))
    async with httpx.AsyncClient(timeout=15, limits=limits, headers={'User-Agent': USER_AGENT}, follow_redirects=True, transport=transport) as client:
        n_workers = per_host * len(ADAPTERS)
        await asyncio.gather(*(worker(client) for _ in range(n_workers)))
    conn.commit()
    stats['remaining'] = queue.qsize()
    return stats
