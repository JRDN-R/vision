"""Exercise the actual Shortcuts source against offline WebKit page fixtures.

This covers the webpage, not Apple's system Share controls or a live account.
"""
from pathlib import Path
from playwright.sync_api import sync_playwright, expect

ROOT = Path(__file__).resolve().parents[1]
SETUP = ROOT / 'vortex' / 'safari'
SCRIPT = (SETUP / 'shortcut.js').read_text()
GUIDE = 'https://vortex.test/vision/vortex/safari/'
POST = 'https://www.facebook.com/share/v/abc/'
REEL = 'https://www.instagram.com/reel/abc/'
FILE = 'https://video.xx.fbcdn.net/movie.mp4?oh=abc%2F123&oe=1234'
IG_FILE = 'https://scontent.cdninstagram.com/video.mp4?token=1234'

# Keep the eligible formats, player selection and explicit restrictions in sync.
probe = (ROOT/'ios/App/MetaPlayback.swift').read_text().split('#"""')[1].split('"""#')[0]
assert probe.strip().replace('document.hidden || ', '') in SCRIPT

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
        assert not errors and not requests, (errors, requests)
        print('WebKit direct file, close, restrictions, login, unrelated hosts and no outgoing requests passed', flush=True)
        browser.close()


if __name__ == '__main__':
    main()
