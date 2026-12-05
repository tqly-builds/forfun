from __future__ import annotations
import re
from urllib.parse import urlparse

def is_web_url(url: str | None) -> bool:
    if not isinstance(url, str) or not url or url != url.strip() or any((c in url for c in '\r\n\t')):
        return False
    try:
        u = urlparse(url)
    except ValueError:
        return False
    return u.scheme in ('http', 'https') and bool(u.netloc)
LEVEL_INTERN = 'intern'
LEVEL_ENTRY = 'entry'
LEVEL_MID = 'unspecified'
LEVEL_SENIOR = 'senior'
_INTERN = re.compile('\\b(intern|interns|internship|co-?op|summer (analyst|associate)|apprentice(ship)?)\\b', re.I)
_ENTRY = re.compile('\\b(new ?grad(uate)?|graduate|university|campus|entry[- ]level|early[- ]career|junior|jr\\.?|trainee|fellow(ship)?|associate (software|engineer|data|analyst|developer|scientist)|level (i|1)|(engineer|developer|analyst|scientist|designer|specialist|accountant|technician) (i|1))\\b', re.I)
_SENIOR = re.compile('\\b(senior|sr\\.?|principal|lead|manager|director|head|vp|vice president|chief|architect|president|partner|distinguished|fellow engineer|iv|v|4|5)\\b', re.I)

def level(title: str) -> str:
    t = title or ''
    if _INTERN.search(t):
        return LEVEL_INTERN
    if _SENIOR.search(t):
        return LEVEL_SENIOR
    if _ENTRY.search(t):
        return LEVEL_ENTRY
    return LEVEL_MID
