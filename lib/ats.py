from __future__ import annotations
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import httpx
from .classify import html_to_text

class BoardGone(Exception):
    pass

@dataclass
class RawJob:
    job_id: str
    title: str
    url: str
    location: str = ''
    department: str = ''
    posted_at: str | None = None
    remote: bool = False
    country_code: str | None = None
    description: str | None = None
    desc_flags: str | None = None
    flag_note: str | None = None

def _iso_from_ms(ms) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError):
        return None

def _date(s) -> str | None:
    return s[:10] if isinstance(s, str) and len(s) >= 10 else None
TRANSIENT_RETRIES = 2
TRANSIENT_SLEEP = 1.0
TRANSIENT_STATUS = (429, 502, 503, 504)

async def _get(client: httpx.AsyncClient, url: str, **params):
    for attempt in range(TRANSIENT_RETRIES + 1):
        try:
            r = await client.get(url, params=params or None)
        except httpx.TransportError:
            if attempt == TRANSIENT_RETRIES:
                raise
        else:
            if r.status_code not in TRANSIENT_STATUS or attempt == TRANSIENT_RETRIES:
                break
        await asyncio.sleep(TRANSIENT_SLEEP * (attempt + 1))
    if r.status_code == 404:
        raise BoardGone(url)
    r.raise_for_status()
    return r.json()

async def _probe_get(client: httpx.AsyncClient, url: str, **params):
    try:
        return await _get(client, url, **params)
    except BoardGone:
        return None
    except httpx.HTTPStatusError as e:
        if e.response.status_code in (400, 403, 410, 422):
            return None
        raise

class Greenhouse:
    name = 'greenhouse'
    verifies_name = True

    @staticmethod
    async def probe(client, slug):
        data = await _probe_get(client, f'https://boards-api.greenhouse.io/v1/boards/{slug}')
        return None if data is None else data.get('name') or ''

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs', content='true')
        out = []
        for j in data.get('jobs', []):
            out.append(RawJob(job_id=str(j['id']), title=j.get('title', '').strip(), url=j.get('absolute_url', ''), location=(j.get('location') or {}).get('name', '') or '', posted_at=_date(j.get('first_published') or j.get('updated_at')), description=html_to_text(j['content']) if j.get('content') else None))
        return out

    @staticmethod
    async def describe(client, slug, job_ids):
        base = f'https://boards-api.greenhouse.io/v1/boards/{slug}/jobs'
        if len(job_ids) <= 20:
            out = {}
            for jid in job_ids:
                try:
                    out[jid] = html_to_text((await _get(client, f'{base}/{jid}')).get('content', ''))
                except BoardGone:
                    pass
            return out
        data = await _get(client, base, content='true')
        want = set(job_ids)
        return {str(j['id']): html_to_text(j.get('content', '')) for j in data.get('jobs', []) if str(j['id']) in want}

class Lever:
    name = 'lever'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        data = await _probe_get(client, f'https://api.lever.co/v0/postings/{slug}', mode='json', limit=1)
        return None if data is None else ''

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://api.lever.co/v0/postings/{slug}', mode='json')
        out = []
        for j in data:
            cat = j.get('categories') or {}
            locs = cat.get('allLocations') or ([cat['location']] if cat.get('location') else [])
            out.append(RawJob(job_id=j['id'], title=j.get('text', '').strip(), url=j.get('hostedUrl', ''), location=' / '.join(locs), department=cat.get('team') or cat.get('department') or '', posted_at=_iso_from_ms(j.get('createdAt')), remote=j.get('workplaceType') == 'remote', country_code=j.get('country'), description='\n'.join(filter(None, [j.get('descriptionPlain'), *[html_to_text(l.get('text', '') + ' ' + l.get('content', '')) for l in j.get('lists') or []], j.get('additionalPlain')]))))
        return out

