"""Real Vortex page + modules with deterministic Firebase/backend fixtures.

No production auth, provider, or network calls are permitted. These Chromium
checks cover UI/API behavior and responsive layout; they are not an iPhone or
Windows-worker end-to-end test. Screenshots are written to ignored .qa/vortex/.
"""
import json
import mimetypes
import os
import time
from pathlib import Path
from urllib.parse import urlencode, parse_qs, urlparse
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SHOTS = ROOT / '.qa' / 'vortex'
URL = 'http://127.0.0.1:8899/vision/vortex/'
BACKEND = 'https://desktop-vjt2br2.tail385c9d.ts.net'
VIDEO = dict(title='Harbor at sunset', url='https://www.youtube.com/watch?v=fixture001', source='YouTube',
             mediaType='video', width=3840, height=2160, fps=60, vcodec='avc1.640033', acodec='mp4a.40.2',
             duration=180, thumbnail=URL.replace('vortex/', 'vortex_character.png'))
AUDIO = dict(title='Evening soundtrack', url='https://example.org/audio.flac', source='Archive',
             mediaType='audio', acodec='flac', abr=1411, asr=48000, audioChannels=2, duration=240)

FIREBASE = r'''
(()=>{
 const listeners=[];
 const identity=uid=>uid?{uid,email:uid+'@example.test',displayName:uid==='alice'?'Alice Example':'Bob Example',photoURL:null,
   getIdToken:async()=>{if(window.__holdToken)await new Promise(resolve=>window.__releaseToken=resolve);return 'fixture-'+uid;}}:null;
 const auth={currentUser:identity(localStorage.getItem('__fixtureUID')),authStateReady:async()=>{}};
 window.__switchUser=uid=>{auth.currentUser=identity(uid);if(uid)localStorage.setItem('__fixtureUID',uid);else localStorage.removeItem('__fixtureUID');listeners.forEach(fn=>fn(auth.currentUser));};
 window.__firebaseCalls=[];
 window.google={accounts:{oauth2:{initTokenClient:options=>({requestAccessToken(){window.__googleRequests=(window.__googleRequests||0)+1;options.callback({access_token:'fixture-google-token'});}})}}};
 const login=async()=>{if(window.__loginError)throw {code:window.__loginError};window.__switchUser('alice');return {user:auth.currentUser};};
 window.addEventListener('storage',event=>{if(event.key==='__fixtureUID'){auth.currentUser=identity(event.newValue);listeners.forEach(fn=>fn(auth.currentUser));}});
 window.VisionFirebaseSDK={app:{getApps:()=>[],initializeApp:(config,name)=>{__firebaseCalls.push({config,name});return {name};}},auth:{
   getAuth:()=>{document.documentElement.dataset.fixtureAuthInitialized='true';return auth;},initializeAuth:(_,options)=>{window.__authInitOptions=options;document.documentElement.dataset.fixtureAuthInitialized='true';return auth;},browserPopupRedirectResolver:'POPUP',useDeviceLanguage:()=>{},onAuthStateChanged:(_,fn)=>{listeners.push(fn);return ()=>{};},
   setPersistence:async(_,value)=>{window.__persistence=value;localStorage.setItem('__fixturePersistence',value);},indexedDBLocalPersistence:'INDEXED',browserLocalPersistence:'LOCAL',
   GoogleAuthProvider:class{static credential(idToken,accessToken){return {idToken,accessToken};}setCustomParameters(value){window.__providerOptions=value;localStorage.setItem('__fixtureProvider',JSON.stringify(value));}},
   signInWithPopup:login,signInWithCredential:login,signInWithEmailAndPassword:login,createUserWithEmailAndPassword:login,
   sendPasswordResetEmail:async()=>{},signOut:async()=>window.__switchUser(null)
 }};
})();
'''


VISION = (ROOT/'Vision.html').read_text().replace((ROOT/'web/vendor/firebase.js').read_text(), FIREBASE, 1)
GATEWAY = URL.replace('vortex/', '?continue=vortex')


class Fixture:
    def __init__(self):
        self.jobs = {'alice': [], 'bob': []}
        self.vision_calls = []
        self.calls = []
        self.unexpected = []
        self.held = None
        self.hold_list = False
        self.server_version = '1.0.1'
        self.list_error = False
        self.profile_version = 'saved-vision-avatar'
        self.hold_avatar = False
        self.held_avatar = None
        self.serial = 0
        self.source_visits = []
        self.compatible_exports = True

    def new_job(self, uid='alice', **fields):
        self.serial += 1
        now = time.time()
        job = dict(id=f'job-{self.serial:04d}', requestId=f'request-{self.serial}', kind='download', quality='balanced',
                   input=VIDEO['url'], engine='yt-dlp', status='queued', phase='Queued', progress=None, error=None,
                   media=None, results=[], title=None, source=None, thumbnail=None, format='', filename=None,
                   size=0, createdAt=now, updatedAt=now, completedAt=None, expiresAt=None, cancelRequested=False,
                   resultReady=False)
        job.update(fields)
        self.jobs[uid].insert(0, job)
        return job

    @staticmethod
    def respond(route, value, status=200):
        route.fulfill(status=status, body=json.dumps(value), content_type='application/json', headers={
            'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Authorization,Content-Type',
            'Access-Control-Allow-Methods': 'GET,POST,DELETE,OPTIONS'})

    def route(self, route):
        request = route.request
        url = urlparse(request.url)
        # WebKit routes the in-memory avatar through this handler too.
        if request.url.startswith('blob:http://127.0.0.1:8899/'):
            route.continue_()
            return
        if request.url.startswith(BACKEND + '/api/venture/profile'):
            if request.method == 'OPTIONS':
                self.respond(route, {})
                return
            token = request.headers.get('authorization', '')
            uid = token.removeprefix('Bearer fixture-')
            self.calls.append(dict(path=url.path, method=request.method, uid=uid, token=token, body={}))
            if uid not in self.jobs:
                self.respond(route, {'error':'Unauthorized'}, 401)
            elif url.path.endswith('/avatar'):
                if self.hold_avatar:
                    self.hold_avatar = False
                    self.held_avatar = route
                else:
                    route.fulfill(body=(ROOT/'vortex_character.png').read_bytes(), content_type='image/png', headers={'Access-Control-Allow-Origin':'*'})
            else:
                self.respond(route, dict(hasAvatar=uid=='alice', avatarVersion=self.profile_version if uid=='alice' else None))
            return
        if request.url.startswith(BACKEND + '/api/vortex/'):
            if request.method == 'OPTIONS':
                self.respond(route, {})
                return
            token = request.headers.get('authorization', '')
            uid = token.removeprefix('Bearer fixture-')
            if '/file' in url.path and url.query:
                uid = 'alice'
            self.calls.append(dict(path=url.path, method=request.method, uid=uid, token=token,
                                   body=json.loads(request.post_data or '{}')))
            if uid not in self.jobs:
                self.respond(route, {'error': 'Unauthorized'}, 401)
                return
            tail = url.path.removeprefix('/api/vortex/')
            if tail == 'profiles':
                if request.method == 'POST':
                    assert json.loads(request.post_data) == {'provider':'facebook'}
                    self.respond(route, {'code':'x'*24, 'expiresIn':600})
                else:
                    self.respond(route, {'linked':[]})
                return
            if tail == 'capabilities':
                self.respond(route, dict(ready=True, videoFormats=['mp4','mov'], audioFormats=['m4a','mp3','wav'], searchPagination=True) if self.compatible_exports else dict(ready=True))
                return
            if tail == 'jobs':
                query = parse_qs(url.query)
                jobs = [job for job in self.jobs[uid] if not query.get('kind') or job['kind'] == query['kind'][0]]
                cursor = query.get('cursor', [''])[0]
                if cursor:
                    offset = next((index+1 for index, job in enumerate(jobs) if job['id'] == cursor), len(jobs))
                    jobs = jobs[offset:]
                result = dict(jobs=jobs[:100], nextCursor=jobs[99]['id'] if len(jobs)>100 else None, serverTime=time.time())
                if self.server_version is not None:
                    result['vortexVersion'] = self.server_version
                if request.method == 'POST':
                    self.respond(route, self.new_job(uid, **json.loads(request.post_data)), 202)
                elif self.list_error:
                    self.respond(route, dict(error='FUPCJ Server is temporarily unavailable.'), 503)
                elif self.hold_list:
                    self.hold_list = False
                    self.held = (route, json.loads(json.dumps(result)))
                else:
                    self.respond(route, result)
                return
            pieces = tail.split('/')
            job = next((job for job in self.jobs[uid] if job['id'] == pieces[1]), None) if len(pieces) > 1 else None
            if not job:
                self.respond(route, {'error': 'Not found'}, 404)
            elif tail.endswith('/cancel'):
                job.update(status='cancelled', phase='Cancelled', progress=None, cancelRequested=True)
                self.respond(route, job)
            elif tail.endswith('/ticket'):
                self.respond(route, dict(url=BACKEND+'/api/vortex/jobs/'+job['id']+'/file?ticket=fixture', expiresAt=time.time()+300))
            elif tail.endswith('/file'):
                route.fulfill(body=b'fixture media bytes', content_type='video/mp4', headers={
                    'Content-Disposition': 'attachment; filename="Harbor.mp4"', 'Access-Control-Allow-Origin':'*'})
            elif request.method == 'DELETE':
                self.jobs[uid].remove(job)
                self.respond(route, dict(deleted=True, id=job['id']))
            else:
                self.respond(route, job)
            return
        if request.url.startswith(BACKEND + '/api/'):
            self.vision_calls.append(url.path)
            if url.path == '/api/account/membership':
                self.respond(route, dict(approved=True,status='approved',admin=False))
            elif url.path == '/api/venture/workspace-preferences':
                self.respond(route, dict(launchView='venture', swipeNoticeVersion=1))
            elif url.path == '/api/health':
                self.respond(route, dict(capabilities=dict(accountProjects=True, persistentProjects=True, ventureV2=True)))
            else:
                self.respond(route, dict(projects=[], conversations=[], items=[], runs=[], saved=False))
            return
        if request.url.startswith('http://127.0.0.1:8899/vision/'):

            relative = url.path.removeprefix('/vision/') or 'index.html'
            relative = relative + 'index.html' if relative.endswith('/') else relative
            path = ROOT / relative
            if relative == 'web/vendor/firebase.js':
                route.fulfill(body=FIREBASE, content_type='application/javascript')
            elif relative == 'Vision.html':
                route.fulfill(body=VISION, content_type='text/html')
            elif path.is_file() and path.resolve().is_relative_to(ROOT.resolve()):
                route.fulfill(body=path.read_bytes(), content_type=mimetypes.guess_type(str(path))[0] or 'application/octet-stream')
            else:
                self.unexpected.append(request.url)
                route.abort()
            return
        if request.is_navigation_request() and request.url.startswith('https://www.youtube.com/watch?'):
            self.source_visits.append(request.url)
            route.fulfill(body='<title>Original media source</title>', content_type='text/html')
            return
        self.unexpected.append(request.url)
        route.abort()

    def release(self):
        route, result = self.held
        self.held = None
        try:
            self.respond(route, result)
        except Exception:
            pass  # Switching identities aborts the old account's fetch.


