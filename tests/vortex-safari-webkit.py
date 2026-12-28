"""Exercise the actual Shortcuts source against offline WebKit page fixtures.

This covers the webpage, not Apple's system Share controls or a live account.
"""
import re
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'ios'))
from generate_project import safari_script

SETUP = ROOT / 'vortex' / 'safari'
SCRIPT = (SETUP / 'shortcut.js').read_text()
SHARE = safari_script()
GUIDE = 'https://vortex.test/vision/vortex/safari/'
POST = 'https://www.facebook.com/share/v/abc/'
REEL = 'https://www.instagram.com/reel/abc/'
FILE = 'https://video.xx.fbcdn.net/movie.mp4?oh=abc%2F123&oe=1234'
IG_FILE = 'https://scontent.cdninstagram.com/video.mp4?token=1234'

# Both Safari entry points must retain the viewer's exact guardrails.
viewer = (ROOT / 'ios/App/MetaPlayback.swift').read_text()
for name in ('inspect', 'continueOnWeb', 'playInline'):
    probe = re.search(rf'static let {name} = #"""(.*?)"""#', viewer, re.DOTALL)[1]
    for script in (SCRIPT, SHARE):
        assert probe.strip().replace('document.hidden || ', '') in script, name


def check_instagram(page, native):
    """Run the real Safari shortcut and extension against the same in-page transition."""
    action = (SHARE + '\nExtensionPreprocessingJS.run({completionFunction: completion});'
              if native else SCRIPT)

    def check(markup, behavior='ready', clicks=0, expected='idle', *, label='Continue on web'):
        page.goto(REEL)
        page.evaluate("""([markup, behavior, src]) => {
          window.completed = [];
          window.clicks = [];
          window.starts = [];
          window.completion = (...args) => completed.push(args);
          document.body.insertAdjacentHTML('afterbegin', markup);
          function play(source = src) {
            const video = document.querySelector('video');
            if (behavior === 'restricted') video.setAttribute('controlslist','nodownload');
            if (behavior === 'drm') Object.defineProperty(video, 'mediaKeys', {value:{}});
            const played = {length:behavior === 'paused' ? 0 : 1};
            for (const [key,value] of Object.entries({readyState:4,videoWidth:720,videoHeight:1280,
                  played,duration:10,currentSrc:source})) Object.defineProperty(video,key,{value,configurable:true});
            video.play = async () => { starts.push(video.muted && video.playsInline); played.length = 1; };
          }
          if (behavior === 'playing' || behavior === 'drm') play();
          if (behavior === 'stream') play('blob:https://www.instagram.com/preview');
          document.addEventListener('click', event => {
            event.preventDefault();
            clicks.push(event.target.textContent.trim().replace(/\\s+/g, ' '));
            document.querySelector('[data-prompt]')?.remove();
            if (behavior === 'changed') history.replaceState({}, '', '/reel/other/');
            if (behavior !== 'timeout') setTimeout(play, 210);
          });
        }""", [markup, behavior, IG_FILE])
        page.evaluate('()=>{' + action + '\n}')
        page.wait_for_function('completed.length > 0')
        assert page.evaluate('clicks') == [label] * clicks, (native, markup, page.evaluate('clicks'))
        assert page.evaluate('starts') == ([True] if behavior == 'paused' else []), (native, markup)
        completed = page.evaluate('completed')
        if native:
            result = dict(vortexSafari=1, page=REEL, state=expected)
            if expected == 'ready':
                result.update(url=IG_FILE, width=720, height=1280, duration=10)
            assert completed == [[result]], completed
        else:
            assert completed == [[]], completed
            url = page.evaluate("window.fixtureRoot?.querySelector('a')?.href || ''")
            assert url == (IG_FILE if expected == 'ready' else ''), (expected, url)
            assert page.evaluate('!!window.fixtureRoot') == (expected != 'changed')

    button = '<div role="button"><span>Continue on web</span></div>'
    check(button + '<button>Open Instagram</button><button>Sign up</button>', clicks=1, expected='ready')
    check(button, 'playing', expected='ready')
    check(button, 'changed', 1, 'changed')
    check(button, 'restricted', 1, 'restricted')
    check(button, 'timeout', 1)
    check(button + button)
    check('<button hidden>Continue on web</button><button>Continue as Alice</button>')
    check('<a href="/accounts/login/">Continue on web</a>')
    check('<form><button>Continue on web</button></form>')
    check('<form id="login"></form><button form="login">Continue on web</button>')
    check('<input type="password">' + button)
    check('<input autocomplete="one-time-code">' + button)

    # The mobile interstitial has the exit in the header, outside the two
    # bottom buttons. A nested label and its parent are one control.
    def mobile(control):
        return f"""<div data-prompt>
          <header style="display:flex;justify-content:space-between">
            <span>Instagram</span>{control}
          </header>
          <div style="margin-top:180px">
            <span>Watch this reel in the app</span>
            <div role="button">Open Instagram</div><a href="/accounts/signup/">Sign up</a>
          </div></div>"""

    prompt = '<span dir="auto">Continue&nbsp;on web</span>'
    check(mobile(prompt), 'paused', 1, 'ready')
    check(mobile(prompt), 'stream', 1, 'ready')
    check(mobile(prompt), 'drm', 0, 'restricted')
    check(mobile('<a href="/reel/abc/"><div role="button">'+prompt+'</div></a>'), clicks=1, expected='ready')
    check(mobile('<div role="link" tabindex="0"><span>'+prompt+'</span></div>'), clicks=1, expected='ready')
    check(mobile('<a href="/reel/different/">'+prompt+'</a>'))
    check(mobile('<a href="/reel/abc/?img_index=2">'+prompt+'</a>'))
    check(mobile('<a href="https://www.instagram.com.evil.test/reel/abc/">'+prompt+'</a>'))
    check(mobile('<a href="/accounts/login/">'+prompt+'</a>'))
    check(mobile('<a href="/reel/abc/" target="_blank">'+prompt+'</a>'))
    check(mobile('<span aria-disabled="true">'+prompt+'</span>'))
    check(mobile('<span style="opacity:0">'+prompt+'</span>'))
    check(mobile('<span hidden>'+prompt+'</span>'))
    check(mobile('<input type="password">' + prompt))
    check(mobile('<input type="hidden" name="username">' + prompt), clicks=1, expected='ready')
    check(mobile('<div role="button" aria-label="Open Instagram">'+prompt+'</div>'))
    check('<article>'+prompt+'</article>')

    # Instagram also presents a desktop reminder with only an SVG label for
    # the dismiss control. The visual modal does not always have an ARIA role.
    close = """<div role="button" tabindex="0" style="position:absolute;top:15px;right:15px">
        <div><svg aria-label="Close" role="img" width="18" height="18" viewBox="0 0 24 24">
          <title>Close</title><polyline points="3,3 12,12 21,21" stroke="white"/>
          <line x1="3" y1="21" x2="21" y2="3" stroke="white"/>
        </svg></div></div>"""
    def reminder(control=close, role=''):
        return f"""<div data-prompt {role} style="position:fixed;z-index:99;left:0;right:0;top:140px;
                   padding:80px 32px 30px;background:#222;color:white">
          <div>{control}</div>
          <div><h2>Never miss a post from <span>samplecoffee</span></h2>
            <p>Sign up for Instagram to stay in the loop.</p>
            <div role="button"><span>Sign up</span></div><a href="/accounts/login/">Log in</a>
          </div></div>"""

    page.set_viewport_size({'width':900,'height':820})
    try:
        check(reminder(), 'paused', 1, 'ready', label='Close')
        adjacent = reminder().replace('<div role="button"><span>Sign up</span></div><a href="/accounts/login/">Log in</a>',
                                      '<button>Sign up</button><button>Log in</button>')
        check(adjacent, 'ready', 1, 'ready', label='Close')
        check(adjacent.replace('<button>Log in</button>', '<button hidden>Log in</button>'))
        check(reminder(), 'stream', 1, 'ready', label='Close')
        check(reminder(), 'drm', 0, 'restricted')
        check(reminder(role='role="dialog"'), 'ready', 1, 'ready', label='Close')
        check(reminder(role='role="dialog"'), 'changed', 1, 'changed', label='Close')
        check(reminder(role='role="dialog"'), 'restricted', 1, 'restricted', label='Close')
        check(reminder('<input type="password" hidden>' + close), 'ready', 1, 'ready', label='Close')
        check(reminder('<input type="password">' + close))
        check(reminder('<input autocomplete="one-time-code">' + close))
        check(reminder('<form>' + close + '</form>'))
        check(reminder('<a href="/accounts/login/">' + close + '</a>'))
        check(reminder(close.replace('aria-label="Close"', 'aria-label="Sign up"')))
        check(reminder(close.replace('<svg ', '<svg style="display:none" ')))
        check(reminder().replace('Never miss a post from', 'Confirm you are'))
        check(reminder().replace('Sign up for Instagram to stay in the loop.', 'Verify your identity'))
        check('<div role="dialog">' + close + '<span>Account confirmation</span></div>')
        check(reminder('') + '<div role="dialog">' + close + '</div>')
    finally:
        page.set_viewport_size({'width':375,'height':812})

