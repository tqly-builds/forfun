from __future__ import annotations
import asyncio
import html as _html
import json
import random
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from urllib.parse import unquote
import httpx
from .ats import ADAPTERS, BoardGone, RawJob, _date, _get
MAX_JOBS = 3000
RETRIES_429 = 4
RETRY_SLEEP = 5.0
PAGE_PAUSE = 1.0

async def _with_429_retry(send):
    for attempt in range(RETRIES_429 + 1):
        r = await send()
        if r.status_code != 429 or attempt == RETRIES_429:
            return r
        await asyncio.sleep(RETRY_SLEEP * (attempt + 1) + random.uniform(0, 1))
    return r

class Blocked(Exception):
    pass

async def _get_text(client: httpx.AsyncClient, url: str, **kw) -> httpx.Response:
    r = await client.get(url, **kw)
    if r.status_code == 404:
        raise BoardGone(url)
    r.raise_for_status()
    return r

def _relative_date(text) -> str | None:
    if not text or not isinstance(text, str):
        return None
    t, today = (text.lower(), datetime.now(timezone.utc).date())
    if 'today' in t:
        return today.isoformat()
    if 'yesterday' in t:
        return (today - timedelta(days=1)).isoformat()
    for unit, days in (('day', 1), ('week', 7), ('month', 30)):
        m = re.search(f'(\\d+)\\+?\\s+{unit}', t)
        if m:
            return (today - timedelta(days=int(m.group(1)) * days)).isoformat()
    return None

class Workday:
    name = 'workday'
    verifies_name = False
    PAGE = 20

    @staticmethod
    def parts(slug: str) -> tuple[str, str, str]:
        tenant, wd, site = slug.split('|')
        return (tenant, wd, site)

    @classmethod
    def base(cls, slug: str) -> str:
        tenant, wd, _ = cls.parts(slug)
        return f'https://{tenant}.{wd}.myworkdayjobs.com'

    @staticmethod
    async def probe(client, slug):
        try:
            await Workday.fetch(client, slug, limit=1)
        except BoardGone:
            return None
        return ''

    @staticmethod
    async def fetch(client, slug, limit=MAX_JOBS):
        tenant, wd, site = Workday.parts(slug)
        base = Workday.base(slug)
        api = f'{base}/wday/cxs/{tenant}/{site}/jobs'
        headers = {'Accept': 'application/json', 'Content-Type': 'application/json', 'Origin': base, 'Referer': f'{base}/{site}'}
        out, offset, total = ([], 0, None)
        while offset < min(limit, MAX_JOBS):
            if offset and PAGE_PAUSE:
                await asyncio.sleep(PAGE_PAUSE)
            body = {'appliedFacets': {}, 'limit': Workday.PAGE, 'offset': offset, 'searchText': ''}
            r = await _with_429_retry(lambda: client.post(api, json=body, headers=headers))
            if r.status_code in (404, 422):
                raise BoardGone(api)
            if r.status_code in (403, 429, 503) or r.headers.get('cf-mitigated') == 'challenge':
                raise Blocked(f'{api}: HTTP {r.status_code} (anti-bot challenge)')
            r.raise_for_status()
            data = r.json()
            if total is None:
                total = data.get('total', 0)
            postings = data.get('jobPostings') or []
            for j in postings:
                path = j.get('externalPath') or ''
                if not path:
                    continue
                loc = j.get('locationsText') or ''
                out.append(RawJob(job_id=path, title=(j.get('title') or '').strip(), url=f'{base}/{site}{path}', location=loc, posted_at=_relative_date(j.get('postedOn')), remote='remote' in loc.lower()))
            offset += Workday.PAGE
            if not postings or offset >= (total or 0):
                break
        return out

class ICIMS:
    name = 'icims'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            await ICIMS.fetch(client, slug)
        except BoardGone:
            return None
        return ''

    @staticmethod
    async def fetch(client, slug):
        r = await _get_text(client, f'https://careers-{slug}.icims.com/sitemap.xml')
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as e:
            raise BoardGone(f'icims {slug}: sitemap is not XML') from e
        ns = {'s': 'http://www.sitemaps.org/schemas/sitemap/0.9'}
        out = []
        for u in root.findall('.//s:url', ns):
            loc = u.find('s:loc', ns)
            href = (loc.text or '').strip() if loc is not None else ''
            m = re.search('/jobs/(\\d+)/([^/]+)/job', href)
            if not m:
                continue
            lm = u.find('s:lastmod', ns)
            out.append(RawJob(job_id=m.group(1), title=unquote(m.group(2)).replace('-', ' ').strip().title(), url=href, posted_at=_date(lm.text) if lm is not None else None))
            if len(out) >= MAX_JOBS:
                break
        return out

