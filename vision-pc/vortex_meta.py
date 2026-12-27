"""Narrow input contract shared by the browser and the processor. No network."""
import base64
import json
import re
from urllib.parse import parse_qs, parse_qsl, unquote, urlencode, urlsplit

PROVIDERS = ('facebook', 'instagram')


def _https(value, limit):
    if (not isinstance(value, str) or len(value) > limit or not value.isascii()
            or re.search(r'[\s\\#\x00-\x1f\x7f]', value)):
        return None
    try:
        p = urlsplit(value)
        if p.scheme == 'https' and p.hostname and p.netloc == p.hostname:
            return p
    except ValueError:
        pass
    return None


def meta_post(value):
    """Accept post routes only. Drop every parameter except the post identity."""
    p = _https(value, 2048)
    if not p or any(part in ('.', '..') for part in p.path.split('/')):
        return None
    base = 'https://' + p.hostname + p.path
    if p.hostname in ('instagram.com', 'www.instagram.com', 'm.instagram.com'):
        if 'img_index' in parse_qs(p.query, keep_blank_values=True):
            return None  # Only the dedicated gallery adapters honor attachment selection.
        if re.fullmatch(r'/(?:[\w.]+/)?(?:reels?|p|tv)/[\w-]+/?|/share/(?:reel/)?[\w-]+/?', p.path):
            return 'instagram', base
    if p.hostname == 'fb.watch' and re.fullmatch(r'/[\w-]+/?', p.path):
        return 'facebook', base
    if p.hostname not in ('facebook.com', 'www.facebook.com', 'm.facebook.com', 'mbasic.facebook.com'):
        return None
    if re.fullmatch(r'/(?:share/(?:[vrp]/)?[\w-]+|reels?/\d+|(?:[\w.]+/)?(?:videos|posts)/(?:[\w.-]+/)?[\w-]+|groups/[\w.]+/(?:posts|permalink)/[\w-]+)/?', p.path):
        return 'facebook', base
    query = parse_qs(p.query, keep_blank_values=True)
    if re.fullmatch(r'/(?:watch|watch/live|video\.php)/?', p.path):
        keys = ('v',)
    elif p.path in ('/story.php', '/permalink.php'):
        keys = ('story_fbid', 'id')
    else:
        return None
    for key in keys:
        if len(query.get(key, ())) != 1 or not re.fullmatch(r'[0-9]+' if key == 'v' else r'[a-zA-Z0-9_-]+', query[key][0]):
            return None
    return 'facebook', base + '?' + urlencode([(key, query[key][0]) for key in keys])


def media_url(value):
    """Only intact, complete MP4 URLs. Never change signed fields or remove byte bounds."""
    p = _https(value, 8192)
    if not p or not re.fullmatch(r'(?:[a-z0-9-]+\.)+(?:fbcdn\.net|cdninstagram\.com)', p.hostname):
        return ''
    path = unquote(p.path).lower()
    if (not path.endswith('.mp4') or re.search(r'(?:^|[/_.-])(?:dash|hls|manifest|init|(?:seg(?:ment)?|chunk|frag(?:ment)?)\d*)(?:[/_.-]|$)', path)):
        return ''
    for key, item in parse_qsl(p.query, keep_blank_values=True):
        key = key.lower().replace('_', '').replace('-', '')
        if key in ('bytestart', 'byteend', 'byterange', 'startbyte', 'endbyte', 'range', 'bytes',
                   'seg', 'segment', 'chunk', 'frag', 'fragment', 'dash', 'manifest'):
            return ''
        if key in ('tag', 'format', 'type', 'mime', 'quality') and re.search(r'dash|hls|audio|video[_-]?only', item, re.I):
            return ''
        if key == 'efg':
            # A DASH track can have the same extension as a progressive file.
            try:
                metadata = json.loads(base64.urlsafe_b64decode(item + '==='))
                tag = str(metadata.get('vencode_tag', '')).lower()
                if 'dash' in tag or 'hls' in tag:
                    return ''
            except (ValueError, TypeError, AttributeError, RecursionError):
                pass
    return value