def check_viewer_playback(page):
    """The app may need one muted play() after the choice reveals a paused video."""
    def evaluate(name):
        js = re.search(rf'static let {name} = #"""(.*?)"""#', viewer, re.DOTALL)[1]
        return page.evaluate(js)

    page.goto(REEL)
    page.evaluate("""src => {
        const v = document.querySelector('video');
        const button = document.createElement('button');
        button.textContent = 'Continue on web';
        button.onclick = () => {
            button.remove();
            const played = {length:0};
            for (const [key, value] of Object.entries({currentSrc:src, readyState:4, videoWidth:720,
                  videoHeight:1280, duration:10, played})) Object.defineProperty(v, key, {value});
            window.starts = 0;
            v.play = async () => { starts++; played.length = 1; };
        };
        document.body.prepend(button);
    }""", IG_FILE)
    assert evaluate('inspect')['state'] == 'idle'
    assert evaluate('continueOnWeb')
    assert not evaluate('continueOnWeb')
    assert evaluate('inspect')['state'] == 'idle'
    assert evaluate('playInline')
    assert not evaluate('playInline')
    assert page.evaluate("starts === 1 && document.querySelector('video').muted")
    assert evaluate('inspect')['url'] == IG_FILE


def main():
    requests = []
    errors = []

    def handle(route):
        url = route.request.url
        if url == GUIDE:
            route.fulfill(path=str(SETUP / 'index.html'), content_type='text/html')
        elif url.split('?')[0] == GUIDE + 'shortcut.js':
            route.fulfill(body=SCRIPT, content_type='text/javascript')
        elif url in (POST, REEL, 'https://www.facebook.com/login/', 'https://example.org/'):
            route.fulfill(body="""<!doctype html><meta name="viewport" content="width=device-width, initial-scale=1">
              <video style="width:290px;height:400px" playsinline></video>""", content_type='text/html')
        else:
            requests.append(url)
            route.abort()

    with sync_playwright() as pw:
        browser = pw.webkit.launch()
        page = browser.new_page(viewport={'width': 375, 'height': 812}, is_mobile=True, has_touch=True)
        page.set_default_timeout(6000)
        page.route('**/*', handle)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.add_init_script("""Object.defineProperty(navigator,'clipboard',{value:{writeText:async s=>window.copied=s}});
          const attach=Element.prototype.attachShadow;
          Element.prototype.attachShadow=function(opts){
            const shadow=attach.call(this,opts);
            if(this.dataset.vortexSafari==='video-link')window.fixtureRoot=shadow;
            return shadow;
          };""")
        page.goto(GUIDE)
        page.locator('#copyScript').click()
        page.wait_for_function("!!window.copied")
        assert page.evaluate("window.copied").strip() == SCRIPT.strip()
        assert not page.evaluate('!!window.fixtureRoot'), 'Setup page executed the shortcut'
        for width in (320,390,1024):
            page.set_viewport_size({'width':width, 'height':780})
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth + 1'), width
        page.set_viewport_size({'width':375,'height':812})
        print('WebKit setup, copy and responsive layout passed', flush=True)

        def check(site, src, restricted=False):
            page.goto(site)
            page.evaluate("""([src, restricted])=>{
              const video=document.querySelector('video');
              if(restricted)video.setAttribute('controlslist','nodownload');
              for (const [key,value] of Object.entries({readyState:4,videoWidth:720,videoHeight:1280,
                   played:{length:1},duration:38,currentSrc:src}))Object.defineProperty(video,key,{value});
              window.completed=[];
              window.completion=(...args)=>window.completed.push(args);
            }""", [src,restricted])
            page.evaluate("()=>{"+SCRIPT+"\n}")
            assert page.evaluate("completed") == [[]], 'A playback address left the webpage'
            return page.evaluate("""()=>{const dialog=window.fixtureRoot?.querySelector('dialog');
              if(!dialog?.open)return null;
              const link=dialog.querySelector('a');
              return {url:link?.href||'',label:link?.textContent||'',message:dialog.textContent,
                fits:dialog.scrollWidth<=dialog.clientWidth+1};}""")

        for site, file in [(POST, FILE),(REEL, IG_FILE)]:
            result = check(site, file)
            assert result['url'] == file and result['label'] == 'Hold to save video', result
            assert 'Download Linked File' in result['message'] and result['fits']
            page.evaluate("fixtureRoot.querySelector('button').click()")
            assert page.evaluate("!fixtureRoot.querySelector('dialog').open")
        for file in ('blob:https://www.facebook.com/abc', FILE+'&bytestart=0', 'https://example.org/video.mp4'):
            assert not check(POST, file)['url']
        assert not check(REEL, IG_FILE, restricted=True)['url']
        for site in ('https://www.facebook.com/login/','https://example.org/'):
            assert check(site, FILE) is None
        for native in (False, True):
            check_instagram(page, native)
        check_viewer_playback(page)
        print('WebKit Instagram recovery, single click, bounded wait and changed post checks passed', flush=True)
        assert not errors and not requests, (errors, requests)
        print('WebKit direct file, close, restrictions, login, unrelated hosts and no outgoing requests passed', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