class BambooHR:
    name = 'bamboohr'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            await BambooHR.fetch(client, slug)
        except BoardGone:
            return None
        return ''

    @staticmethod
    async def fetch(client, slug):
        r = await _get_text(client, f'https://{slug}.bamboohr.com/careers/list', headers={'Accept': 'application/json'})
        if 'json' not in r.headers.get('content-type', ''):
            raise BoardGone(f'bamboohr {slug}: not a JSON board')
        out = []
        for j in (r.json().get('result') or [])[:MAX_JOBS]:
            loc = j.get('location') or {}
            if isinstance(loc, dict):
                loc_s = ', '.join((p for p in (loc.get('city'), loc.get('state')) if p))
            else:
                loc_s = str(loc or '')
            out.append(RawJob(job_id=str(j.get('id')), title=(j.get('jobOpeningName') or '').strip(), url=f"https://{slug}.bamboohr.com/careers/{j.get('id')}", location=loc_s, department=j.get('departmentLabel') or '', remote='remote' in str(j.get('locationType', '')).lower() or bool(j.get('isRemote'))))
        return out
_PAGEDATA = re.compile('window\\.pageData\\s*=\\s*(\\{.*?\\});\\s*</script>', re.DOTALL)

class Paylocity:
    name = 'paylocity'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            await Paylocity.fetch(client, slug)
        except BoardGone:
            return None
        return ''

    @staticmethod
    async def fetch(client, slug):
        url = f'https://recruiting.paylocity.com/recruiting/jobs/All/{slug}/'
        r = await _with_429_retry(lambda: client.get(url))
        if r.status_code == 404:
            raise BoardGone(url)
        if r.status_code == 429:
            raise Blocked(f'paylocity {slug}: HTTP 429 (rate limited)')
        r.raise_for_status()
        m = _PAGEDATA.search(r.text)
        if not m:
            raise Blocked(f'paylocity {slug}: job data not found in page (blocked or layout changed)')
        out = []
        for j in (json.loads(m.group(1)).get('Jobs') or [])[:MAX_JOBS]:
            loc = j.get('JobLocation') or {}
            city, state = (loc.get('City'), loc.get('State'))
            loc_s = _html.unescape(', '.join((p for p in (city, state) if p)) or j.get('LocationName') or '')
            jid = j.get('JobId')
            out.append(RawJob(job_id=str(jid), title=_html.unescape(j.get('JobTitle') or '').strip(), url=f'https://recruiting.paylocity.com/recruiting/Jobs/Details/{jid}', location=loc_s, department=_html.unescape(j.get('HiringDepartment') or ''), posted_at=_date(j.get('PublishedDate')), remote=bool(j.get('IsRemote'))))
        return out

class Recruitee:
    name = 'recruitee'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            data = await _get(client, f'https://{slug}.recruitee.com/api/offers/')
        except BoardGone:
            return None
        return data.get('company_name') or '' if isinstance(data, dict) else ''

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://{slug}.recruitee.com/api/offers/')
        out = []
        for j in (data.get('offers') or [])[:MAX_JOBS]:
            if j.get('status') not in (None, 'published'):
                continue
            loc_s = j.get('location') or ', '.join((p for p in (j.get('city'), j.get('state_name'), j.get('country_code')) if p))
            out.append(RawJob(job_id=str(j.get('id') or j.get('slug')), title=(j.get('title') or '').strip(), url=j.get('careers_url') or f"https://{slug}.recruitee.com/o/{j.get('slug')}", location=loc_s or '', department=j.get('department') or '', posted_at=_date(j.get('published_at') or j.get('created_at')), remote=bool(j.get('remote')), country_code=j.get('country_code') or None))
        return out

class Breezy:
    name = 'breezy'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            data = await _get(client, f'https://{slug}.breezy.hr/json')
        except BoardGone:
            return None
        return '' if isinstance(data, list) else None

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://{slug}.breezy.hr/json')
        if not isinstance(data, list):
            raise BoardGone(f'breezy {slug}: unexpected response')
        out = []
        for j in data[:MAX_JOBS]:
            loc = j.get('location') or {}
            country = (loc.get('country') or {}).get('id') if isinstance(loc.get('country'), dict) else None
            loc_s = loc.get('name') or ', '.join((p for p in (loc.get('city'), (loc.get('state') or {}).get('id') if isinstance(loc.get('state'), dict) else None, country) if p))
            dept = j.get('department')
            out.append(RawJob(job_id=str(j.get('id') or j.get('friendly_id')), title=(j.get('name') or '').strip(), url=j.get('url') or f"https://{slug}.breezy.hr/p/{j.get('friendly_id')}", location=loc_s or '', department=dept if isinstance(dept, str) else '', posted_at=_date(j.get('published_date')), remote=bool(loc.get('is_remote')), country_code=country or None))
        return out

class Personio:
    name = 'personio'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        try:
            await Personio.fetch(client, slug)
        except BoardGone:
            return None
        return ''

    @staticmethod
    async def fetch(client, slug):
        r = await _get_text(client, f'https://{slug}.jobs.personio.com/xml')
        try:
            root = ET.fromstring(r.content)
        except ET.ParseError as e:
            raise BoardGone(f'personio {slug}: not an XML feed') from e
        out = []
        for p in root.findall('position')[:MAX_JOBS]:
            t = lambda tag: (p.findtext(tag) or '').strip()
            jid = t('id')
            out.append(RawJob(job_id=jid, title=t('name'), url=f'https://{slug}.jobs.personio.com/job/{jid}', location=t('office'), department=t('department'), posted_at=_date(t('createdAt'))))
        return out
MORE = (Workday, ICIMS, BambooHR, Paylocity, Recruitee, Breezy, Personio)
ADAPTERS.update({a.name: a for a in MORE})