class Ashby:
    name = 'ashby'
    verifies_name = False

    @staticmethod
    async def probe(client, slug):
        data = await _probe_get(client, f'https://api.ashbyhq.com/posting-api/job-board/{slug}')
        return None if data is None else ''

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://api.ashbyhq.com/posting-api/job-board/{slug}')
        out = []
        for j in data.get('jobs', []):
            if j.get('isListed') is False:
                continue
            locs = [j.get('location') or ''] + [s.get('location', '') for s in j.get('secondaryLocations') or []]
            addr = (j.get('address') or {}).get('postalAddress') or {}
            country = addr.get('addressCountry')
            out.append(RawJob(job_id=j['id'], title=j.get('title', '').strip(), url=j.get('jobUrl', ''), location=' / '.join((l for l in locs if l)), department=j.get('department') or j.get('team') or '', posted_at=_date(j.get('publishedAt')), remote=bool(j.get('isRemote')) or j.get('workplaceType') == 'Remote', country_code='US' if country in ('United States', 'USA', 'US') else None if not country else 'XX', description=j.get('descriptionPlain') or html_to_text(j.get('descriptionHtml') or '') or None))
        return out

class SmartRecruiters:
    name = 'smartrecruiters'
    verifies_name = True

    @staticmethod
    async def probe(client, slug):
        data = await _probe_get(client, f'https://api.smartrecruiters.com/v1/companies/{slug}/postings', limit=1)
        if not data or not data.get('content'):
            return None
        return (data['content'][0].get('company') or {}).get('name') or ''

    @staticmethod
    async def fetch(client, slug):
        out, offset = ([], 0)
        while True:
            data = await _get(client, f'https://api.smartrecruiters.com/v1/companies/{slug}/postings', limit=100, offset=offset)
            content = data.get('content', [])
            for j in content:
                loc = j.get('location') or {}
                parts = [loc.get('city'), loc.get('region'), (loc.get('country') or '').upper()]
                out.append(RawJob(job_id=str(j['id']), title=j.get('name', '').strip(), url=f"https://jobs.smartrecruiters.com/{slug}/{j['id']}", location=', '.join((p for p in parts if p)), department=(j.get('department') or {}).get('label', '') or '', posted_at=_date(j.get('releasedDate')), remote=bool(loc.get('remote')), country_code=loc.get('country') or None))
            offset += len(content)
            if not content or offset >= data.get('totalFound', 0) or offset >= 5000:
                return out

    @staticmethod
    async def describe(client, slug, job_ids):
        out = {}
        for jid in job_ids:
            try:
                d = await _get(client, f'https://api.smartrecruiters.com/v1/companies/{slug}/postings/{jid}')
            except BoardGone:
                continue
            sections = ((d.get('jobAd') or {}).get('sections') or {}).values()
            out[jid] = html_to_text(' '.join(((sec or {}).get('text', '') for sec in sections)))
        return out

class Workable:
    name = 'workable'
    verifies_name = True

    @staticmethod
    async def probe(client, slug):
        data = await _probe_get(client, f'https://apply.workable.com/api/v1/widget/accounts/{slug}')
        return None if data is None else data.get('name') or ''

    @staticmethod
    async def fetch(client, slug):
        data = await _get(client, f'https://apply.workable.com/api/v1/widget/accounts/{slug}', details='true')
        out = []
        for j in data.get('jobs', []):
            text = ' '.join((j.get(k) or '' for k in ('description', 'requirements', 'benefits'))).strip()
            locs = j.get('locations') or [{'city': j.get('city'), 'region': j.get('state'), 'countryCode': j.get('country')}]
            loc_s = ' / '.join((', '.join((p for p in (l.get('city'), l.get('region'), l.get('countryCode')) if p)) for l in locs))
            ccs = {(l.get('countryCode') or '').upper() for l in locs} - {''}
            out.append(RawJob(job_id=j.get('shortcode') or j.get('url', ''), title=j.get('title', '').strip(), url=j.get('url') or j.get('shortlink') or '', location=loc_s, department=j.get('department') or '', posted_at=_date(j.get('published_on') or j.get('created_at')), remote=bool(j.get('telecommuting')), country_code='US' if 'US' in ccs else next(iter(ccs)) if ccs else None, description=html_to_text(text) if text else None))
        return out

    @staticmethod
    async def describe(client, slug, job_ids):
        data = await _get(client, f'https://apply.workable.com/api/v1/widget/accounts/{slug}', details='true')
        want = set(job_ids)
        out = {}
        for j in data.get('jobs', []):
            jid = j.get('shortcode') or j.get('url', '')
            if jid in want:
                out[jid] = html_to_text(' '.join((j.get(k) or '' for k in ('description', 'requirements', 'benefits'))))
        return out