def sign_in(page, method='google'):
    page.wait_for_url(GATEWAY)
    page.locator('#accountGateSignIn').wait_for(state='visible')
    page.locator('#accountGateStatus').get_by_text('Sign in or create an account to continue to Vortex.', exact=True).wait_for()
    if method == 'google':
        page.locator('#accountGateSignIn').click()
    else:
        page.locator('#accountGateEmailToggle').click()
        page.locator('#accountGateEmail').fill('alice@example.test')
        page.locator('#accountGatePassword').fill('fixture-password')
        page.locator('#accountGateEmailCreate' if method == 'create' else '#accountGateEmailSignIn').click()
    page.wait_for_url(URL)
    page.wait_for_function("document.querySelector('#application') && !document.querySelector('#application').inert")


def refresh(page):
    page.locator('#refreshButton').click()
    page.wait_for_function('!document.querySelector("#refreshButton").disabled')


def submitted(page):
    page.wait_for_function('!document.querySelector("#sourceSubmit").disabled')


def next_job(page, api, previous):
    deadline = time.monotonic() + 7
    while api.jobs['alice'][0]['id'] == previous and time.monotonic() < deadline:
        page.wait_for_timeout(20)
    assert api.jobs['alice'][0]['id'] != previous, 'New media request was not submitted'
    submitted(page)
    return api.jobs['alice'][0]


def no_overflow(page):
    overflow = page.evaluate("""() => {
      const viewport = innerWidth, scroll = document.documentElement.scrollWidth;
      if (scroll <= viewport + 1) return null;
      const items = [...document.querySelectorAll('body *')].map(el => {
        const r = el.getBoundingClientRect();
        return {tag: el.tagName, id: el.id, className: typeof el.className === 'string' ? el.className.slice(0, 85) : '',
          left: Math.round(r.left), right: Math.round(r.right), width: Math.round(r.width)};
      }).filter(v => v.right > viewport + 1 || v.left < -10).slice(0, 18);
      return {viewport, scroll, items};
    }""")
    assert overflow is None, f'Horizontal page overflow: {overflow}'


def verify_lookup_feedback(browser):
    """Canonical server receipts must not silently discard a successful lookup.

    These are browser contract fixtures, not evidence that any source is
    available to the real extraction engines or FUPCJ Server.
    """
    canonical_x = 'https://x.com/moviehub222/status/2104675740168155503'
    canonical_youtube = 'https://www.youtube.com/watch?v=BaW_jenozKc&t=30'
    cases = (
        ('https://x.com/moviehub222/status/2104675740168155503/video/1?s=46', canonical_x),
        ('https://mobile.twitter.com/moviehub222/status/2104675740168155503?s=20', canonical_x),
        ('https://youtu.be/BaW_jenozKc?t=30', canonical_youtube),
        ('x.com/moviehub222/status/2104675740168155503', canonical_x),
    )

    class NormalizingFixture(Fixture):
        def new_job(self, uid='alice', **fields):
            # Match the API contract: even the POST receipt already contains
            # the normalized input, rather than echoing the submitted text.
            if fields.get('kind') == 'inspect':
                fields['input'] = dict(cases).get(fields.get('input'), fields.get('input'))
            return super().new_job(uid, **fields)

    api = NormalizingFixture()
    context = browser.new_context(viewport={'width':390, 'height':844}, has_touch=True)
    context.route('**/*', api.route)
    page = context.new_page()
    page.set_default_timeout(7000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL)
    sign_in(page)
    page.locator('#connectionStatus').get_by_text('Connected to FUPCJ Server').wait_for()

    def lookup(value):
        previous = api.serial
        page.locator('#sourceInput').fill(value)
        page.locator('#sourceInput').press('Enter')
        submitted(page)
        assert api.serial == previous + 1, 'One Find action must create one inspection'
        job = api.jobs['alice'][0]
        assert job['kind'] == 'inspect'
        page.locator('#processing').wait_for(state='visible')
        return job

    def complete(job, title='Normalized media'):
        media = {**VIDEO, 'url':job['input'], 'title':title}
        job.update(status='complete', phase='Media ready', media=media, results=[media])
        refresh(page)

    for raw, canonical in cases:
        job = lookup(raw)
        assert job['input'] == canonical and raw != canonical
        assert page.locator('#sourceInput').input_value() == raw
        complete(job)
        assert page.locator('#selection').is_visible(), 'Canonical input hid successful media'
        assert page.locator('#selectionTitle').inner_text() == 'Normalized media'
        assert page.locator('#selectionSourceLink').get_attribute('href') == canonical
        assert page.locator('#notice').is_hidden()
        assert page.locator('#processing').is_hidden()
        assert page.locator('#activityList .activity-item').count() == 0
        assert page.locator('#historyList .history-item').count() == 0

    # Equality with the canonical input is also valid, but editing the field
    # to a different source must not let an older result replace that choice.
    job = lookup(cases[0][0])
    page.locator('#sourceInput').fill(canonical_x)
    complete(job, 'Canonical field accepted')
    assert page.locator('#selectionTitle').inner_text() == 'Canonical field accepted'
    old = lookup(cases[0][0])
    page.locator('#sourceInput').fill(cases[2][0])
    complete(old, 'Do not display this old source')
    assert page.locator('#selection').is_hidden()
    assert page.locator('#sourceInput').input_value() == cases[2][0]
    replacement = lookup(cases[2][0])
    complete(replacement, 'Replacement source')
    assert page.locator('#selection').is_visible()
    assert page.locator('#selectionTitle').inner_text() == 'Replacement source'

    # Once a new lookup has been submitted, a late old completion cannot win.
    old = lookup(cases[0][0])
    replacement = lookup(cases[2][0])
    assert old['status'] == 'cancelled'
    old.update(status='complete', media={**VIDEO, 'title':'Late old result', 'url':canonical_x})
    complete(replacement, 'Newest lookup wins')
    assert page.locator('#selectionTitle').inner_text() == 'Newest lookup wins'

    # Reload restores the persisted receipt, without requiring the raw input
    # from the previous page's in-memory state.
    page.reload()
    page.locator('#selection').wait_for(state='visible')
    assert page.locator('#sourceInput').input_value() == canonical_youtube
    assert page.locator('#selectionTitle').inner_text() == 'Newest lookup wins'

    failed = lookup(cases[0][0])
    failure = 'Vortex could not retrieve this media. It may be unavailable or require sign-in.'
    failed.update(status='error', phase='Unable to finish', error=failure)
    refresh(page)
    assert page.locator('#notice').is_visible()
    assert page.locator('#notice').inner_text() == failure
    assert page.locator('#selection').is_hidden() and page.locator('#processing').is_hidden()
    refresh(page)
    assert page.locator('#notice').is_visible(), 'A history refresh erased the lookup error'

    empty = lookup(cases[0][0])
    empty.update(status='complete', phase='Media ready', media=None, results=[])
    refresh(page)
    assert page.locator('#notice').is_visible()
    assert page.locator('#notice').inner_text() == 'No downloadable media was found for that input. Try another link.'
    assert page.locator('#processing').is_hidden()

    missing = lookup(cases[0][0])
    api.jobs['alice'].remove(missing)
    refresh(page)
    assert page.locator('#notice').is_visible()
    assert page.locator('#notice').inner_text() == 'This media lookup is no longer available. Find the media again.'
    assert page.locator('#selection').is_hidden() and page.locator('#processing').is_hidden()
    assert page.locator('#connectionStatus').inner_text() == 'Connected to FUPCJ Server'
    refresh(page)
    assert page.locator('#notice').is_visible(), 'A missing lookup was silently cleared'
    recovered = lookup(cases[2][0])
    complete(recovered, 'Lookup recovered')
    assert page.locator('#selectionTitle').inner_text() == 'Lookup recovered'
    assert page.locator('#notice').is_hidden()
    no_overflow(page)
    assert not errors, errors
    assert not api.unexpected, api.unexpected
    context.close()
    print('Vortex normalized lookup: raw/canonical receipts, stale edits, replacement, restore, failures, empty results and 404 feedback passed', flush=True)


