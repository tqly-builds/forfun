from __future__ import annotations
import argparse
import asyncio
import json
import logging
from . import careers, db, discover, employers, export, scrape, seed
from .ats import ADAPTERS, parse_board_url
COMPANIES = 'data/companies.csv'
BLOCKLIST = 'data/blocklist.csv'

def main(argv=None) -> None:
    p = argparse.ArgumentParser(prog='optfinder')
    p.add_argument('--db', default='opt.db')
    sub = p.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('load')
    s.add_argument('--csv', default='data/everify_*', help='a file, or a pattern for several')
    s.add_argument('--companies', default=COMPANIES)
    s.add_argument('--blocklist', default=BLOCKLIST)
    s = sub.add_parser('add', help='add a company to data/companies.csv')
    s.add_argument('name')
    s.add_argument('--url', default='', help='careers / job board URL, e.g. https://jobs.lever.co/acme')
    s.add_argument('--everify', default='', help='yes if you know they use E-Verify')
    s.add_argument('--size', default='', help='e.g. "100 to 499"')
    s.add_argument('--note', default='')
    s.add_argument('--companies', default=COMPANIES)
    s = sub.add_parser('seed', help='attach tenant lists to E-Verify employers (no network needed)')
    s.add_argument('--dir', default='data/seeds', help='folder with workday.json, icims.json, bamboohr.json, paylocity.json')
    s.add_argument('--cc', help='a cc_ats_urls.json from tools/cc_harvest.py')
    s.add_argument('--tenants', help="an extra {ats: [slug]} file, e.g. the public repo's lists/cc_tenants.json")
    s = sub.add_parser('compact', help='shrink a cc_ats_urls.json harvest into data/seeds/cc_tenants.json')
    s.add_argument('raw', help='the big cc_ats_urls.json (keep it out of git)')
    s.add_argument('--out', default='data/seeds/cc_tenants.json')
    s = sub.add_parser('detect', help='which ATS does this careers page use?')
    s.add_argument('urls', nargs='+')
    s = sub.add_parser('discover')
    s.add_argument('--budget-minutes', type=float, default=60)
    s.add_argument('--per-host', type=int, default=12, help='concurrent requests per ATS host')
    s.add_argument('--min-size-rank', type=int, default=0, help='skip E-Verify employers smaller than this (2=5-9, 3=10-19, 4=20-99 ... 10=10k+)')
    s.add_argument('--limit', type=int)
    s = sub.add_parser('scrape')
    s.add_argument('--per-host', type=int, default=8)
    s = sub.add_parser('ingest', help='like scrape, but read jobs from the pre-scraped raw-data shards')
    s.add_argument('--dir', required=True, help='folder holding shard-*.json.gz')
    s.add_argument('--per-host', type=int, default=8)
    s = sub.add_parser('export')
    s.add_argument('--out', default='web/data')
    s.add_argument('--include-senior', action='store_true')
    s.add_argument('--max-age-days', type=int, default=export.MAX_AGE_DAYS, help='hide jobs open longer than this (likely ghost jobs); 0 = keep all')
    s.add_argument('--include-clearance', action='store_true', help='keep jobs that need a security clearance or US citizenship')
    sub.add_parser('report')
    s = sub.add_parser('retry')
    s.add_argument('names', nargs='*', help='company names; omit with --all-gave-up')
    s.add_argument('--all-gave-up', action='store_true')
    a = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(name)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.WARNING)
    if a.cmd == 'add':
        parsed = parse_board_url(a.url) if a.url else None
        employers.append_company(a.companies, a.name, a.url, a.everify, a.size, a.note)
        if parsed and parsed[0] in ADAPTERS:
            print(f"added {a.name!r}: will scrape {parsed[0]} board '{parsed[1]}'")
        elif a.url:
            what = parsed[0] if parsed else 'that site'
            print(f"added {a.name!r}: {what} isn't scrapeable yet, so name-based discovery will be tried")
        else:
            print(f'added {a.name!r}: name-based discovery will look for its job board')
        print(f'(saved to {a.companies}; commit it so the scheduled job picks it up)')
        return
    if a.cmd == 'compact':
        print(json.dumps(seed.compact_cc(a.raw, a.out)))
        return
    if a.cmd == 'detect':
        import httpx

        async def go():
            async with httpx.AsyncClient(timeout=20, headers={'User-Agent': 'opt-finder-bot/1.0 (job index for students)'}) as c:
                for u in a.urls:
                    try:
                        print(u, '->', json.dumps(await careers.detect(c, u)))
                    except httpx.HTTPError as e:
                        print(u, '-> error:', type(e).__name__, e)
        asyncio.run(go())
        return
    conn = db.connect(a.db)
    if a.cmd == 'load':
        rows, uniq = employers.load_csv(conn, a.csv)
        print(f'E-Verify: read {rows} rows -> {uniq} unique employers')
        print('companies.csv:', json.dumps(employers.load_companies(conn, a.companies)))
        print('blocklist entries applied:', employers.apply_blocklist(conn, a.blocklist))
    elif a.cmd == 'seed':
        boards = seed.read_seed_dir(a.dir) + (seed.read_cc_file(a.cc) if a.cc else []) + (seed.read_tenants_file(a.tenants) if a.tenants else [])
        print(json.dumps(seed.run(conn, boards), indent=1))
    elif a.cmd == 'discover':
        stats = asyncio.run(discover.run(conn, budget_s=int(a.budget_minutes * 60), per_host=a.per_host, min_size_rank=a.min_size_rank, limit=a.limit))
        print(json.dumps(stats))
    elif a.cmd == 'scrape':
        print(json.dumps(asyncio.run(scrape.run(conn, per_host=a.per_host))))
    elif a.cmd == 'ingest':
        print(json.dumps(asyncio.run(scrape.run_ingest(conn, a.dir, per_host=a.per_host))))
    elif a.cmd == 'export':
        print(json.dumps(export.export(conn, a.out, include_senior=a.include_senior, max_age_days=a.max_age_days, include_clearance=a.include_clearance)))
    elif a.cmd == 'retry':
        from .normalize import normalize
        if a.all_gave_up:
            n = conn.execute("UPDATE employers SET status='pending', attempts=0, next_check_at=NULL WHERE status='gave_up'").rowcount
        else:
            n = sum((conn.execute("UPDATE employers SET status='pending', attempts=0, next_check_at=NULL WHERE norm=? AND status != 'found'", (normalize(x),)).rowcount for x in a.names))
        conn.commit()
        print(f'{n} companies queued for discovery')
    elif a.cmd == 'report':
        q = lambda sql: conn.execute(sql).fetchall()
        print('## Companies by discovery status')
        print('(gave_up = probed every supported job board 3 times with no match; never probed again)')
        for r in q('SELECT status, COUNT(*) FROM employers GROUP BY 1 ORDER BY 2 DESC'):
            print(f'  {r[0]:<10} {r[1]:>7,}')
        due = q(f"SELECT COUNT(*) FROM employers WHERE status IN ('pending','no_board') AND (next_check_at IS NULL OR next_check_at <= '{db.now()}')")[0][0]
        print(f'  due for discovery now: {due:,}')
        print('## Job boards')
        for r in q('SELECT ats, confidence, SUM(active), COUNT(*) FROM boards GROUP BY 1,2 ORDER BY 3 DESC'):
            print(f'  {r[0]:<16} {r[1]:<9} active {r[2]:>6,} / {r[3]:,}')
        empty = q('SELECT COUNT(*) FROM boards WHERE active=1 AND empty_since IS NOT NULL')[0][0]
        print(f'  active boards with 0 jobs right now: {empty:,}')
        print('## Open jobs by level')
        for r in q('SELECT level, COUNT(*) FROM jobs WHERE closed_at IS NULL GROUP BY 1 ORDER BY 2 DESC'):
            print(f'  {r[0]:<12} {r[1]:>7,}')
        stale = q(f"SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL\n                       AND MIN(COALESCE(posted_at,'9999'), COALESCE(orig_seen,'9999'), substr(first_seen,1,10))\n                           < '{db.ts(-export.MAX_AGE_DAYS)[:10]}'")[0][0]
        flagged = q("SELECT flags, COUNT(*) FROM jobs WHERE closed_at IS NULL AND flags != '' GROUP BY 1")
        print(f'## Likely ghost / not-eligible jobs (hidden from the site)')
        print(f'  open > {export.MAX_AGE_DAYS} days: {stale:,}')
        for r in flagged:
            print(f'  {r[0]}: {r[1]:,}')
        dflags = q("SELECT desc_flags, COUNT(*) FROM jobs WHERE closed_at IS NULL AND desc_flags != ''\n                      GROUP BY 1 ORDER BY 2 DESC")
        unchecked = q('SELECT COUNT(*) FROM jobs WHERE closed_at IS NULL AND desc_checked IS NULL')[0][0]
        print('## From job descriptions')
        for r in dflags:
            print(f'  {r[0]}: {r[1]:,}')
        print(f'  not checked yet (picked up next run): {unchecked:,}')
        print('  sample sentences that triggered a flag (spot-check for false positives):')
        for r in q("SELECT desc_flags, flag_note FROM jobs WHERE closed_at IS NULL AND desc_flags != '' AND flag_note IS NOT NULL\n                      ORDER BY RANDOM() LIMIT 12"):
            print(f'    [{r[0]}] {r[1]}')
        print('## Slug-only matches to spot-check (add wrong ones to data/blocklist.csv)')
        for r in q("SELECT b.ats, b.slug, e.name FROM boards b JOIN employers e ON e.id=b.employer_id\n                      WHERE b.confidence IN ('slug','seed') AND b.active=1 ORDER BY e.size_rank DESC LIMIT 30"):
            print(f'  {r[0]},{r[1]}  <- {r[2]}')
        bad = q("SELECT name, careers_url FROM employers WHERE source='manual' AND status != 'found' LIMIT 30")
        if bad:
            print('## Companies you added that have no scrapeable board yet')
            for r in bad:
                print(f"  {r[0]}  {r[1] or ''}")
if __name__ == '__main__':
    main()
