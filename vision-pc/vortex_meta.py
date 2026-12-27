"""Narrow input contract shared by the browser and the processor. No network."""
import base64
import json
import math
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
    return media_details(value)[0]


def media_details(value):
    """Return the intact trusted URL and any required progressive mux duration."""
    required_duration = None
    saw_efg = False
    p = _https(value, 8192)
    if not p or not re.fullmatch(r'(?:[a-z0-9-]+\.)+(?:fbcdn\.net|cdninstagram\.com)', p.hostname):
        return '', None
    path = unquote(p.path).lower()
    if (not path.endswith('.mp4') or re.search(r'(?:^|[/_.-])(?:dash|hls|manifest|init|(?:seg(?:ment)?|chunk|frag(?:ment)?)\d*)(?:[/_.-]|$)', path)):
        return '', None
    for key, item in parse_qsl(p.query, keep_blank_values=True):
        key = key.lower().replace('_', '').replace('-', '')
        if key in ('bytestart', 'byteend', 'byterange', 'startbyte', 'endbyte', 'range', 'bytes',
                   'seg', 'segment', 'chunk', 'frag', 'fragment', 'dash', 'manifest'):
            return '', None
        if key in ('tag', 'format', 'type', 'mime', 'quality') and re.search(r'dash|hls|audio|video[_-]?only', item, re.I):
            return '', None
        if key == 'efg':
            if saw_efg:
                return '', None
            saw_efg = True
            # A DASH track can have the same extension as a progressive file.
            try:
                metadata = json.loads(base64.urlsafe_b64decode(item + '==='))
                tag = str(metadata.get('vencode_tag', '')).lower()
                if 'hls' in tag:
                    return '', None
                if 'dash' in tag:
                    # Instagram labels some progressive MP4s with the source
                    # encode recipe. Accept only this exact mixed tag, and
                    # require a whole, muxed file of the declared duration.
                    if (not p.hostname.endswith('.cdninstagram.com') or required_duration is not None
                            or not re.fullmatch(r'xpv_progressive\.instagram\.clips\.c[0-9]+\.[0-9]{2,4}\.dash_baseline_[0-9]+_v[0-9]+', tag)
                            or not re.fullmatch('[1-9][0-9]{0,29}', str(metadata.get('xpv_asset_id')))):
                        return '', None
                    seconds = metadata.get('duration_s')
                    if type(seconds) not in (float, int) or not 0 < seconds < 32 * 3600 or not math.isfinite(seconds):
                        return '', None
                    required_duration = seconds
            except (ValueError, TypeError, AttributeError, RecursionError):
                pass
    return value, required_duration