def verify_delayed_auth_restore(browser):
    """A shared Vision session must never flash Vortex's sign-in form."""
    slow_sdk = FIREBASE.replace(
        'authStateReady:async()=>{}',
        'authStateReady:()=>new Promise(resolve=>window.__completeAuthRestore=resolve)'
    )
    assert slow_sdk != FIREBASE, 'Firebase fixture no longer supports delayed hydration'

    class DelayedAuthFixture(Fixture):
        def route(self, route):
            if route.request.url == URL.replace('vortex/', 'web/vendor/firebase.js'):
                route.fulfill(body=slow_sdk, content_type='application/javascript')
            else:
                super().route(route)

    for existing_session in (True, False):
        api = DelayedAuthFixture()
        context = browser.new_context(viewport={'width': 390, 'height': 844})
        if existing_session:
            context.add_init_script("localStorage.setItem('__fixtureUID', 'alice')")
        context.route('**/*', api.route)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(URL)
        page.wait_for_function("typeof window.__completeAuthRestore === 'function'")
        assert page.locator('#authGate').is_hidden(), 'Sign-in flashed before restoration completed'
        assert page.locator('#application').is_visible(), 'Vortex shell was hidden during restoration'
        assert page.locator('#application').evaluate("el=>el.inert && el.getAttribute('aria-busy')==='true'")
        assert page.locator('#authRestoring').is_visible()
        assert not api.calls, 'Private API ran before Firebase restored the session'

        page.evaluate('__completeAuthRestore()')
        if existing_session:
            page.wait_for_function("!document.querySelector('#application').inert")
            assert page.locator('#authGate').is_hidden()
            assert page.locator('#authRestoring').is_hidden()
            assert page.locator('#application').get_attribute('aria-busy') is None
            page.wait_for_function("document.querySelector('#accountEmail').textContent === 'alice@example.test'")
        else:
            page.wait_for_url(GATEWAY)
            page.locator('#accountGateSignIn').wait_for(state='visible')
            assert page.locator('#accountGateTitle').inner_text() == 'Continue to Vortex'
            assert not api.calls, 'Signed-out user accessed a private endpoint'
        assert not errors, errors
        context.close()

    # Broken Vortex SDK offers a link to the working shared sign-in page.
    class BrokenSDKFixture(Fixture):
        def route(self, route):
            if route.request.url == URL.replace('vortex/', 'web/vendor/firebase.js') and not getattr(self, 'failed_once', False):
                self.failed_once = True
                route.fulfill(body='', content_type='application/javascript')
            else:
                super().route(route)

    api = BrokenSDKFixture()
    context = browser.new_context()
    context.route('**/*', api.route)
    page = context.new_page()
    page.goto(URL)
    page.locator('#authGate').wait_for(state='visible')
    assert 'Sign-in could not load' in page.locator('#authStatus').inner_text()
    assert page.locator('#application').is_hidden()
    assert page.locator('#authRestoring').is_hidden()
    assert not api.calls
    assert page.locator('#authGate input').count() == 0
    page.locator('#visionSignIn').click()
    sign_in(page)
    context.close()
    print('Vortex auth hydration: no login flash, no premature access, signed-out and SDK failure paths passed', flush=True)


def verify_login_gateway(browser):
    """Exercise the real Vision gate and Vortex navigation; mock only I/O."""
    for method in ('google', 'signin', 'create'):
        api = Fixture()
        context = browser.new_context(viewport={'width':390, 'height':844}, has_touch=True)
        context.route('**/*', api.route)
        page = context.new_page()
        errors = []
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(URL)
        page.wait_for_url(GATEWAY)
        page.locator('#accountGateSignIn').wait_for(state='visible')
        assert page.locator('#accountGateTitle').inner_text() == 'Continue to Vortex'
        assert page.locator('#accountGateTrial').is_hidden()
        assert page.locator('#accountTrialWarning').is_hidden()
        assert page.locator('#accountGate .trial-details').is_hidden()
        assert page.locator('#workspaceLoginView').count() == 0
        assert not api.calls and not api.vision_calls
        if method == 'google':
            page.screenshot(path=str(SHOTS / 'vision-login-gateway-390.png'))

        # A reset request and a failed login leave the destination intact.
        if method == 'signin':
            page.locator('#accountGateEmailToggle').click()
            page.locator('#accountGateEmail').fill('alice@example.test')
            page.locator('#accountGatePasswordReset').click()
            page.locator('#accountGateStatus').get_by_text('Password reset email sent', exact=False).wait_for()
            assert page.url == GATEWAY
        if method == 'google':
            page.evaluate("window.__loginError='auth/popup-closed-by-user'")
            page.locator('#accountGateSignIn').click()
            page.locator('#accountGateStatus').get_by_text('Google sign-in was closed', exact=False).wait_for()
            assert page.url == GATEWAY
        page.reload()
        sign_in(page, method)
        assert page.locator('#authGate').is_hidden()
        assert all(path=='/api/account/membership' for path in api.vision_calls), 'Vortex login opened Vision projects or preferences'
        assert page.evaluate("window.__authInitOptions?.persistence") == ['INDEXED', 'LOCAL']
        assert page.evaluate("localStorage.getItem('__fixturePersistence')") is None

        # Returning to Vortex with a saved identity needs no login or gateway.
        visits = []
        page.on('framenavigated', lambda frame: visits.append(frame.url) if frame == page.main_frame else None)
        page.reload()
        page.wait_for_function("document.querySelector('#application') && !document.querySelector('#application').inert")
        assert page.url == URL and GATEWAY not in visits

        # An explicit gateway visit with an existing session also returns.
        page.goto(GATEWAY)
        page.wait_for_url(URL)
        page.wait_for_function("document.querySelector('#application') && !document.querySelector('#application').inert")

        # Vision/Venture links share the session and keep their own destination.
        for view in ('vision', 'venture'):
            target = URL.replace('vortex/', '?view=' + view)
            page.goto(target)
            page.locator('#accountGate').wait_for(state='attached')
            page.locator('#accountGate').wait_for(state='hidden')
            if view == 'venture':
                page.locator('#visionVenture').wait_for(state='visible')
            else:
                assert page.locator('#visionVenture').is_hidden()
            expected = URL.replace('vortex/', 'venture/') if view == 'venture' else target
            page.wait_for_url(expected)
            assert page.url == expected
        assert not errors, errors
        context.close()

    # Stale trial receipts cannot divert a Vortex visitor into a Vision trial.
    api = Fixture()
    context = browser.new_context()
    context.route('**/*', api.route)
    context.add_init_script("localStorage.setItem('vision-guest-receipt-v1',JSON.stringify({deviceId:'a'.repeat(64),started:true,consumed:false}))")
    page = context.new_page()
    page.goto(GATEWAY)
    page.locator('#accountGateSignIn').wait_for(state='visible')
    assert '/api/trial/start' not in api.vision_calls
    context.close()

    class FailedLoaderFixture(Fixture):
        def route(self, route):
            if '/Vision.html?v=' in route.request.url:
                route.fulfill(status=503, body='Fixture loading failure')
            else:
                super().route(route)

    api = FailedLoaderFixture()
    context = browser.new_context()
    context.route('**/*', api.route)
    page = context.new_page()
    page.goto(GATEWAY)
    page.locator('#fallback a').click()
    page.locator('#accountGateSignIn').wait_for(state='visible')
    page.locator('#accountGateStatus').get_by_text('Sign in or create an account to continue to Vortex.', exact=True).wait_for()
    assert page.url == URL.replace('vortex/', 'Vision.html?continue=vortex')
    page.locator('#accountGateSignIn').click()
    page.wait_for_url(URL)
    context.close()

    # No arbitrary redirect URLs or previous Vortex visit can take over Vision.
    for query in ('', '?continue=https://example.org/', '?continue=//example.org/', '?continue=venture'):
        api = Fixture()
        context = browser.new_context()
        context.route('**/*', api.route)
        page = context.new_page()
        target = URL.replace('vortex/', query)
        page.goto(target)
        page.locator('#accountGateEmailToggle').wait_for(state='visible')
        assert page.locator('#workspaceLoginView').is_hidden()
        assert page.locator('#accountGateTrial').is_hidden()
        page.locator('#accountGateSignIn').click()
        page.locator('#accountGate').wait_for(state='hidden')
        # Ignored redirect parameters cannot override the saved Venture preference.
        page.locator('#visionVenture').wait_for(state='visible')
        normalized_query = '?' + urlencode({'continue': query.removeprefix('?continue=')}) if query else ''
        page.wait_for_url(URL.replace('vortex/', 'venture/') + normalized_query)
        assert not any(call['path'].startswith('/api/vortex/') for call in api.calls)
        context.close()
    print('Vision gateway: Google, email, signup, reset, failure/retry, reload, restored sessions, app destinations, trial isolation and redirect allowlist passed', flush=True)


