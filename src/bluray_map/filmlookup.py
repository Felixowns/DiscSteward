"""Identify a film from a disc title plus its measured running time.

Only a cleaned-up disc title is sent, never file names or paths. A title alone is
weak evidence (remakes share names), so callers must also check the running time.
"""
from __future__ import annotations
import json
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from .discdb import ENDPOINT

AGENT = 'DiscSteward/0.3 (Linux port)'
WIKIDATA = 'https://www.wikidata.org/w/api.php?'
MINUTES = {'Q7727': 1, 'Q11574': 1 / 60, 'Q25235': 60}
# Words that MakeMKV and disc authors add around the real title.
NOISE = {'dvd', 'bluray', 'bd', 'ws', 'fs', 'widescreen', 'fullscreen', 'disc', 'disk', 'ntsc', 'pal',
         'title', 'na', 'us', 'r1', 'se'}
EDITIONS = '''query($t: String) { mediaItems(where: { title: { eq: $t } }, first: 10) { nodes {
 title year releases { title discs { format titles { duration item { title type } } } } } } }'''


def clean_title(value) -> str:
    """'DIE_HARD_2_DISC_1' -> 'DIE HARD 2'."""
    text = re.sub(r'[_\s]+', ' ', str(value or '')).strip()
    text = re.sub(r'\b(?:disc|disk|d)\s?\d{1,2}$', '', text, flags=re.I).strip()
    words = text.split(' ')
    while len(words) > 1 and words[-1].casefold() in NOISE: words.pop()
    return ' '.join(words) if words[0].casefold() not in NOISE or len(words) > 1 else ''


def title_key(value) -> str:
    """Compare titles ignoring case, accents, punctuation and a leading article."""
    text = unicodedata.normalize('NFKD', str(value or '')).encode('ascii', 'ignore').decode().casefold()
    text = re.sub(r"['’]", '', text).replace('&', ' and ')
    words = re.findall(r'[a-z0-9]+', text)
    if len(words) > 1 and words[0] in ('a', 'an', 'the'): words = words[1:]
    return ' '.join(words)


def _json(request, timeout=15):
    with urllib.request.urlopen(request, timeout=timeout) as response: return json.loads(response.read())


def _wikidata(**query):
    url = WIKIDATA + urllib.parse.urlencode({**query, 'format': 'json'})
    for wait in (5, 20, None):
        try:
            data = _json(urllib.request.Request(url, headers={'User-Agent': AGENT}))
            # A refusal can also arrive as a normal reply; it must not look like "no such film".
            if 'error' not in data: return data
            problem = OSError(f"Wikidata: {data['error'].get('code')}")
        except urllib.error.HTTPError as error:
            if error.code not in (429, 503): raise
            problem = error
        if wait: time.sleep(wait)
    raise problem


def _values(claims, name):
    return [v for v in (c['mainsnak'].get('datavalue', {}).get('value') for c in claims.get(name, [])) if v]


def film_candidates(title) -> list[dict]:
    """Films and TV specials with this title: [{title, year, minutes, url}]."""
    found = _wikidata(action='query', list='search', srlimit=20,
                      srsearch=f'{title} haswbstatement:P2047 haswbstatement:P577')
    ids = [row['title'] for row in found.get('query', {}).get('search', [])]
    if not ids: return []
    entities = _wikidata(action='wbgetentities', ids='|'.join(ids), props='labels|aliases|claims',
                         languages='en|mul')['entities']
    wanted = title_key(title); results = []
    for key in ids:
        entity = entities.get(key, {}); claims = entity.get('claims', {})
        # IMDb title IDs exclude the songs, albums and games that share film names.
        if not any(str(v).startswith('tt') for v in _values(claims, 'P345')): continue
        # Wikidata keeps names shared by all languages under 'mul' instead of 'en'.
        labels = [entity.get('labels', {}).get(k, {}).get('value') for k in ('en', 'mul')]
        label = next(filter(None, labels), '')
        names = [n for n in labels if n] + [a['value'] for k in ('en', 'mul')
                                            for a in entity.get('aliases', {}).get(k, [])]
        if not label or wanted not in map(title_key, names): continue
        minutes = [float(v['amount']) * MINUTES[unit] for v in _values(claims, 'P2047')
                   if (unit := v['unit'].rsplit('/', 1)[-1]) in MINUTES]
        years = [int(v['time'][1:5]) for v in _values(claims, 'P577')]
        if minutes and years:
            results.append({'title': label, 'year': min(years), 'minutes': minutes,
                            'url': f'https://www.wikidata.org/wiki/{key}'})
    return results


def identify_film(titles, seconds) -> tuple[dict | None, list[dict]]:
    """Return (certain film or None, all same-title candidates).

    Certain means exactly one film has this title and a running time within
    three minutes. Anything else is left for a person to decide.
    """
    seen = {}
    for title in titles:
        if not title_key(title): continue
        for film in film_candidates(title): seen[film['url']] = film
        fits = [f for f in seen.values() if min(abs(m - seconds / 60) for m in f['minutes']) <= 3]
        if len(fits) == 1: return fits[0], list(seen.values())
        if fits: break
    return None, list(seen.values())


def edition_titles(film) -> list[dict]:
    """Named titles from every TheDiscDb release of this film: [{seconds, title, type}]."""
    body = json.dumps({'query': EDITIONS, 'variables': {'t': film['title']}}).encode()
    data = _json(urllib.request.Request(ENDPOINT, data=body, headers={
        'Content-Type': 'application/json', 'Accept': 'application/json', 'User-Agent': AGENT}))
    rows = []
    for media in ((data.get('data') or {}).get('mediaItems') or {}).get('nodes') or []:
        if str(media.get('year')) != str(film['year']): continue
        for release in media.get('releases') or []:
            for disc in release.get('discs') or []:
                rows.extend(named_rows(disc.get('titles')))
    return rows


def named_rows(titles) -> list[dict]:
    rows = []
    for row in titles or []:
        item = row.get('item') or {}
        try: h, m, s = map(float, row['duration'].split(':'))
        except (KeyError, ValueError, AttributeError): continue
        if item.get('title'): rows.append({'seconds': h * 3600 + m * 60 + s, 'title': item['title'],
                                           'type': item.get('type') or 'Extra'})
    return rows