US_STATES = {'AL': 'alabama', 'AK': 'alaska', 'AZ': 'arizona', 'AR': 'arkansas', 'CA': 'california', 'CO': 'colorado', 'CT': 'connecticut', 'DE': 'delaware', 'DC': 'district of columbia', 'FL': 'florida', 'GA': 'georgia', 'HI': 'hawaii', 'ID': 'idaho', 'IL': 'illinois', 'IN': 'indiana', 'IA': 'iowa', 'KS': 'kansas', 'KY': 'kentucky', 'LA': 'louisiana', 'ME': 'maine', 'MD': 'maryland', 'MA': 'massachusetts', 'MI': 'michigan', 'MN': 'minnesota', 'MS': 'mississippi', 'MO': 'missouri', 'MT': 'montana', 'NE': 'nebraska', 'NV': 'nevada', 'NH': 'new hampshire', 'NJ': 'new jersey', 'NM': 'new mexico', 'NY': 'new york', 'NC': 'north carolina', 'ND': 'north dakota', 'OH': 'ohio', 'OK': 'oklahoma', 'OR': 'oregon', 'PA': 'pennsylvania', 'RI': 'rhode island', 'SC': 'south carolina', 'SD': 'south dakota', 'TN': 'tennessee', 'TX': 'texas', 'UT': 'utah', 'VT': 'vermont', 'VA': 'virginia', 'WA': 'washington', 'WV': 'west virginia', 'WI': 'wisconsin', 'WY': 'wyoming', 'PR': 'puerto rico'}
_NAME_TO_CODE = {v: k for k, v in US_STATES.items()}
_CITY_TO_STATE = {'san francisco': 'CA', 'los angeles': 'CA', 'san jose': 'CA', 'san diego': 'CA', 'palo alto': 'CA', 'mountain view': 'CA', 'sunnyvale': 'CA', 'menlo park': 'CA', 'santa clara': 'CA', 'sacramento': 'CA', 'irvine': 'CA', 'oakland': 'CA', 'bay area': 'CA', 'seattle': 'WA', 'bellevue': 'WA', 'redmond': 'WA', 'new york city': 'NY', 'nyc': 'NY', 'brooklyn': 'NY', 'boston': 'MA', 'cambridge, ma': 'MA', 'austin': 'TX', 'dallas': 'TX', 'houston': 'TX', 'chicago': 'IL', 'denver': 'CO', 'atlanta': 'GA', 'miami': 'FL', 'washington dc': 'DC', 'washington, d.c.': 'DC', 'pittsburgh': 'PA', 'philadelphia': 'PA', 'salt lake city': 'UT', 'phoenix': 'AZ', 'portland': 'OR'}
_US_WORDS = re.compile('\\b(united states|u\\.s\\.a?\\.?|usa|us|america|nationwide)\\b', re.I)
_REMOTE = re.compile('\\b(remote|anywhere|distributed|work from home|wfh)\\b', re.I)
_NON_US_WORDS = ('canada', 'toronto', 'vancouver', 'montreal', 'ottawa', 'calgary', 'ontario', 'quebec', 'british columbia', 'alberta', 'mexico', 'guadalajara', 'monterrey', 'brazil', 'sao paulo', 'são paulo', 'argentina', 'buenos aires', 'colombia', 'bogota', 'medellin', 'chile', 'santiago', 'peru', 'lima', 'costa rica', 'uruguay', 'united kingdom', 'uk', 'england', 'scotland', 'london', 'manchester', 'edinburgh', 'ireland', 'dublin', 'germany', 'berlin', 'munich', 'hamburg', 'frankfurt', 'france', 'paris', 'netherlands', 'amsterdam', 'spain', 'madrid', 'barcelona', 'portugal', 'lisbon', 'italy', 'milan', 'rome', 'poland', 'warsaw', 'krakow', 'sweden', 'stockholm', 'denmark', 'copenhagen', 'norway', 'oslo', 'finland', 'helsinki', 'switzerland', 'zurich', 'geneva', 'austria', 'vienna', 'belgium', 'brussels', 'czech', 'prague', 'romania', 'bucharest', 'hungary', 'budapest', 'ukraine', 'kyiv', 'serbia', 'belgrade', 'bulgaria', 'sofia', 'greece', 'athens', 'turkey', 'istanbul', 'israel', 'tel aviv', 'estonia', 'lithuania', 'latvia', 'india', 'bangalore', 'bengaluru', 'hyderabad', 'pune', 'mumbai', 'delhi', 'new delhi', 'chennai', 'gurgaon', 'gurugram', 'noida', 'kolkata', 'ahmedabad', 'pakistan', 'bangladesh', 'sri lanka', 'china', 'beijing', 'shanghai', 'shenzhen', 'guangzhou', 'hangzhou', 'suzhou', 'chengdu', 'nanjing', 'wuhan', "xi'an", 'hong kong', 'macau', 'taiwan', 'taipei', 'hsinchu', 'taichung', 'kaohsiung', 'japan', 'tokyo', 'osaka', 'korea', 'seoul', 'singapore', 'philippines', 'manila', 'vietnam', 'ho chi minh', 'hanoi', 'indonesia', 'jakarta', 'malaysia', 'kuala lumpur', 'thailand', 'bangkok', 'australia', 'sydney', 'melbourne', 'brisbane', 'new zealand', 'auckland', 'uae', 'dubai', 'abu dhabi', 'saudi', 'riyadh', 'qatar', 'doha', 'egypt', 'cairo', 'nigeria', 'lagos', 'kenya', 'nairobi', 'south africa', 'cape town', 'johannesburg', 'morocco', 'emea', 'apac', 'latam', 'europe', 'asia')
_NON_US = re.compile('\\b(' + '|'.join((re.escape(w) for w in _NON_US_WORDS)) + ')\\b', re.I)

def parse_location(loc: str, country_code: str | None=None) -> dict:
    text = loc or ''
    states: set[str] = set()
    for code in re.findall(',\\s*([A-Z]{2})\\b', text) + ([text.strip()] if len(text.strip()) == 2 else []):
        if code in US_STATES:
            states.add(code)
    low = text.lower()
    for name, code in _NAME_TO_CODE.items():
        if re.search(f'\\b{re.escape(name)}\\b', low):
            states.add(code)
    for city, code in _CITY_TO_STATE.items():
        if city in low:
            states.add(code)
    remote = bool(_REMOTE.search(text))
    cc = (country_code or '').upper()
    if cc:
        us = cc in ('US', 'USA')
    elif states or _US_WORDS.search(text):
        us = True
    elif _NON_US.search(text):
        us = False
    else:
        us = None
    if us is False:
        states = set()
    return {'states': sorted(states), 'remote': remote, 'us': us}
_EVERGREEN = re.compile("\\b(general application|open application|talent (community|pool|network|pipeline)|future (opportunities|openings|roles)|expression of interest|don'?t see (a|the|your) (role|position|job)|join our (talent|team)$|submit (your|a) resume|resume drop|always (hiring|accepting)|evergreen|pipeline (role|requisition|posting))\\b", re.I)
_CLEARANCE = re.compile('(\\bts\\s*/\\s*sci\\b|\\btop secret\\b|\\bsecret clearance\\b|\\bclearance required\\b|\\bactive (secret|clearance)\\b|\\bpolygraph\\b|\\bcleared\\b|\\bus citizens? only\\b|\\bu\\.s\\. citizens? only\\b|\\bsecurity clearance\\b)', re.I)
_REQ_ID = re.compile('(\\(|\\[)?\\b(req(uisition)?|job|jr|r|id)\\s*[#:-]?\\s*\\d{3,}\\b(\\)|\\])?', re.I)