def verify_local_video_links(page, api):
    """Direct media stays in this browser, including unsupported partial links."""
    source = page.locator('#sourceInput')
    dialog = page.locator('#localVideoDialog')
    link = dialog.locator('#localVideoLink')
    for host in ('video.test.fbcdn.net', 'scontent.test.cdninstagram.com'):
        media = f'https://{host}/fixture.mp4?oh=a%2Fb%3D%3D&oe=1234&tag=sd'
        source.fill(media)
        source.dispatch_event('paste')
        dialog.wait_for(state='visible')
        assert link.get_attribute('href') == media, 'Signed media address changed'
        assert link.get_attribute('target') == '_blank'
        assert {'noreferrer', 'noopener'} <= set(link.get_attribute('rel').split())
        assert dialog.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
        dialog.locator('.close-dialog').click()
        dialog.wait_for(state='hidden')
        page.wait_for_function("""() => !document.querySelector('#localVideoLink').hasAttribute('href')
            && !document.querySelector('#sourceInput').value""")
    source.fill('https://video.test.fbcdn.net/part.mp4?bytestart=0&byteend=993')
    source.dispatch_event('paste')
    page.locator('#notice').filter(has_text='complete').wait_for(state='visible')
    assert dialog.is_hidden() and link.get_attribute('href') is None
    assert not api.jobs['alice'] and not api.unexpected, 'Direct link triggered a job or an external request'


def verify_safari_chooser(browser):
    """Emulate iPhone Safari's user agent. The OS share sheet needs an iPhone."""
    api = Fixture()
    context = browser.new_context(viewport={'width':375,'height':760}, is_mobile=True, has_touch=True,
        user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1')
    context.add_init_script("localStorage.setItem('__fixtureUID','alice')")
    context.route('**/*', api.route)
    page = context.new_page()
    page.set_default_timeout(8000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL)
    page.locator('#connectionStatus').get_by_text('Connected to FUPCJ Server').wait_for()
    verify_local_video_links(page, api)
    page.locator('#profileButton').click()
    page.locator('#accountBrowsers').click()
    pair = page.locator('#browserDialog')
    pair.locator('#browserPair').click()
    code = pair.locator('#browserCode')
    code.wait_for(state='visible')
    assert code.input_value() == 'x'*24
    assert pair.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
    pair.locator('.close-dialog').click()
    page.wait_for_function("!document.querySelector('#browserCode').value")
    page.locator('#accountDialog .close-dialog').click()
    source = page.locator('#sourceInput')
    dialog = page.locator('#postDialog')
    post = 'https://www.facebook.com/share/v/abc123/'
    source.fill(post + '?fbclid=tracking')
    source.dispatch_event('paste')
    page.locator('#postHint').wait_for(state='visible')
    assert dialog.is_hidden() and not api.jobs['alice'], 'Paste interrupted entry or sent a private URL'
    page.locator('#privateOptions').click()
    dialog.wait_for(state='visible')
    assert page.locator('#openPost').is_hidden()
    assert page.locator('#openPost').get_attribute('href') is None
    assert 'Share → Vortex Safari' in page.locator('#postDescription').inner_text()
    assert page.locator('#postInPhone').is_hidden()
    assert page.locator('#safariSetup').get_attribute('href') == './safari/'
    assert page.locator('#postInPhone').get_attribute('href') == 'visionapp://downloads?' + urlencode({'post':post})
    assert dialog.evaluate('d=>d.scrollWidth<=d.clientWidth+1')
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value:undefined})")
    page.locator('#copyPost').click()
    page.locator('#postCopyFallback').wait_for(state='visible')
    assert page.locator('#postCopyFallback').input_value() == post
    assert not api.jobs['alice'], 'Private choice scheduled a public request'
    page.locator('#postDismiss').click()
    page.locator('#sourceSubmit').click()
    submitted(page)
    assert dialog.is_hidden()
    assert len(api.jobs['alice']) == 1 and api.jobs['alice'][0]['input'] == post
    api.jobs['alice'][0].update(status='error', error='The media website requires sign-in for this request.')
    refresh(page)
    dialog.wait_for(state='visible')
    assert dialog.locator('a[href^="http"]').count() == 0
    assert len(context.pages) == 1 and page.url == URL
    page.locator('#postDismiss').click()
    reel = 'https://www.instagram.com/reel/ABC123/'
    source.fill(reel + '?igsh=tracking')
    source.press('Enter')
    submitted(page)
    assert dialog.is_hidden()
    assert len(api.jobs['alice']) == 2 and api.jobs['alice'][0]['input'] == reel
    # The iPhone website should let the user choose Save Video without a
    # competing attachment download. Only the OS share interface is mocked.
    files = []
    page.on('download', lambda item: files.append(item.suggested_filename))
    page.evaluate('''Object.defineProperty(navigator,'canShare',{value:()=>true});
      Object.defineProperty(navigator,'share',{value:async data=>{
        window.__videoShare = {keys:Object.keys(data),type:data.files[0].type,name:data.files[0].name,
          active:navigator.userActivation.isActive};
      }});''')
    lookup = api.jobs['alice'][0]
    media = dict(VIDEO, url=reel, source='Instagram')
    lookup.update(status='complete', phase='Media ready', media=media, results=[media])
    refresh(page)
    button = page.locator('#downloadButton')
    button.click()
    download = next_job(page, api, lookup['id'])
    assert download['kind'] == 'download'
    download.update(status='complete', phase='Ready', filename='Reel.mp4', size=19,
                    format='mp4', resultReady=True, completedAt=time.time(), expiresAt=time.time()+86400)
    refresh(page)
    button.filter(has_text='Save to Photos').wait_for()
    assert 'Save Video' in page.locator('#downloadStatus').inner_text()
    assert not files and not page.evaluate('!!window.__videoShare')
    no_overflow(page)
    button.click()
    assert page.evaluate('__videoShare') == dict(keys=['files'], type='video/mp4', name='Reel.mp4', active=True)
    assert not files
    assert not errors and not api.unexpected, (errors, api.unexpected)
    print('iPhone browser: lookup, sign-in recovery, private app link and tap to share a typed video passed', flush=True)
    context.close()
    print('iPhone browser: private post chooser, direct app link and explicit public lookup passed', flush=True)


def verify_instagram_recovery(browser):
    """Drive failed lookups through the real UI with only the phone bridge stubbed."""
    api = Fixture()
    context = browser.new_context(viewport={'width':390, 'height':844}, has_touch=True)
    context.add_init_script("localStorage.setItem('__fixtureUID','alice')")
    context.route('**/*', api.route)
    page = context.new_page()
    page.set_default_timeout(7000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL)
    page.locator('#connectionStatus').get_by_text('Connected to FUPCJ Server').wait_for()
    page.evaluate("""() => {
      window.checks = []; window.cancels = 0;
      window.VisionNative = {isNative:true, openVortexPost(){throw Error('Unexpected viewer');},
        checkInstagramPost(url) { checks.push(url); return new Promise(done => window.finishCheck = done); },
        cancelInstagramCheck() { cancels++; }};
    }""")
    source = page.locator('#sourceInput')
    dialog = page.locator('#postDialog')
    def failure(url, reason='Instagram requires a signed-in session for this item.'):
        source.fill(url)
        source.press('Enter')
        submitted(page)
        api.jobs['alice'][0].update(status='error', error=reason)
        refresh(page)

    reel = 'https://www.instagram.com/reel/Ab_C-1/'
    failure(reel + '?igsh=tracking')
    page.wait_for_function('checks.length === 1')
    refresh(page)
    assert page.evaluate('checks') == [reel] and dialog.is_hidden()
    page.evaluate("finishCheck('saved')")
    page.locator('#notice').get_by_text('Saved to Photos.').wait_for()
    assert len(api.jobs['alice']) == 1 and dialog.is_hidden()
    failure(reel, 'Instagram did not return public media for this item.')
    page.wait_for_function('checks.length === 2')
    source.fill('https://www.instagram.com/reel/new/')
    page.evaluate("finishCheck('unavailable')")
    assert page.evaluate('cancels') == 1 and dialog.is_hidden()
    failure(reel, 'DRM-protected stream requires sign-in.')
    assert page.evaluate('checks.length') == 2 and dialog.is_hidden()
    for i, reason in enumerate(['Instagram did not offer one complete video on the server.',
                                'The server could not start its Instagram browser.',
                                'Instagram did not return a downloadable stream to FUPCJ Server.'], start=3):
        failure(reel, reason)
        page.wait_for_function(f'checks.length === {i}')
        page.evaluate("finishCheck('saved')")
        page.locator('#notice').get_by_text('Saved to Photos.').wait_for()
    source.fill(reel)
    source.press('Enter')
    submitted(page)
    api.jobs['alice'][0].update(status='complete', media=None, results=[])
    refresh(page)
    page.wait_for_function('checks.length === 6')
    page.evaluate("finishCheck('saved')")
    page.locator('#notice').get_by_text('Saved to Photos.').wait_for()
    failure(reel)
    page.wait_for_function('checks.length === 7')
    page.evaluate("finishCheck('unavailable')")
    dialog.wait_for(state='visible')
    assert 'Photos' in page.locator('#postDescription').inner_text()
    assert not errors and not api.unexpected and not api.source_visits, (errors, api.unexpected)
    context.close()
    print('Instagram recovery: one local check, Photos, stale input, restrictions and login fallback passed', flush=True)


