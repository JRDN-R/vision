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
for name in ('inspect', 'continueOnWeb'):
    probe = re.search(rf'static let {name} = #"""(.*?)"""#', viewer, re.DOTALL)[1]
    for script in (SCRIPT, SHARE):
        assert probe.strip().replace('document.hidden || ', '') in script, name


def check_instagram(page, native):
    """Run the real Safari shortcut and extension against the same in-page transition."""
    action = (SHARE + '\nExtensionPreprocessingJS.run({completionFunction: completion});'
              if native else SCRIPT)

    def check(markup, behavior='ready', clicks=0, expected='idle'):
        page.goto(REEL)
        page.evaluate("""([markup, behavior, src]) => {
          window.completed = [];
          window.clicks = [];
          window.completion = (...args) => completed.push(args);
          document.body.insertAdjacentHTML('afterbegin', markup);
          function play() {
            const video = document.querySelector('video');
            if (behavior === 'restricted') video.setAttribute('controlslist','nodownload');
            for (const [key,value] of Object.entries({readyState:4,videoWidth:720,videoHeight:1280,
                  played:{length:1},duration:10,currentSrc:src})) Object.defineProperty(video,key,{value});
          }
          if (behavior === 'playing') play();
          document.addEventListener('click', event => {
            event.preventDefault();
            clicks.push(event.target.textContent.trim());
            if (behavior === 'changed') history.replaceState({}, '', '/reel/other/');
            if (behavior !== 'timeout') setTimeout(play, 210);
          });
        }""", [markup, behavior, IG_FILE])
        page.evaluate('()=>{' + action + '\n}')
        page.wait_for_function('completed.length > 0')
        assert page.evaluate('clicks') == ['Continue on web'] * clicks, (native, markup)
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