def is_evergreen(title: str) -> bool:
    return bool(_EVERGREEN.search(title or ''))

def needs_clearance(title: str) -> bool:
    return bool(_CLEARANCE.search(title or ''))

def fingerprint(title: str, location: str) -> str:
    t = _REQ_ID.sub(' ', (title or '').lower())
    t = re.sub('[^a-z0-9]+', ' ', t).strip()
    loc = re.sub('[^a-z0-9]+', ' ', (location or '').lower()).strip()
    return f'{t}|{loc}'
import html as _html
_TAG = re.compile('<[^>]+>')

def html_to_text(s: str) -> str:
    if not s:
        return ''
    s = _html.unescape(_html.unescape(s))
    s = re.sub('<(br|/p|/li|/div|/h\\d)[^>]*>', '\n', s, flags=re.I)
    return re.sub('[ \\t\\r\\f\\v]+', ' ', _TAG.sub(' ', s)).strip()
_SENTENCE = re.compile('(?<=[.!?;])\\s+|\\n+')
_US = '(?:u\\.?\\s?s\\.?|united states|american)'
_CITIZEN = [re.compile(f'\\b(must|required to|requires?|requirement|need to|needs to|have to|should)\\b.{{0,40}}\\b{_US}\\s+(citizen|citizenship|national)', re.I), re.compile(f'\\b{_US}\\s+citizenship\\b.{{0,30}}\\b(is\\s+)?(required|needed|mandatory|a must|requirement)', re.I), re.compile(f'\\b(only\\s+{_US}\\s+citizens|{_US}\\s+citizens?\\s+only)\\b', re.I), re.compile('\\b(must|required to|requires?|need to)\\b.{0,40}\\b(green card|permanent resident|lawful permanent)', re.I), re.compile(f'\\b(must|required to|requires?|need to)\\b.{{0,30}}\\b{_US}\\s+persons?\\b', re.I), re.compile('\\b(active|current|obtain|maintain|eligib\\w*|ability to (obtain|get)|requires?)\\b.{0,40}\\b(security|secret|top secret|ts/?sci|government|dod|public trust)\\s*clearance', re.I), re.compile('\\b(security|secret|ts/?sci)\\s+clearance\\b.{0,25}\\b(is\\s+)?(required|needed|mandatory)', re.I)]
_NOT_REQUIRED = re.compile("\\b(not|n't|never|no)\\s+(be\\s+)?(required|require|need|needed|necessary|must)\\b", re.I)
_SPONSOR_WORD = re.compile('\\b(sponsor\\w*|h-?1b|visa support|work visa|immigration support)\\b', re.I)
_NEGATIVE = re.compile("\\b(not|unable|cannot|can't|won't|will not|no|without|ineligible|n't)\\b", re.I)
_POSITIVE = re.compile('\\b(sponsorship (is |may be )?(available|offered|provided|possible)|will sponsor|(we|company) (do )?(offer|provide|support)s? (visa |h-?1b )?sponsorship|open to sponsor\\w*|able to sponsor|happy to sponsor|can sponsor)\\b', re.I)

def eligibility_flags(text: str) -> tuple[set[str], str]:
    flags: set[str] = set()
    note = ''
    text = re.sub('\\bU\\.\\s?S\\.(\\s?A\\.)?', 'US', text or '', flags=re.I)
    text = re.sub('\\b(e\\.g|i\\.e|etc|inc|corp|ltd|co)\\.', '\\1', text, flags=re.I)
    for sent in _SENTENCE.split(text):
        if len(sent) > 600:
            sent = sent[:600]
        if 'citizenship' not in flags and (not _NOT_REQUIRED.search(sent)) and any((p.search(sent) for p in _CITIZEN)):
            flags.add('citizenship')
            note = note or sent.strip()[:200]
        if 'no_sponsorship' not in flags and _SPONSOR_WORD.search(sent) and _NEGATIVE.search(sent) and (not _POSITIVE.search(sent)):
            flags.add('no_sponsorship')
            note = note or sent.strip()[:200]
        if len(flags) == 2:
            break
    return (flags, note)