def verify_native_transfer_status(browser):
    """A simulated native result must reconcile with the matching web job."""
    api = Fixture()
    context = browser.new_context(viewport={'width':390, 'height':844}, has_touch=True)
    context.add_init_script("localStorage.setItem('__fixtureUID','alice')")
    context.route('**/*', api.route)
    page = context.new_page()
    page.set_default_timeout(7000)
    errors = []
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(URL)
    page.locator('#connectionStatus').get_by_text('Connected to FUPCJ Server').wait_for()
    page.evaluate("""() => {
      window.adopted = []; window.localResult = 'active';
      window.VisionNative = {isNative:true,
        adoptVortexJob: async id => adopted.push(id),
        vortexJobStatuses: async ids => Object.fromEntries(ids.filter(id => adopted.includes(id)).map(id => [id, localResult])),
        checkInstagramPost() { throw Error('Unexpected second lookup'); }};
    }""")
    reel = 'https://www.instagram.com/reel/Fixture1/'
    source = page.locator('#sourceInput')
    source.fill(reel)
    source.press('Enter')
    submitted(page)
    lookup = api.jobs['alice'][0]
    lookup.update(status='complete', media={**VIDEO, 'source':'Instagram', 'url':reel, 'thumbnail':''})
    refresh(page)
    download = page.locator('#downloadButton')
    download.click()
    job = next_job(page, api, lookup['id'])
    page.locator('#notice').get_by_text('Download accepted', exact=False).wait_for()
    download.click()
    job.update(status='error', error='The server could not start its Instagram browser.')
    for status, message in [('failed', job['error']), ('recovering', 'Checking Instagram on this iPhone'),
                            ('photos', 'Saved to Photos on this iPhone')]:
        page.evaluate('value => window.localResult = value', status)
        refresh(page)
        for selector in ('#notice', '#activityList .item-status'):
            page.locator(selector).get_by_text(message, exact=False).wait_for()
    assert job['status'] == 'error' and len(api.jobs['alice']) == 2
    assert page.evaluate('adopted') == [job['id']]
    assert page.locator('#postHelp').is_hidden()
    assert 'Saved to Photos' in page.locator('#historyList .history-item-meta').text_content()
    assert not errors and not api.unexpected and not api.source_visits
    context.close()
    print('Native transfer UI: failure, local recovery and a simulated Photos confirmation passed', flush=True)