DESCRIBE_LIMIT = {'greenhouse': 2000, 'workable': 2000, 'smartrecruiters': 60}
ADAPTERS = {a.name: a for a in (Greenhouse, Lever, Ashby, SmartRecruiters, Workable)}
PROBE_ORDER = ['greenhouse', 'lever', 'ashby', 'workable', 'smartrecruiters']
import re as _re
from urllib.parse import parse_qs as _parse_qs, urlparse as _urlparse
_URL_PATTERNS = [('greenhouse', _re.compile('^(?:job-)?boards(?:\\.eu)?\\.greenhouse\\.io$'), 0), ('greenhouse', _re.compile('^boards-api\\.greenhouse\\.io$'), 2), ('lever', _re.compile('^jobs\\.lever\\.co$'), 0), ('lever', _re.compile('^api\\.lever\\.co$'), 2), ('ashby', _re.compile('^jobs\\.ashbyhq\\.com$'), 0), ('ashby', _re.compile('^api\\.ashbyhq\\.com$'), 2), ('workable', _re.compile('^apply\\.workable\\.com$'), 0), ('smartrecruiters', _re.compile('^(?:jobs|careers)\\.smartrecruiters\\.com$'), 0)]
_UNSUPPORTED = {'myworkdaysite.com': 'workday', 'taleo.net': 'taleo', 'successfactors.com': 'successfactors', 'jobvite.com': 'jobvite', 'adp.com': 'adp', 'ultipro.com': 'ukg', 'ukg.net': 'ukg', 'rippling.com': 'rippling', 'jazzhr.com': 'jazzhr', 'applytojob.com': 'jazzhr', 'teamtailor.com': 'teamtailor', 'oraclecloud.com': 'oracle', 'myworkdayjobs.com': 'workday', 'icims.com': 'icims', 'bamboohr.com': 'bamboohr', 'paylocity.com': 'paylocity', 'breezy.hr': 'breezy', 'recruitee.com': 'recruitee'}
_LOCALE = _re.compile('^[a-z]{2}([-_][A-Za-z]{2})?$')
_GUID = _re.compile('^[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$')

def _parse_more(host: str, parts: list[str]) -> tuple[str, str | None] | None:
    m = _re.match('^([a-z0-9-]+)\\.(wd\\d+)\\.myworkdayjobs\\.com$', host)
    if m:
        rest = [p for p in parts if not _LOCALE.match(p)]
        if rest and rest[0] not in ('wday', 'job', 'details'):
            return ('workday', f'{m.group(1)}|{m.group(2)}|{rest[0]}')
        return ('workday', None)
    m = _re.match('^careers-([a-z0-9-]+)\\.icims\\.com$', host)
    if m:
        return ('icims', m.group(1))
    for ats_name, pat in (('bamboohr', '^([a-z0-9-]+)\\.bamboohr\\.com$'), ('recruitee', '^([a-z0-9-]+)\\.recruitee\\.com$'), ('breezy', '^([a-z0-9-]+)\\.breezy\\.hr$'), ('personio', '^([a-z0-9-]+)\\.jobs\\.personio\\.(?:com|de)$')):
        m = _re.match(pat, host)
        if m and m.group(1) not in ('www', 'api', 'app'):
            return (ats_name, m.group(1))
    if host == 'recruiting.paylocity.com':
        guid = next((p for p in parts if _GUID.match(p)), None)
        return ('paylocity', guid)
    return None

def parse_board_url(url: str) -> tuple[str, str | None] | None:
    if not url:
        return None
    u = _urlparse(url if '://' in url else 'https://' + url)
    host = (u.hostname or '').lower()
    parts = [p for p in u.path.split('/') if p]
    if host.endswith('.greenhouse.io') and 'for' in _parse_qs(u.query):
        return ('greenhouse', _parse_qs(u.query)['for'][0])
    for ats_name, host_re, idx in _URL_PATTERNS:
        if host_re.match(host) and len(parts) > idx:
            return (ats_name, parts[idx])
    m = _re.match('^([a-z0-9-]+)\\.workable\\.com$', host)
    if m and m.group(1) not in ('www', 'apply', 'jobs'):
        return ('workable', m.group(1))
    more = _parse_more(host, parts)
    if more:
        return more
    for domain, name in _UNSUPPORTED.items():
        if host == domain or host.endswith('.' + domain):
            return (name, None)
    return None
from . import ats_more as _ats_more