def run():
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as pw:
        options = {'executable_path': os.environ['CHROMIUM_PATH']} if os.environ.get('CHROMIUM_PATH') else {}
        browser = pw.chromium.launch(headless=True, **options)
        verify_instagram_recovery(browser)
        verify_native_transfer_status(browser)
        verify_safari_chooser(browser)
        verify_delayed_auth_restore(browser)
        verify_login_gateway(browser)
        verify_lookup_feedback(browser)
        for width in (320, 390, 1280):
            api = Fixture()
            context = browser.new_context(viewport={'width':width, 'height':844}, has_touch=width < 760, accept_downloads=True)
            context.route('**/*', api.route)
            page = context.new_page()
            page.set_default_timeout(7000)
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(URL)
            page.wait_for_url(GATEWAY)
            page.locator('#accountGateSignIn').wait_for(state='visible')
            assert not api.calls, 'Unauthenticated page accessed private backend'
            config = page.evaluate('__firebaseCalls[0]')
            assert config['name'] == 'vision-account-login'
            assert config['config']['projectId'] == 'visionboard-api'
            assert config['config']['appId'] == '1:150865729216:web:554423d0c7602d3a47bf25'
            no_overflow(page)
            sign_in(page)
            page.locator('#application').wait_for(state='visible')
            page.locator('#connectionStatus').get_by_text('Connected to FUPCJ Server').wait_for()
            assert page.evaluate("window.__authInitOptions?.persistence") == ['INDEXED', 'LOCAL']
            assert page.evaluate("localStorage.getItem('__fixturePersistence')") is None
            assert page.evaluate("localStorage.getItem('__fixtureProvider')") is None  # No forced account picker
            page.wait_for_function("document.querySelector('#profileImage').src.startsWith('blob:') && document.querySelector('#profileImage').naturalWidth > 0")
            assert any(call['path']=='/api/venture/profile/avatar' and call['uid']=='alice' for call in api.calls)
            assert page.locator('#selection').is_hidden() and page.locator('#processing').is_hidden()
            assert page.locator('#mediaInfo').inner_text() == ''
            # The menu reports the web release, not an assumed Windows version.
            assert page.locator('#vortexVersion').text_content() == 'v1.0.8'
            assert page.locator('#serverVersion').text_content() == 'Vortex server: v1.0.1'
            if width == 1280:
                verify_local_video_links(page, api)
            if width == 390:
                api.server_version = '1.0.2'
                refresh(page)
                assert page.locator('#serverVersion').text_content() == 'Vortex server: v1.0.2'
                assert page.locator('#vortexVersion').text_content() == 'v1.0.8'
                # Missing versions on older servers and malformed data
                # are neutral; they neither block history nor inject markup.
                for value in (None, '', '<img src=x onerror=alert(1)>', {'version':'1.0.1'}):
                    api.server_version = value
                    refresh(page)
                    assert page.locator('#serverVersion').text_content() == 'Vortex server version not reported.'
                    assert page.locator('#serverVersion *').count() == 0
                    assert page.locator('#connectionStatus').inner_text() == 'Connected to FUPCJ Server'
                api.server_version = '1.0.1'
                refresh(page)
                api.list_error = True
                refresh(page)
                assert page.locator('#serverVersion').text_content() == 'Vortex server version unavailable.'
                api.list_error = False
                refresh(page)
                page.evaluate("window.dispatchEvent(new Event('offline'))")
                assert page.locator('#serverVersion').text_content() == 'Vortex server version unavailable.'
                refresh(page)
                page.locator('#profileButton').click()
                assert page.locator('#serverVersion').is_visible()
                assert page.locator('#serverVersion').inner_text() == 'Vortex server: v1.0.1'
                page.locator('#accountDialog .close-dialog').click()
            # The header uses one scalable combined lockup, not a separate head and text.
            brand_logo = page.locator('.topbar .brand .brand-lockup')
            assert brand_logo.count() == 1
            assert brand_logo.get_attribute('src') == './brand-lockup.svg'
            assert page.locator('.topbar .brand span').count() == 0
            assert page.locator('.topbar .brand').get_attribute('aria-label') == 'Vortex home'
            assert page.locator('html').evaluate('el=>getComputedStyle(el).backgroundColor') == 'rgb(16, 19, 20)'
            page.wait_for_function("document.querySelector('.brand-lockup').naturalWidth > 0")
            dimensions = brand_logo.evaluate('el=>({width:el.naturalWidth,height:el.naturalHeight})')
            assert dimensions == {'width': 1901, 'height': 620}, dimensions
            logo_bounds = brand_logo.bounding_box()
            expected_height = 44 if width <= 380 else 48 if width <= 600 else 56
            assert abs(logo_bounds['height'] - expected_height) < 1, logo_bounds
            # The moving silver finish remains clipped to the character portion of the lockup.
            shimmer = page.locator('.brand').evaluate("""element => {
                const effect = getComputedStyle(element, '::after');
                return {animation:effect.animationName, mask:effect.webkitMaskImage || effect.maskImage,
                        width:effect.width, pointerEvents:effect.pointerEvents};
            }""")
            assert shimmer['animation'] == 'vortex-character-shimmer'
            assert 'vortex/brand-lockup.svg' in shimmer['mask']
            assert shimmer['pointerEvents'] == 'none'
            assert abs(float(shimmer['width'].removesuffix('px')) - logo_bounds['width'] * .26) < 1, shimmer

            # URL inspection is a persistent server job; unknown progress has no number.
            page.locator('#sourceInput').fill(VIDEO['url'])
            page.locator('#sourceInput').press('Enter')
            page.wait_for_function("document.querySelector('#processing').hidden===false")
            inspected = api.jobs['alice'][0]
            assert inspected['kind'] == 'inspect' and inspected['input'] == VIDEO['url']
            assert page.locator('#progressPercent').inner_text() == ''
            assert page.locator('#progressTrack').get_attribute('aria-valuenow') is None
            assert page.locator('#selection').is_hidden()
            inspected.update(status='processing', phase='Reading source metadata', progress=42.5)
            refresh(page)
            assert page.locator('#progressPercent').inner_text() == '43%'
            assert page.locator('#progressTrack').get_attribute('aria-valuenow') == '42.5'
            inspected.update(status='complete', phase='Media ready', progress=None, media=VIDEO, results=[VIDEO])
            refresh(page)
            assert page.locator('#selectionTitle').inner_text() == VIDEO['title']
            page.locator('#moisesOpenButton').wait_for(state='visible')
            page.wait_for_function("document.querySelector('#moisesOpenButton .moises-logo').naturalWidth > 0")
            download_bounds = page.locator('#downloadButton').bounding_box()
            moises_bounds = page.locator('#moisesOpenButton').bounding_box()
            for dimension in ('x', 'width', 'height'):
                assert abs(download_bounds[dimension] - moises_bounds[dimension]) < 1, f'Moises {dimension} differs from Download at {width}px'
            gap = moises_bounds['y'] - download_bounds['y'] - download_bounds['height']
            assert 8 <= gap <= 11, f'Moises must sit directly below Download at {width}px: {gap}'
            assert page.locator('#moisesOpenButton').get_attribute('aria-label') == 'Open in Moises'
            for value in ('16:9', '3840 × 2160', '60 fps', 'H.264', 'AAC'):
                assert value in page.locator('#mediaInfo').inner_text()
            assert page.locator('#processing').is_hidden()
            assert page.locator('#outputFormat').input_value() == 'mp4'
            assert page.locator('#outputFormat option').all_text_contents() == ['MP4', 'MOV']
            assert page.locator('#selectionSourceLink').get_attribute('href') == VIDEO['url']
            assert page.locator('#selectionSourceLink').get_attribute('rel') == 'noopener noreferrer'
            with page.expect_popup() as popup:
                page.locator('#selectionSourceLink').click()
            popup.value.wait_for_load_state()
            assert api.source_visits[-1] == VIDEO['url']
            popup.value.close()
            page.locator('input[name=downloadMode][value=audio]').check()
            assert page.locator('#qualityControls').is_hidden()
            assert page.locator('#outputFormat option').all_text_contents() == ['M4A', 'MP3', 'WAV']
            page.locator('#outputFormat').select_option('mp3')
            assert page.locator('#selection').is_visible()
            page.locator('input[name=downloadMode][value=video]').check()
            page.locator('#outputFormat').select_option('mov')
            no_overflow(page)
            page.screenshot(path=str(SHOTS/f'vortex-formats-{width}.png'), full_page=True)
            page.locator('input[name=quality][value=max]').check()
            assert page.locator('input[name=quality][value=max]+span').evaluate('el=>getComputedStyle(el).backgroundColor') == 'rgb(209, 186, 162)'
            page.wait_for_function("document.querySelector('#selection').getAttribute('aria-busy')==='true'")
            quality_inspect = next_job(page, api, inspected['id'])
            assert quality_inspect['kind'] == 'inspect' and quality_inspect['quality'] == 'max'
            assert page.locator('#selection').is_visible(), 'Changing quality hid selected media'
            assert '3840 × 2160' in page.locator('#mediaInfo').inner_text()
            assert page.locator('#processing').is_hidden(), 'Background quality lookup exposed the full processing display'
            assert page.locator('#downloadButton').is_enabled(), 'Background quality checks must not gray out Download'
            assert 'Checking Max quality' in page.locator('#downloadStatus').inner_text()
            quality_inspect.update(status='complete', phase='Media ready', progress=None, media=VIDEO, results=[VIDEO])
            refresh(page)
            assert page.locator('#selection').get_attribute('aria-busy') is None

            # Failed refreshes retain the prior metadata and selected quality.
            page.locator('input[name=quality][value=small]').check()
            failed_quality = next_job(page, api, quality_inspect['id'])
            page.locator('#downloadButton').click()
            page.locator('#downloadButton').click()
            assert 'Download queued' in page.locator('#downloadStatus').inner_text()
            assert not [job for job in api.jobs['alice'] if job['kind'] == 'download'], 'A queued tap must wait for the quality lookup'
            failed_quality.update(status='error', error='Fixture provider temporarily unavailable')
            refresh(page)
            assert not [job for job in api.jobs['alice'] if job['kind'] == 'download'], 'Failed quality lookup must not fall back to Balanced'
            assert 'not started' in page.locator('#downloadStatus').inner_text()
            assert page.locator('#downloadButton').is_enabled()
            assert page.locator('#selection').is_visible()
            assert page.locator('input[name=quality][value=max]').is_checked()
            assert '3840 × 2160' in page.locator('#mediaInfo').inner_text()

            # Rapid quality changes cancel superseded lookups; only the latest applies.
            page.locator('input[name=quality][value=small]').check()
            superseded = next_job(page, api, failed_quality['id'])
            page.locator('input[name=quality][value=balanced]').check()
            page.locator('input[name=quality][value=max]').check()
            latest_quality = next_job(page, api, superseded['id'])
            assert superseded['status'] == 'cancelled'
            assert latest_quality['quality'] == 'max'
            latest_quality.update(status='complete', phase='Media ready', media=VIDEO, results=[VIDEO])
            refresh(page)
            assert page.locator('input[name=quality][value=max]').is_checked()
            assert page.locator('#selection').is_visible()

            # Tap immediately after changing quality. The enabled button should
            # remember the clicked format, submit once after inspection, and
            # start the browser download once the conversion finishes.
            page.locator('input[name=quality][value=balanced]').check()
            assert page.locator('#downloadButton').is_enabled()
            page.locator('#downloadButton').click()
            page.locator('#downloadButton').click()
            assert 'Download queued' in page.locator('#downloadStatus').inner_text()
            preparing = next_job(page, api, latest_quality['id'])
            assert preparing['kind'] == 'inspect' and preparing['quality'] == 'balanced'
            assert not [job for job in api.jobs['alice'] if job['kind'] == 'download']
            preparing.update(status='complete', phase='Media ready', media=VIDEO, results=[VIDEO])
            refresh(page)
            queued_download = next_job(page, api, preparing['id'])
            assert queued_download['kind'] == 'download' and queued_download['quality'] == 'balanced'
            assert queued_download['downloadMode'] == 'video' and queued_download['videoFormat'] == 'mov'
            page.locator('#downloadStatus').get_by_text('Saving automatically when ready', exact=False).wait_for()
            page.locator('#downloadButton').click()
            assert len([job for job in api.jobs['alice'] if job['kind'] == 'download']) == 1, 'Repeated taps duplicated queued jobs'
            queued_download.update(status='processing', phase='Converting media', progress=36)
            refresh(page)
            assert '36%' in page.locator('#downloadStatus').inner_text()
            queued_download.update(status='complete', phase='Ready', progress=100, filename='Harbor.mp4', size=24,
                                   format='mp4', resultReady=True, completedAt=time.time(), expiresAt=time.time()+5*86400)
            with page.expect_download() as auto_event:
                refresh(page)
            assert auto_event.value.suggested_filename == 'Harbor.mp4'
            page.locator('#downloadFallback').wait_for(state='visible')
            assert 'File ready' in page.locator('#downloadStatus').inner_text()
            ticket_calls = len([call for call in api.calls if call['path'].endswith('/ticket')])
            refresh(page)
            assert len([call for call in api.calls if call['path'].endswith('/ticket')]) == ticket_calls, 'Auto-save requested a second ticket'
            with page.expect_download() as manual_event:
                page.locator('#downloadFallback').click()
            assert manual_event.value.suggested_filename == 'Harbor.mp4'
            before_manual = len(api.jobs['alice'])
            with page.expect_download() as retry_event:
                page.locator('#downloadButton').click()
            assert retry_event.value.suggested_filename == 'Harbor.mp4'
            assert len(api.jobs['alice']) == before_manual, 'Saving again should not re-encode a ready file'
            if width == 390:
                # Mock the native boundary; this does not test the installed iOS app.
                page.evaluate('''Object.defineProperty(navigator,'canShare',{configurable:true,value:()=>true});
                    Object.defineProperty(navigator,'share',{configurable:true,value:async value=>{window.__moisesShared={name:value.files[0].name,size:value.files[0].size,type:value.files[0].type,active:navigator.userActivation.isActive,keys:Object.keys(value)};}});''')
                page.locator('#moisesOpenButton').click()
                page.locator('#moisesStatus').get_by_text('Ready. Tap Open in Moises again', exact=False).wait_for()
                assert not page.evaluate('!!window.__moisesShared'), 'Preparing must not open the OS share interface'
                media_request = [call for call in api.calls if call['path'].endswith('/file') and call['token']][-1]
                assert media_request['uid'] == 'alice' and media_request['token'] == 'Bearer fixture-alice'
                page.locator('#moisesOpenButton').click()
                assert page.evaluate('__moisesShared') == dict(name='Harbor.mp4', size=19, type='video/mp4', active=True, keys=['files'])
                page.evaluate("Object.defineProperty(navigator,'canShare',{configurable:true,value:undefined}); Object.defineProperty(navigator,'share',{configurable:true,value:undefined});")
            if width < 760:
                # Check the iPhone setup UI in Chromium. The URL dispatch is
                # covered by vortex-moises.test.cjs; native import needs iOS.
                page.evaluate("Object.defineProperty(navigator,'userAgent',{configurable:true,value:'iPhone'});")
                before_setup = len(api.calls)
                page.locator('#moisesOpenButton').click()
                setup = page.locator('#moisesSetupDialog')
                setup.wait_for(state='visible')
                assert setup.get_by_text('Vortex to Moises', exact=True).is_visible()
                assert setup.get_by_text('Shortcut Input', exact=True).is_visible()
                assert setup.locator('a[href^="https://apps.apple.com/"]').count() == 1
                assert setup.evaluate('(node)=>node.scrollWidth <= node.clientWidth')
                bounds = setup.bounding_box()
                assert bounds['x'] >= 0 and bounds['x'] + bounds['width'] <= width
                assert bounds['y'] >= 0 and bounds['y'] + bounds['height'] <= 844
                page.screenshot(path=str(SHOTS/f'vortex-moises-setup-{width}.png'))
                page.locator('#moisesSetupDone').click()
                setup.wait_for(state='hidden')
                assert page.evaluate("localStorage.getItem('vortex:moises-shortcut:v1')") == 'ready'
                assert not any(call['method'] == 'POST' or call['path'].endswith('/file') for call in api.calls[before_setup:]), 'Setup must not export or transfer a file'
                page.locator('#moisesSetupButton').click()
                setup.wait_for(state='visible')
                setup.locator('.close-dialog').click()
                page.evaluate('delete navigator.userAgent')
            page.locator('input[name=quality][value=max]').check()
            restore_max = next_job(page, api, queued_download['id'])
            restore_max.update(status='complete', phase='Media ready', media=VIDEO, results=[VIDEO])
            refresh(page)
            assert page.locator('#downloadFallback').is_hidden()

            api.compatible_exports = False
            before = len(api.jobs['alice'])
            page.locator('#downloadButton').click()
            page.locator('#notice').get_by_text('Update Vision PC on FUPCJ Server', exact=False).wait_for()
            assert len(api.jobs['alice']) == before, 'An outdated worker must not silently return MKV'
            api.compatible_exports = True
            page.locator('#downloadButton').click()
            downloaded = next_job(page, api, restore_max['id'])
            page.locator(f'#activityList [data-id="{downloaded["id"]}"]').wait_for()
            assert downloaded['kind'] == 'download' and downloaded['quality'] == 'max'
            assert downloaded['downloadMode'] == 'video' and downloaded['videoFormat'] == 'mov'
            assert downloaded['requestId'] != inspected['requestId']
            downloaded.update(status='processing', phase='Downloading source media', progress=27, media=VIDEO)
            refresh(page)
            assert page.locator(f'#activityList [data-id="{downloaded["id"]}"] .source-thumbnail').get_attribute('href') == VIDEO['url']
            assert page.locator('#progressPercent').inner_text() == '27%'
            page.locator('#terminalLine').get_by_text('Downloading source media', exact=True).wait_for()
            page.wait_for_timeout(350)
            no_overflow(page)
            page.screenshot(path=str(SHOTS/f'vortex-processing-{width}.png'), full_page=True)
            # Accepted work remains in the sidebar archive after a page reload.
            page.reload()
            page.locator(f'#historyList [data-id="{downloaded["id"]}"]').wait_for(state='attached')
            assert page.locator('#authGate').is_hidden()
            assert page.locator('#activityList .activity-item').count() == 0, 'Past sessions must not appear in current activity'
            assert page.locator('#historyList').get_by_text(VIDEO['title'], exact=True).count() == 1
            assert page.locator('#selectionTitle').inner_text() == VIDEO['title']
            assert page.locator('#processing').is_hidden(), 'Past session progress must not show on main page'
            downloaded.update(status='complete', phase='Ready', progress=100, filename='Harbor.mp4', size=24,
                              format='mp4', resultReady=True, completedAt=time.time(), expiresAt=time.time()+5*86400)
            refresh(page)
            row = page.locator(f'#historyList [data-id="{downloaded["id"]}"]')
            assert row.locator('.history-item-meta').inner_text().startswith('Ready')
            assert row.locator('.history-source').get_attribute('target') == '_blank'
            assert row.locator('.history-source').get_attribute('href') == VIDEO['url']
            page.screenshot(path=str(SHOTS/f'vortex-ready-{width}.png'), full_page=True)
            page.locator('#menuButton').click()
            page.locator('#openDownloadHistory').click()
            row.locator('.history-actions').click()
            page.locator('#saveFile').wait_for(state='visible')
            assert page.locator('#shareFile').is_hidden(), 'Unavailable native sharing must not be advertised'
            assert page.locator('#saveFile').get_attribute('href').startswith(BACKEND+'/api/vortex/jobs/'+downloaded['id']+'/file?ticket=')
            assert 'save to Files' in page.locator('#actionStatus').inner_text()
            with page.expect_download() as event:
                page.locator('#saveFile').click()
            assert event.value.suggested_filename == 'Harbor.mp4'
            page.locator('#actionDialog .close-dialog').click()
            if width == 390:
                # Browser API stubs exercise two-tap native sharing without an OS UI.
                page.evaluate('''Object.defineProperty(navigator,'canShare',{configurable:true,value:()=>true});
                    Object.defineProperty(navigator,'share',{configurable:true,value:async value=>{window.__shared={name:value.files[0].name,size:value.files[0].size,title:value.title};}});''')
                row.locator('.history-actions').click()
                page.locator('#shareFile').wait_for(state='visible')
                page.locator('#shareFile').click()
                page.get_by_role('button', name='Share file', exact=True).wait_for()
                assert not page.evaluate('!!window.__shared'), 'Native share must wait for a fresh user gesture'
                page.locator('#shareFile').click()
                assert page.evaluate('__shared') == dict(name='Harbor.mp4', size=19, title=VIDEO['title'])
                page.locator('#actionDialog .close-dialog').click()
                page.evaluate("Object.defineProperty(navigator,'canShare',{configurable:true,value:()=>false})")
                row.locator('.history-actions').click()
                page.locator('#shareFile').click()
                page.locator('#actionStatus').get_by_text('This file cannot be shared by your browser. Use Save file instead.').wait_for()
                assert page.locator('#saveFile').is_visible()
                page.locator('#actionDialog .close-dialog').click()

            # Every past item exposes a three-dot action menu, including on mobile.
            row.locator('.history-actions').click()
            page.locator('#deleteJob').click()
            page.locator('#confirmNo').click()
            assert row.count() == 1
            page.locator('#deleteJob').click()
            page.locator('#confirmYes').click()
            row.wait_for(state='detached')
            assert downloaded not in api.jobs['alice']
            assert page.locator(f'#historyList [data-id="{downloaded["id"]}"]').count() == 0
            page.locator('#downloadHistoryDialog > button').click()

            # Cancel active work; completed/expired work exposes different actions.
            page.locator('input[name=downloadMode][value=audio]').check()
            page.locator('#outputFormat').select_option('mp3')
            previous_job = api.jobs['alice'][0]['id']
            page.locator('#downloadButton').click()
            cancelled = next_job(page, api, previous_job)
            assert cancelled['downloadMode'] == 'audio' and cancelled['audioFormat'] == 'mp3'
            assert cancelled['quality'] == 'max'
            page.locator(f'#activityList [data-id="{cancelled["id"]}"] .icon-button').click()
            assert page.locator('#deleteJob').is_visible(), 'Queued jobs can be deleted permanently'
            assert page.locator('#cancelJob').is_visible(), 'Cancelled jobs remain in history'
            page.locator('#cancelJob').click()
            page.locator('#actionDialog').wait_for(state='hidden')
            assert api.jobs['alice'][0]['status'] == 'cancelled'
            # The dialog closes before the refreshed job list finishes loading.
            page.locator(f'#activityList [data-id="{cancelled["id"]}"] .item-status').get_by_text('Cancelled', exact=True).wait_for()
            page.locator('input[name=downloadMode][value=video]').check()
            page.locator(f'#activityList [data-id="{cancelled["id"]}"] .icon-button').click()
            page.locator('#retryJob').click()
            assert page.locator('#reexportPanel').is_visible()
            assert page.locator('#reexportMode').input_value() == 'audio'
            assert page.locator('#reexportFormat').input_value() == 'mp3'
            page.locator('#reexportFormat').select_option('wav')
            page.locator('#reexportSubmit').click()
            retried = next_job(page, api, cancelled['id'])
            assert retried['downloadMode'] == 'audio' and retried['audioFormat'] == 'wav', 'New format must be applied'
            assert cancelled['audioFormat'] == 'mp3', 'Original export must remain unchanged'
            # Deleting a queued re-export removes both the history record and
            # the pending automatic save instead of leaving a ghost download.
            page.locator('#menuButton').click()
            page.locator('#openDownloadHistory').click()
            new_row = page.locator(f'#historyList [data-id="{retried["id"]}"]')
            new_row.locator('.history-actions').click()
            assert page.locator('#cancelJob').is_visible() and page.locator('#deleteJob').is_visible()
            page.locator('#deleteJob').click()
            page.locator('#confirmYes').click()
            new_row.wait_for(state='detached')
            assert retried not in api.jobs['alice']
            page.locator('#downloadHistoryDialog > button').click()
            expired = api.new_job(status='expired', phase='File expired', media={**VIDEO, 'title':'Expired archive'}, expiresAt=time.time()-1)
            refresh(page)
            assert page.locator(f'#activityList [data-id="{expired["id"]}"]').count() == 0
            page.locator('#menuButton').click()
            page.locator('#openDownloadHistory').click()
            page.locator(f'#historyList [data-id="{expired["id"]}"] .history-actions').click()
            assert page.locator('#saveFile').is_hidden() and page.locator('#cancelJob').is_hidden()
            assert page.locator('#retryJob').is_visible() and page.locator('#deleteJob').is_visible()
            page.locator('#actionDialog .close-dialog').click()
            page.locator('#downloadHistoryDialog > button').click()

            # Search results are server data, rendered as text, then re-inspected.
            page.locator('#sourceInput').fill('evening music')
            page.locator('#sourceInput').press('Enter')
            submitted(page)
            search = api.jobs['alice'][0]
            assert search['input'] == 'evening music' and search['kind'] == 'inspect'
            matches = [{**AUDIO, 'title':'Evening <img onerror=alert(1)> soundtrack', 'thumbnail':VIDEO['thumbnail']}]
            matches += [{**VIDEO, 'title':f'Video result {i}', 'url':f'https://www.youtube.com/watch?v=video{i:06}'} for i in range(15)]
            search.update(status='complete', phase='Search complete', results=matches, searchNextPage=1)
            refresh(page)
            assert page.locator('#resultList .search-result').count() == 16
            assert page.locator('#resultList .item-title img').count() == 0
            page.locator('#resultList .search-result').first.scroll_into_view_if_needed()
            page.wait_for_function("document.querySelector('#resultList img').naturalWidth>0")
            page.locator('#loadMoreResults').scroll_into_view_if_needed()
            more = next_job(page, api, search['id'])
            assert more['searchPage'] == 1 and more['input'] == search['input']
            assert page.locator('#resultList .search-result').count() == 16
            assert page.locator('#searchResults').is_visible()
            more.update(status='complete', results=[matches[-1], {**VIDEO, 'title':'A later result', 'url':'https://www.youtube.com/watch?v=later000001'}], searchNextPage=2)
            refresh(page)
            assert page.locator('#resultList .search-result').count() == 17, 'Later pages must append without duplicates'
            page.locator('#loadMoreResults').scroll_into_view_if_needed()
            failed_more = next_job(page, api, more['id'])
            failed_more.update(status='error', error='Search temporarily unavailable')
            refresh(page)
            assert page.locator('#searchStatus').inner_text() == 'Search temporarily unavailable'
            assert page.locator('#resultList .search-result').count() == 17
            page.locator('#loadMoreResults').click()
            last = next_job(page, api, failed_more['id'])
            assert last['searchPage'] == 2
            last.update(status='complete', results=[], searchNextPage=None)
            refresh(page)
            assert page.locator('#loadMoreResults').is_hidden()
            assert page.locator('#resultList .search-result').count() == 17
            no_overflow(page)
            page.locator('#resultList .search-result').first.scroll_into_view_if_needed()
            page.screenshot(path=str(SHOTS/f'vortex-search-{width}.png'), full_page=True)
            page.locator('#resultList .search-result').first.click()
            submitted(page)
            audio = api.jobs['alice'][0]
            assert audio['input'] == AUDIO['url'] and audio['kind'] == 'inspect'
            audio.update(status='complete', phase='Media ready', media=AUDIO, results=[AUDIO])
            refresh(page)
            assert page.locator('#selectionTitle').inner_text() == AUDIO['title']
            assert page.locator('#qualityControls').is_hidden() and page.locator('#originalAudio').is_visible()
            for value in ('flac', '1411 kbps', '48 kHz', 'Stereo'):
                assert value in page.locator('#mediaInfo').inner_text()
            before_audio_job = api.jobs['alice'][0]['id']
            page.locator('#downloadButton').click()
            audio_download = next_job(page, api, before_audio_job)
            assert audio_download['kind'] == 'download' and audio_download['quality'] == 'max'

            # Menu traps focus, shares links, closes with Escape, and respects motion settings.
            page.locator('#menuButton').click()
            page.wait_for_timeout(350)
            assert page.locator('#navigation nav a').all_text_contents() == ['Vision', 'Venture']
            assert page.locator('#navigation nav a').nth(0).get_attribute('href') == '../?view=vision'
            assert page.locator('#navigation nav a').nth(1).get_attribute('href') == '../?view=venture'
            assert page.locator('#navigation nav svg').count() == 0, 'App links should be text-only'
            assert page.locator('#navigation nav [aria-current]').count() == 0, 'Vortex should not link to itself'
            assert page.locator('#navigation .nav-brand-name').inner_text() == 'Vortex'
            version = page.locator('#navigation #vortexVersion')
            assert version.inner_text() == 'v1.0.8'
            assert version.get_attribute('aria-label') == 'Vortex web app version ' + version.inner_text().removeprefix('v')
            name_box = page.locator('#navigation .nav-brand-name').bounding_box()
            version_box = version.bounding_box()
            links_box = page.locator('#navigation nav').bounding_box()
            assert abs(name_box['x'] - version_box['x']) < 1, 'Version is not aligned with the Vortex name'
            assert version_box['y'] >= name_box['y'] + name_box['height'], 'Version overlaps the brand'
            assert version_box['y'] + version_box['height'] <= links_box['y'], 'Version overlaps the app links'
            assert page.locator('#navigation .nav-brand-head img').get_attribute('src') == '../vortex_character.png'
            head = page.locator('#navigation .nav-brand-head')
            # Animated transforms temporarily alter the rendered box; the base
            # character dimensions must remain 33×45 CSS pixels.
            dims = head.evaluate("el=>({width:getComputedStyle(el).width,height:getComputedStyle(el).height})")
            assert dims == {'width':'33px','height':'45px'}, dims
            assert head.evaluate("el=>getComputedStyle(el).animationName") == 'vortex-head-enter'
            font = page.locator('#navigation .nav-brand-name').evaluate(
                "el=>({family:getComputedStyle(el).fontFamily,size:getComputedStyle(el).fontSize,color:getComputedStyle(el).color})")
            assert 'Lilita One' in font['family'] and font['size'] == '30px', font
            assert font['color'] == page.locator('#navigation nav a').first.evaluate('el=>getComputedStyle(el).color')
            assert page.locator('#mainContent').evaluate('el=>el.inert')
            no_overflow(page)
            page.screenshot(path=str(SHOTS/f'vortex-menu-{width}.png'), full_page=True)
            page.locator('#menuSignOut').focus()
            page.keyboard.press('Tab')
            assert page.evaluate('document.activeElement.textContent') == 'Vision'
            page.keyboard.press('Tab')
            assert page.evaluate('document.activeElement.textContent') == 'Venture'
            page.keyboard.press('Tab')
            assert page.evaluate('document.activeElement.id') == 'closeMenu'
            page.keyboard.press('Escape')
            assert page.locator('#navigation').is_hidden()
            assert page.evaluate('document.activeElement.id') == 'menuButton'
            page.emulate_media(reduced_motion='reduce')
            assert page.locator('#progressFill').evaluate('el=>getComputedStyle(el).animationName') == 'none'
            assert page.locator('.brand').evaluate("el=>getComputedStyle(el,'::after').animationName") == 'none'
            page.locator('#menuButton').click()
            assert head.evaluate("el=>getComputedStyle(el).animationName") == 'none'
            page.keyboard.press('Escape')

            # Download history remains reachable beyond the first 100 records.
            if width == 390:
                for index in range(102):
                    api.new_job(status='cancelled', phase='Cancelled', media={**VIDEO, 'title':f'Older media {index}'})
                refresh(page)
                page.locator('#menuButton').click()
                page.locator('#openDownloadHistory').click()
                assert page.locator('#loadOlder').is_visible()
                expected = len([job for job in api.jobs['alice'] if job['kind'] == 'download'])
                page.locator('#loadOlder').click()
                page.wait_for_function('count=>document.querySelectorAll("#historyList .history-item").length===count', arg=expected)
                assert page.locator('#loadOlder').is_hidden()
                page.locator('#downloadHistoryDialog > button').click()
                refresh(page)
                page.locator('#menuButton').click()
                page.locator('#openDownloadHistory').click()
                assert page.locator('#historyList .history-item').count() == expected, 'Refresh collapsed loaded history'
                assert page.locator('#activityList .activity-item').count() < expected, 'Older history leaked into main activity'
                page.locator('#downloadHistoryDialog > button').click()

            # An in-flight Alice history result must not reappear after switching to Bob.
            # The same boundary must protect a delayed private Vision avatar.
            api.profile_version = 'changed-avatar'
            api.hold_avatar = True
            page.locator('#profileButton').click()
            deadline = time.monotonic() + 7
            while api.held_avatar is None and time.monotonic() < deadline:
                page.wait_for_timeout(20)
            assert api.held_avatar is not None
            page.locator('#accountDialog .close-dialog').click()
            api.server_version = '1.0.2'
            api.hold_list = True
            # A scheduled refresh may consume the held request and disable the
            # button first. Dispatch without waiting for actionability: either
            # request exercises the same response/account isolation boundary.
            page.locator('#refreshButton').dispatch_event('click')
            deadline = time.monotonic() + 7
            while api.held is None and time.monotonic() < deadline:
                page.wait_for_timeout(20)
            assert api.held is not None
            api.server_version = None
            page.evaluate("__switchUser('bob')")
            api.release()
            try:
                api.held_avatar.fulfill(body=(ROOT/'vortex_character.png').read_bytes(), content_type='image/png', headers={'Access-Control-Allow-Origin':'*'})
            except Exception:
                pass  # The old identity's request was aborted.
            page.wait_for_timeout(150)
            assert page.locator('#activityList .activity-item').count() == 0
            assert page.locator('#historyList .history-item').count() == 0, 'Previous account history leaked'
            assert page.locator('#selection').is_hidden() and page.locator('#searchResults').is_hidden()
            assert page.locator('#sourceInput').input_value() == ''
            assert page.locator('#accountEmail').inner_text() == 'bob@example.test'
            assert page.locator('#profileImage').is_hidden(), 'Alice profile image leaked into Bob account'
            assert page.locator('#profileImage').get_attribute('src') is None
            assert not page.locator('#notice').inner_text(), 'Old-account errors leaked into new account'
            page.wait_for_function("document.querySelector('#serverVersion').textContent === 'Vortex server version not reported.'")
            assert page.locator('#serverVersion').text_content() == 'Vortex server version not reported.', 'A stale version survived the account switch'
            page.locator('#profileButton').click()
            page.locator('#accountSignOut').click()
            page.locator('#confirmYes').click()
            page.wait_for_url(GATEWAY)
            page.locator('#accountGateSignIn').wait_for(state='visible')
            assert page.locator('#accountGateTitle').inner_text() == 'Continue to Vortex'
            assert not errors, errors
            assert not api.unexpected, api.unexpected
            assert all(call['token'].startswith('Bearer fixture-') for call in api.calls if not (call['path'].endswith('/file') and not call['token']))
            print(f'{width}px: auth, inspection/search, metadata, quality, real progress, recovery, files, cancellation, deletion, expiry, account race and layout passed', flush=True)
            context.close()
        browser.close()


if __name__ == '__main__':
    run()

