import {BACKEND, accountEpoch, authError, initAuth, request, signOut, user} from './auth.js?v=1.0.8&rev=moises.1';
import '../mobile-menu-swipe.js?rev=swipe.1';

const $ = id => document.getElementById(id);
const ACTIVE = new Set(['queued', 'processing']);
const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
const state = {jobs:[], olderJobs:new Map(), cursor:null, olderLoaded:false, revision:0, selected:null, inspectId:'', inspectInput:'', appliedInspect:'', quality:'balanced', pending:false, menu:false, timer:0, polling:false, pollEpoch:0, failures:0, actionId:'', actionEpoch:0, share:null, ticket:null, terminal:'', terminalTimer:0, animation:null, requestIds:new Map()};
Object.assign(state, {profile:null, avatarURL:'', profileLoading:false, selectedQuality:'balanced', qualityTimer:0, quietInspection:false, qualityRefreshing:false});
Object.assign(state, {downloadMode:'video', videoFormat:'mp4', audioFormat:'m4a', searchQuery:'', searchNextPage:null, searchSeen:new Set(), searchBusy:false, appendSearch:false, searchFailed:false, lookupGeneration:0});
Object.assign(state, {queuedDownload:null, submittingDownload:null, autoSaveJobs:new Map(), readyDownload:null, downloadError:''});
Object.assign(state, {nativeTransfers:new Map(), nativeStatuses:new Map(), nativePoll:0});
Object.assign(state, {sessionJobs:new Set(), deletedIds:new Set(), historyLoaded:false, visitEpoch:0});
Object.assign(state, {moisesContext:null, moisesPrepared:null, moisesPreparing:null, moisesSharing:null});
Object.assign(state, {moisesShortcutConfigured:false, moisesShortcutRequest:null});
const MOISES_SHORTCUT_NAME = 'Vortex to Moises';
const MOISES_SHORTCUT_SETUP_KEY = 'vortex:moises-shortcut:v1';
try { state.moisesShortcutConfigured = localStorage.getItem(MOISES_SHORTCUT_SETUP_KEY) === 'ready'; } catch {}
const FILE_SHARE_LIMIT = 32 * 1024 * 1024;
const MEDIA_MIME_TYPES = Object.freeze({mp4:'video/mp4', mov:'video/quicktime', m4a:'audio/mp4', mp3:'audio/mpeg', wav:'audio/wav'});
const searchObserver = 'IntersectionObserver' in window ? new IntersectionObserver(entries => {
  if (entries.some(entry => entry.isIntersecting) && !state.searchFailed) void loadMoreResults();
}, {rootMargin:'240px'}) : null;
const icons = {
  media:'<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="m10 8 6 4-6 4Z"/></svg>',
  more:'<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/></svg>'
};
function safeURL(value) { try { const url = new URL(value); return ['https:', 'http:'].includes(url.protocol) ? url.href : ''; } catch { return ''; } }
function jobPath(id) { if (!/^[\w-]{1,120}$/.test(id || '')) throw new Error('Invalid media job.'); return '/vortex/jobs/' + encodeURIComponent(id); }
function getJob(id) { return state.jobs.find(job => job.id === id); }
function seconds(value) { return Number.isFinite(Number(value)) ? Number(value) * 1000 : 0; }
function sizeLabel(value) { const n = Number(value); if (!(n > 0)) return ''; if (n < 1024) return Math.round(n) + ' B'; const unit = n >= 1073741824 ? 1073741824 : n >= 1048576 ? 1048576 : 1024; return (n / unit).toFixed(n / unit < 10 ? 1 : 0) + ' ' + (unit === 1073741824 ? 'GB' : unit === 1048576 ? 'MB' : 'KB'); }
function durationLabel(value) { const n = Math.round(Number(value)); if (!(n > 0)) return ''; return n >= 3600 ? Math.floor(n / 3600) + ':' + String(Math.floor(n % 3600 / 60)).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0') : Math.floor(n / 60) + ':' + String(n % 60).padStart(2, '0'); }
function expiryLabel(value) { const remaining = seconds(value) - Date.now(); if (!(remaining > 0)) return 'Retention ended'; const minutes = Math.ceil(remaining / 60000), days = Math.floor(minutes / 1440), hours = Math.floor(minutes % 1440 / 60); return 'Deletes in ' + (days ? days + 'd ' + hours + 'h' : hours ? hours + 'h ' + minutes % 60 + 'm' : minutes + 'm'); }
function sourceLabel(media) { if (media?.source) return String(media.source); try { return new URL(media?.url).hostname.replace(/^www\./, ''); } catch { return ''; } }
function titleFor(job) { return job.media?.title || job.title || (job.kind === 'inspect' ? 'Finding media' : job.input) || 'Media download'; }
function notice(message = '', error = false) { $('notice').textContent = message; $('notice').hidden = !message; $('notice').classList.toggle('error', error); }
// Keep direct playback links out of the public queue.
function clearPostHelp() {
  if (state.instagramCheck) {
    state.instagramCheck = null;
    try { Promise.resolve(window.VisionNative?.cancelInstagramCheck?.()).catch(() => {}); } catch {}
    notice();
  }
  if (state.nativePostJob) { state.nativePostJob = null; notice(); }
  if ($('localVideoDialog').open) $('localVideoDialog').close();
  $('localVideoLink').removeAttribute('href');
  $('postHint').hidden = true;
  $('privateOptions').onclick = null;
  $('postHelp').hidden = true;
  $('postHelp').onclick = null;
  $('postBrowsers').onclick = null;
  $('copyPost').onclick = null;
  $('postCopyFallback').value = '';
  $('postCopyFallback').hidden = true;
  $('safariActions').hidden = true;
  if ($('postDialog').open) $('postDialog').close();
  for (const id of ['openPost', 'postInPhone']) {
    $(id).removeAttribute('href');
    $(id).onclick = null;
    $(id).hidden = true;
  }
}
function isAppleBrowser() {
  return isAppleMobile() && !window.VisionNative?.isNative && !window.VisionNative?.openVortexPost;
}
function showPostOptions(post, source = '') {
  const dialog = $('postDialog'), link = $('openPost'), phone = $('postInPhone'), epoch = accountEpoch();
  const native = typeof window.VisionNative?.openVortexPost === 'function';
  const current = () => epoch === accountEpoch() && dialog.open && user() &&
    (!source || $('sourceInput').value.trim() === source);
  $('postTitle').textContent = post.provider + ' video options';
  // An ordinary provider link can launch the Facebook or Instagram app.
  // Neither app can hand playback back to this web page.
  const apple = isAppleBrowser();
  $('postBrowsers').onclick = () => {
    if (!current()) return;
    dialog.close();
    openBrowserSettings(post.provider.toLowerCase());
  };
  $('safariActions').hidden = !apple;
  $('postNativeOptions').open = false;
  $('postCopyFallback').value = '';
  $('postCopyFallback').hidden = true;
  $('copyPost').onclick = null;
  phone.hidden = !apple;
  link.hidden = apple;
  if (!native && state.browserProfiles?.includes(post.provider.toLowerCase())) {
    link.hidden = phone.hidden = $('safariActions').hidden = true;
    link.removeAttribute('href');
    phone.removeAttribute('href');
    $('postTitle').textContent = 'Check your saved browser';
    $('postDescription').textContent = 'If ' + post.provider + ' needs you to sign in again, reconnect on the server PC.';
    $('postDetails').textContent = 'A post may also be unavailable or use a protected stream.';
  } else if (apple) {
    link.removeAttribute('href');
    link.onclick = null;
    $('postTitle').textContent = 'Save in Safari';
    $('postDescription').textContent = 'Paste the post link into Safari’s address bar. Sign in on ' + post.provider + ', play the video, then tap Share → Vortex Safari.';
    $('postDetails').textContent = 'First time? Set up the Apple shortcut below. No Vision app needed. Supported videos save in Safari, outside Vortex history.';
    const copy = $('copyPost'), fallback = $('postCopyFallback');
    copy.textContent = 'Copy post link';
    const copyLink = async () => {
      if (!current() || copy.onclick !== copyLink) return;
      try {
        await navigator.clipboard.writeText(post.url);
        if (!current() || copy.onclick !== copyLink) return;
        copy.textContent = 'Link copied';
        $('postDetails').textContent = 'After sharing, hold the video link and choose Download Linked File. Only complete video files are supported.';
      } catch {
        if (!current() || copy.onclick !== copyLink) return;
        fallback.value = post.url;
        fallback.hidden = false;
        fallback.focus();
        fallback.select();
        $('postDetails').textContent = 'Copy the selected link and paste it into Safari’s address bar.';
      }
    };
    copy.onclick = copyLink;
    phone.href = 'visionapp://downloads?post=' + encodeURIComponent(post.url);
    phone.onclick = event => {
      if (!current()) { event.preventDefault(); return; }
      dialog.close();
    };
  } else {
    phone.removeAttribute('href');
    phone.onclick = null;
    $('postDescription').textContent = native
      ? 'Sign in if asked and play the video. Tap Save to Photos when a complete file is available.'
      : 'Pair your ' + post.provider + ' browser on the server PC to use your saved sign-in for post links.';
    $('postDetails').textContent = native
      ? 'Your login stays in a private window on this iPhone. Closing it ends the session. Some streams can’t be saved.'
      : 'Opening the post won’t start a Vortex download.';
    link.href = post.url;
    link.textContent = native ? 'Open private viewer' : 'View post on ' + post.provider + ' ↗';
    link.onclick = event => {
      if (!current() || link.href !== post.url) { event.preventDefault(); return; }
      vortexOpenPost(post, event, message => {
        if (current()) $('postDetails').textContent = message;
      });
    };
  }
  if (!dialog.open) dialog.showModal();
}
function showLocalVideo(input) {
  clearPostHelp();
  $('sourceInput').value = '';
  const file = vortexMediaURL(input);
  if (!file) {
    notice('Use a complete Facebook or Instagram video file link. A stream or partial clip cannot be saved here.', true);
    return;
  }
  const expiry = new URL(file).searchParams.get('oe');
  if (/^[a-f0-9]{8}$/i.test(expiry) && parseInt(expiry, 16) * 1000 <= Date.now()) {
    notice('This video link has expired. Play the video again and copy a fresh link.', true);
    return;
  }
  notice();
  $('localVideoLink').href = file;
  $('localVideoInstructions').textContent = isAppleMobile()
    ? 'Touch and hold the link, then choose Download Linked File.'
    : 'Right-click the link and choose Save Link As or Download Linked File.';
  $('localVideoDialog').showModal();
}
// A paste alone must not send a potentially private post to the worker.
// The arrow / Enter explicitly checks it without opening another app.
function submitSource(pasted = false) {
  const input = $('sourceInput').value.trim();
  if (vortexIsMediaInput(input)) return showLocalVideo(input);
  if (input.length > 2048) return notice('Use a shorter link or search phrase.', true);
  const post = isAppleBrowser() && vortexPost(input);
  if (post && user()) {
    if (pasted) {
      clearPostHelp();
      const epoch = accountEpoch();
      const paired = state.browserProfiles?.includes(post.provider.toLowerCase());
      $('postLookupInfo').textContent = paired ? 'Tap the arrow to check this post in your saved ' + post.provider + ' browser on the server PC.' : 'Tap the arrow to check this post on the Vortex server.';
      $('privateOptions').textContent = paired ? 'Manage saved browser' : 'Private post? Save in Safari';
      $('postHint').hidden = false;
      $('privateOptions').onclick = () => {
        if (epoch !== accountEpoch() || !user() || $('postHint').hidden || $('sourceInput').value.trim() !== input) return;
        if (paired) openBrowserSettings(post.provider.toLowerCase());
        else showPostOptions(post, input);
      };
      return;
    }
    if (state.pending) return;
    $('sourceInput').value = post.url;
    void inspect(post.url);
  } else if (!pasted || safeURL(input)) void inspect(input);
}
async function offerPostHelp(input, message, prompt, lookup = false) {
  const original = vortexPost(input);
  const relayFailure = message === 'The server could not start its Instagram browser. The protected network relay failed its startup check.';
  const playerFailure = original?.provider === 'Instagram' &&
    /could not start its Instagram browser|did not offer one complete video|did not return a (?:downloadable stream|playable video)|no downloadable (?:public )?media was found|did not return this media/i.test(message);
  const post = playerFailure || /saved browser|connected browser/i.test(message) ? original : vortexRestrictedPost(input, message);
  if (!post || !user()) return;
  $('postHelp').hidden = false;
  $('postHelp').textContent = post.provider + ' video options';
  $('postHelp').onclick = () => showPostOptions(post);
  const canPrompt = () => prompt && !document.hidden && !state.menu && !document.querySelector('dialog[open]');
  const needsLogin = /sign[ -]?in|signed[ -]in|log[ -]?in|private (?:account|post|video|media)|friends[ -]only|authentication required/i.test(message);
  if (canPrompt() && post.provider === 'Instagram' && typeof window.VisionNative?.checkInstagramPost === 'function' &&
      (relayFailure || !/verification|captcha|saved browser|connected browser|rate.limit|limiting requests|too many requests|protected|drm|vision account|firebase|session could not be verified/i.test(message))) {
    // A failed download already belongs to the native manager. Only a
    // foreground inspection needs a new, local check. Never enqueue the
    // player's private URL or put it in the workspace.
    if (!lookup) return;
    const check = state.instagramCheck = {epoch:accountEpoch(), input:$('sourceInput').value.trim()};
    notice();
    let result;
    try { result = await window.VisionNative.checkInstagramPost(post.url); } catch {}
    if (state.instagramCheck !== check || check.epoch !== accountEpoch() || !user() ||
        $('sourceInput').value.trim() !== check.input) return;
    state.instagramCheck = null;
    if (result === 'saved' || result === 'exported') {
      notice(result === 'saved' ? 'Saved to Photos.' : 'Video saved.');
      $('postHelp').hidden = true;
      return;
    }
    if (result === 'cancelled') return;
    notice(message, true);
  }
  if (canPrompt() && needsLogin) showPostOptions(post);
}
// Web and Windows deployments are independent; never infer the server release
// from the menu label or keep a previously connected server's version on error.
function showServerVersion(value, connected = false) {
  const valid = typeof value === 'string' && /^\d{1,4}\.\d{1,4}\.\d{1,4}$/.test(value);
  $('serverVersion').textContent = valid ? 'Vortex server: v' + value : connected ? 'Vortex server version not reported.' : 'Vortex server version unavailable.';
}
function rememberInspection(id, input = '') { state.inspectId = id; state.inspectInput = id ? input : ''; try { if (user()) sessionStorage.setItem('vortex-inspection:' + user().uid, id); } catch {} }
function upsert(job) { if (!job?.id) throw new Error('FUPCJ Server did not confirm this media job.'); const i = state.jobs.findIndex(item => item.id === job.id); if (i < 0) state.jobs.unshift(job); else state.jobs[i] = job; }
function imageSource(image, value) { const url = safeURL(value); image.hidden = !url; if (url && image.getAttribute('src') !== url) { image.src = url; image.referrerPolicy = 'no-referrer'; } if (!url) image.removeAttribute('src'); image.onerror = () => { image.hidden = true; }; }

// The shell is safe to paint immediately, but remains inert until Firebase
// finishes restoring the shared Vision session. Never show sign-in while pending.
function settleAuth(identity) {
  $('authRestoring').hidden = true;
  $('authGate').hidden = !!identity;
  $('application').hidden = !identity;
  $('application').inert = !identity;
  $('application').removeAttribute('aria-busy');
}
async function accountChanged(identity) {
  resetBrowserDialog();
  state.browserProfiles = [];
  clearPostHelp();
  state.memberUID='';$('application').inert=true;$('application').hidden=true;$('authRestoring').hidden=false;
  resetMoisesHandoff();
  state.lookupGeneration++; resetSearch(); state.downloadMode = 'video'; state.videoFormat = 'mp4'; state.audioFormat = 'm4a';
  clearTimeout(state.timer); clearTimeout(state.terminalTimer); state.pollEpoch++; state.polling = false;
  state.jobs = []; state.selected = null; state.inspectId = ''; state.inspectInput = ''; state.appliedInspect = ''; state.actionId = ''; state.actionEpoch++; state.share = null; state.ticket = null; state.terminal = ''; state.pending = false; state.failures = 0; state.requestIds.clear();
  // A click-to-save intent belongs only to the account and tab that created it.
  state.queuedDownload = null; state.submittingDownload = null; state.autoSaveJobs.clear(); state.readyDownload = null; state.downloadError = '';
  state.nativeTransfers.clear(); state.nativeStatuses.clear(); state.nativePoll++;
  state.olderJobs.clear(); state.cursor = null; state.olderLoaded = false; state.sessionJobs.clear(); state.deletedIds.clear(); state.historyLoaded = false; state.visitEpoch++; $('loadOlder').hidden = true; $('loadOlder').disabled = false;
  clearTimeout(state.qualityTimer); state.quietInspection = false; state.qualityRefreshing = false; $('selection').removeAttribute('aria-busy');
  if (state.avatarURL) URL.revokeObjectURL(state.avatarURL);
  state.avatarURL = ''; state.profile = null; state.profileLoading = false;
  closeMenu(false);
  for (const dialog of document.querySelectorAll('dialog[open]')) dialog.close();
  $('sourceInput').value = ''; $('activityList').replaceChildren(); $('historyList').replaceChildren(); $('resultList').replaceChildren(); $('historyCount').textContent = ''; $('historyEmpty').hidden = false; $('historyEmpty').textContent = 'Loading history…'; $('historyStatus').textContent = '';
  $('accountName').textContent = ''; $('accountEmail').textContent = ''; $('profileImage').removeAttribute('src'); $('profileImage').hidden = true;
  $('selection').hidden = true; $('searchResults').hidden = true; $('processing').hidden = true; $('emptyActivity').hidden = false; $('connectionStatus').textContent = ''; $('downloadButton').disabled = false; $('sourceSubmit').disabled = false;
  renderDownloadStatus();
  showServerVersion();
  notice();
  if(identity){
    const generation=accountEpoch(),controller=new AbortController(),deadline=setTimeout(()=>controller.abort(),12000);
    try {
      const token=await identity.getIdToken();
      const response=await fetch(BACKEND+'/api/account/membership',{headers:{Authorization:'Bearer '+token},credentials:'omit',cache:'no-store',signal:controller.signal});
      const membership=await response.json();
      if(generation!==accountEpoch())return;
      if(!response.ok||membership.approved!==true){location.replace($('visionSignIn').href);return;}
    } catch {if(generation===accountEpoch())location.replace($('visionSignIn').href);return;}
    finally{clearTimeout(deadline);}
  }
  state.memberUID=identity?.uid||'';
  settleAuth(identity);
  if (!identity) {
    $('authGate').hidden = true;
    $('authRestoring').hidden = false;
    $('authRestoring').textContent = 'Opening Vision sign-in…';
    location.replace($('visionSignIn').href);
    return;
  }
  $('profileInitial').textContent = (identity.displayName || identity.email || 'V').slice(0, 1).toUpperCase();
  $('accountName').textContent = identity.displayName || 'Your Vision account'; $('accountEmail').textContent = identity.email || '';
  try { state.inspectId = sessionStorage.getItem('vortex-inspection:' + identity.uid) || ''; } catch {}
  void refresh(); void loadProfile();
}
async function loadProfile() {
  if (!user() || state.memberUID!==user().uid || state.profileLoading) return;
  const epoch = accountEpoch(); state.profileLoading = true;
  try {
    const profile = await request('/venture/profile');
    if (epoch !== accountEpoch()) return;
    if (profile.hasAvatar && (profile.avatarVersion !== state.profile?.avatarVersion || !state.avatarURL)) {
      const blob = await request('/venture/profile/avatar', {binary:true});
      if (epoch !== accountEpoch()) return;
      if (state.avatarURL) URL.revokeObjectURL(state.avatarURL);
      state.avatarURL = URL.createObjectURL(blob);
    } else if (!profile.hasAvatar && state.avatarURL) {
      URL.revokeObjectURL(state.avatarURL); state.avatarURL = '';
    }
    state.profile = profile;
    if (state.avatarURL) { $('profileImage').src = state.avatarURL; $('profileImage').hidden = false; }
    else imageSource($('profileImage'), user()?.photoURL);
  } catch { /* Keep this account's initials or saved photo when the PC is offline. */ }
  finally { if (epoch === accountEpoch()) state.profileLoading = false; }
}
async function loadMenuAnimation() {
  try {
    const response = await fetch('../web/animations/menu-in-out.json');
    if (!response.ok || !window.lottie) return;
    const data = await response.json(), host = $('menuGlyph');
    // Preserve the supplied movement and paths, changing only its Vortex accent.
    const tint = value => { if (!value || typeof value !== 'object') return; if (['st', 'fl'].includes(value.ty) && value.c?.a === 0) value.c.k = [209 / 255, 186 / 255, 162 / 255, 1]; for (const child of Object.values(value)) tint(child); };
    tint(data);
    host.replaceChildren(); host.dataset.animated = 'true';
    const animation = window.lottie.loadAnimation({container:host, renderer:'svg', loop:false, autoplay:false, animationData:data, rendererSettings:{preserveAspectRatio:'xMidYMid meet', hideOnTransparent:false}});
    animation.setSpeed(1.6);
    const settle = () => { animation.playSegments([0, 120], true); animation.goToAndStop(state.menu ? 119 : 60, true); host.style.opacity = state.menu ? '0' : '1'; };
    animation.addEventListener('DOMLoaded', settle); animation.addEventListener('complete', settle);
    state.animation = {setOpen(open) { if (reducedMotion.matches) { settle(); return; } host.style.opacity = '1'; animation.playSegments(open ? [80, 120] : [0, 51], true); }};
    reducedMotion.addEventListener('change', settle);
  } catch { /* The line-only hamburger remains usable without animation. */ }
}
function setMenu(open, focus = true) {
  state.menu = !!open && !!user(); $('navigation').hidden = !state.menu; $('navigation').inert = !state.menu; $('menuScrim').hidden = !state.menu;
  $('mainContent').inert = state.menu; document.querySelector('.topbar').inert = state.menu;
  $('menuButton').setAttribute('aria-expanded', String(state.menu)); document.body.classList.toggle('menu-open', state.menu); state.animation?.setOpen(state.menu);
  if (focus) (state.menu ? $('closeMenu') : $('menuButton')).focus({preventScroll:true});
}
function closeMenu(focus = true) { setMenu(false, focus); }
// A pairing code authorizes one provider on this account. It never carries a login.
let browserRequest = 0, codeExpiry;
function clearBrowserCode() {
  clearTimeout(codeExpiry);
  $('browserCode').value = '';
  $('browserPairing').hidden = true;
}
function resetBrowserDialog() {
  browserRequest++;
  clearBrowserCode();
  $('browserStatus').textContent = '';
  $('browserDisconnect').hidden = true;
}
async function browserSettings(method = 'GET') {
  const dialog = $('browserDialog'), provider = $('browserProvider').value;
  const epoch = accountEpoch(), revision = ++browserRequest;
  const current = () => dialog.open && epoch === accountEpoch() && revision === browserRequest;
  const name = provider === 'facebook' ? 'Facebook' : 'Instagram';
  clearBrowserCode();
  $('browserPair').disabled = true;
  $('browserDisconnect').hidden = true;
  $('browserStatus').textContent = 'Checking the server…';
  try {
    const result = await request('/vortex/profiles', {method, body:method === 'GET' ? undefined : {provider}});
    if (!current()) return;
    if (method === 'POST') {
      if (!/^[A-Za-z0-9_-]{24}$/.test(result.code || '')) throw new Error('Update Vision PC before pairing.');
      $('browserCode').value = result.code;
      $('browserPairing').hidden = false;
      $('browserStatus').textContent = 'Enter this one-time code on your own server PC within 10 minutes. Do not share it.';
      codeExpiry = setTimeout(() => { if (current()) void browserSettings(); }, 600000);
      return;
    }
    if (method === 'GET') state.browserProfiles = Array.isArray(result.linked) ? result.linked : [];
    else state.browserProfiles = (state.browserProfiles || []).filter(p => p !== provider);
    const paired = state.browserProfiles.includes(provider);
    $('browserPair').textContent = paired ? 'Reconnect ' + name : 'Get pairing code';
    $('browserDisconnect').hidden = !paired;
    $('browserStatus').textContent = paired
      ? name + ' is paired. Paste a post in Vortex and use the arrow to look it up.'
      : name + ' is disconnected. The server can only check public posts.';
    $('browserPair').disabled = false;
  } catch (error) {
    if (current()) $('browserStatus').textContent = error.status === 404
      ? 'Update Vision PC to Vortex 1.0.5 or later before pairing.' : error.message;
  }
}
function openBrowserSettings(provider = 'facebook') {
  $('browserProvider').value = provider;
  $('browserDialog').showModal();
  void browserSettings();
}
$('browserDialog').addEventListener('close', resetBrowserDialog);
$('browserProvider').onchange = () => void browserSettings();
$('browserPair').onclick = () => void browserSettings('POST');
$('browserCopy').onclick = async () => {
  const code = $('browserCode').value;
  if (!code) return;
  try {
    await navigator.clipboard.writeText(code);
    if ($('browserCode').value === code) $('browserStatus').textContent = 'Copied. Only enter this code on your server PC.';
  } catch { $('browserCode').select(); }
};
$('browserCheck').onclick = () => void browserSettings();
$('browserDisconnect').onclick = async () => {
  const revision = browserRequest;
  if (await confirmAction('Stop using this browser for new lookups? To erase the saved login too, run Remove on the server PC.', 'Disconnect browser?') &&
      revision === browserRequest && $('browserDialog').open) void browserSettings('DELETE');
};
$('accountBrowsers').onclick = () => openBrowserSettings();

function openAccount() { closeMenu(false); $('accountDialog').showModal(); void loadProfile(); }
function confirmAction(description, title = 'Are you sure?') {
  const dialog = $('confirmDialog'); $('confirmTitle').textContent = title; $('confirmDescription').textContent = description;
  return new Promise(resolve => {
    let accepted = false;
    const cleanup = () => { $('confirmYes').onclick = null; $('confirmNo').onclick = null; resolve(accepted); };
    dialog.addEventListener('close', cleanup, {once:true});
    $('confirmYes').onclick = () => { accepted = true; dialog.close(); }; $('confirmNo').onclick = () => dialog.close(); dialog.showModal(); $('confirmNo').focus();
  });
}
async function signOutAction() { closeMenu(false); if (!await confirmAction('Sign out of your Vision account?')) return; try { await signOut(); } catch (error) { notice(authError(error), true); } }

function scheduleRefresh(delay) { clearTimeout(state.timer); if (user() && !document.hidden) state.timer = setTimeout(() => void refresh(), delay); }
async function refresh() {
  if (!user() || state.memberUID!==user().uid || state.polling) return;
  state.polling = true; const epoch = accountEpoch(), generation = state.pollEpoch, revision = state.revision;
  $('refreshButton').disabled = true;
  try {
    const inspectId = state.inspectId;
    const [history, inspection] = await Promise.allSettled([
      request('/vortex/jobs?kind=download'),
      inspectId ? request(jobPath(inspectId)) : Promise.resolve(null)
    ]);
    if (epoch !== accountEpoch() || generation !== state.pollEpoch) return;
    if (history.status === 'rejected') throw history.reason;
    const data = history.value;
    if (!Array.isArray(data.jobs)) throw new Error('FUPCJ Server returned an incomplete media history.');
    const merged = new Map([...state.olderJobs].filter(([id]) => !state.deletedIds.has(id)));
    for (const job of data.jobs) if (!state.deletedIds.has(job.id)) merged.set(job.id, job);
    // A job accepted while this GET was in flight must not disappear until the
    // next poll merely because the earlier snapshot did not contain it yet.
    if (revision !== state.revision) for (const job of state.jobs) if (!state.deletedIds.has(job.id) && !merged.has(job.id)) merged.set(job.id, job);
    if (state.inspectId !== inspectId) { const selectedInspection = getJob(state.inspectId); if (selectedInspection) merged.set(selectedInspection.id, selectedInspection); }
    state.jobs = [...merged.values()]; state.failures = 0; state.historyLoaded = true; $('historyStatus').textContent = '';
    if (inspection.status === 'fulfilled' && inspection.value && state.inspectId === inspectId) upsert(inspection.value);
    else if (inspection.status === 'rejected' && state.inspectId === inspectId) {
      if (inspection.reason?.status === 404) {
        rememberInspection(''); finishQualityRefresh(false);
        if (state.appendSearch) searchFailure('This search page is unavailable. Try loading it again.');
        else notice('This media lookup is no longer available. Find the media again.', true);
      } else if (!state.appliedInspect) notice(inspection.reason.message, true);
    }
    if (!state.olderLoaded) state.cursor = data.nextCursor || null;
    $('loadOlder').hidden = !state.cursor;
    $('connectionStatus').textContent = 'Connected to FUPCJ Server'; $('connectionStatus').classList.remove('offline');
    state.browserProfiles = Array.isArray(data.browserProfiles) ? data.browserProfiles : [];
    showServerVersion(data.vortexVersion, true);
    applyInspection(); renderJobs(); renderProcessing(); checkAutoSaves(); renderDownloadStatus();
  } catch (error) {
    if (epoch !== accountEpoch() || generation !== state.pollEpoch) return;
    showServerVersion();
    if (!document.hidden) void checkNativeTransfers();
    state.failures++; $('connectionStatus').textContent = error.message; $('connectionStatus').classList.add('offline'); $('historyStatus').textContent = 'Could not refresh history: ' + error.message; renderHistory();
  } finally {
    if (epoch === accountEpoch() && generation === state.pollEpoch) { state.polling = false; $('refreshButton').disabled = false; scheduleRefresh(state.failures ? Math.min(30000, 5000 * state.failures) : state.nativeTransfers.size || state.jobs.some(job => ACTIVE.has(job.status)) ? 2000 : 15000); }
  }
}
async function loadOlder() {
  if (!state.cursor || !user()) return;
  const epoch = accountEpoch(), cursor = state.cursor; $('loadOlder').disabled = true;
  try {
    const data = await request('/vortex/jobs?kind=download&cursor=' + encodeURIComponent(cursor));
    if (epoch !== accountEpoch()) return;
    if (!Array.isArray(data.jobs)) throw new Error('FUPCJ Server returned an incomplete media history.');
    for (const job of data.jobs) { if (state.deletedIds.has(job.id)) continue; state.olderJobs.set(job.id, job); upsert(job); }
    state.olderLoaded = true; state.cursor = data.nextCursor || null; $('loadOlder').hidden = !state.cursor; $('historyStatus').textContent = ''; renderJobs();
  } catch (error) { if (epoch === accountEpoch()) { $('historyStatus').textContent = error.message; notice(error.message, true); } }
  finally { if (epoch === accountEpoch()) $('loadOlder').disabled = false; }
}
async function submitJob(kind, input, quality = state.quality, options = {}) {
  // Also guard retry, search results and background quality refreshes.
  if (vortexIsMediaInput(input)) throw new Error('Paste the video link into Vortex to save it directly in your browser.');
  const key = JSON.stringify([kind, input, quality, options]);
  let requestId = state.requestIds.get(key);
  if (!requestId) { requestId = crypto.randomUUID ? crypto.randomUUID() : 'vx-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2); state.requestIds.set(key, requestId); }
  const visit = state.visitEpoch;
  const job = await request('/vortex/jobs', {method:'POST', body:{kind, input, quality, ...options, requestId}});
  state.requestIds.delete(key); state.revision++; upsert(job); if (kind === 'download' && visit === state.visitEpoch) state.sessionJobs.add(job.id); return job;
}
async function inspect(input = $('sourceInput').value.trim(), {background = false, append = false, searchPage = 0} = {}) {
  if (!input || state.pending || !user()) return;
  const epoch = accountEpoch(), previous = getJob(state.inspectId), quality = state.quality, generation = ++state.lookupGeneration;
  clearPostHelp();
  state.pending = true; state.appliedInspect = ''; state.inspectId = ''; state.inspectInput = ''; state.quietInspection = background;
  if (!append) resetSearch();
  state.appendSearch = append;
  $('sourceSubmit').disabled = true; $('searchResults').hidden = !append;
  if (background) { state.qualityRefreshing = true; $('selection').setAttribute('aria-busy', 'true'); renderDownloadStatus(); }
  else if (!append) { resetMoisesHandoff(); clearTimeout(state.qualityTimer); state.qualityRefreshing = false; state.selected = null; $('selection').removeAttribute('aria-busy'); $('selection').hidden = true; notice('Sending to FUPCJ Server…'); }
  if (append) { state.searchBusy = true; state.searchFailed = false; renderSearchFooter(); }
  try {
    // Replaced lookups no longer need a queue slot. Download jobs are untouched.
    if (previous?.kind === 'inspect' && ACTIVE.has(previous.status)) {
      try { await request(jobPath(previous.id) + '/cancel', {method:'POST'}); } catch { /* The lookup may already have finished. */ }
      if (epoch !== accountEpoch() || generation !== state.lookupGeneration) return;
    }
    const job = await submitJob('inspect', input, quality, {searchPage});
    if (epoch !== accountEpoch() || generation !== state.lookupGeneration) return;
    rememberInspection(job.id, input); notice(); applyInspection(); renderJobs(); renderProcessing(); scheduleRefresh(500);
  } catch (error) {
    if (epoch === accountEpoch() && generation === state.lookupGeneration) {
      finishQualityRefresh(false);
      if (append) searchFailure(error.message);
      else {
        notice(error.message, true);
        if (!background && input === $('sourceInput').value.trim() && vortexPost(input)?.provider === 'Instagram')
          void offerPostHelp(input, error.message, true, true);
      }
      scheduleRefresh(1000);
    }
  }
  finally { if (epoch === accountEpoch() && generation === state.lookupGeneration) { state.pending = false; $('sourceSubmit').disabled = false; void flushDownloadQueue(); } }
}
function finishQualityRefresh(success = true) {
  if (!state.qualityRefreshing) return;
  state.qualityRefreshing = false; $('selection').removeAttribute('aria-busy');
  if (!success && state.selected) {
    // Never silently submit Balanced after the user explicitly queued Max.
    if (state.queuedDownload && !state.queuedDownload.fromRetry && state.queuedDownload.input === state.selected.url) {
      state.queuedDownload = null;
      state.downloadError = 'Quality lookup failed. Your queued download was not started. Please choose the quality and try again.';
    }
    state.quality = state.selectedQuality;
    for (const radio of document.querySelectorAll('input[name=quality]')) radio.checked = radio.value === state.quality;
  }
  renderDownloadStatus();
}
function queueQualityRefresh() {
  clearTimeout(state.qualityTimer);
  state.downloadError = '';
  state.qualityRefreshing = true; $('selection').setAttribute('aria-busy', 'true');
  renderDownloadStatus();
  state.qualityTimer = setTimeout(() => {
    if (!state.selected?.url || !user()) return;
    if (state.pending) { queueQualityRefresh(); return; }
    $('sourceInput').value = state.selected.url;
    void inspect(state.selected.url, {background:true});
  }, 150);
}
function applyInspection() {
  if (!state.inspectId) return;
  const job = getJob(state.inspectId); if (!job) return;
  const receipt = job.id + ':' + job.status;
  if (receipt === state.appliedInspect) return;
  if (state.quietInspection && job.quality !== state.quality) return;
  if (job.status === 'complete') {
    // The server canonicalizes shared/short URLs before storing job.input.
    // Match this accepted job to its submitted text as well as its canonical
    // input, while keeping late results from replacing a genuinely edited link.
    const input = $('sourceInput').value.trim();
    if (input && input !== state.inspectInput && input !== job.input) return;
    if (!$('sourceInput').value.trim()) $('sourceInput').value = job.input || '';
    if (['small', 'balanced', 'max'].includes(job.quality)) { state.quality = job.quality; for (const radio of document.querySelectorAll('input[name=quality]')) radio.checked = radio.value === job.quality; }
    state.appliedInspect = receipt;
    // A direct lookup also includes results:[media]. Prefer its full metadata;
    // search-only results have no selected media and require another lookup.
    if (job.media && safeURL(job.media.url)) selectMedia(job.media);
    else if (Array.isArray(job.results) && (job.results.length || state.appendSearch)) renderResults(job.results, job);
    else {
      finishQualityRefresh(false);
      const message = 'No downloadable media was found for that input. Try another link.';
      notice(message, true);
      if (state.inspectInput && !state.quietInspection && !state.appendSearch && input && vortexPost(input)?.provider === 'Instagram')
        void offerPostHelp(input, message, true, true);
    }
  } else if (job.status === 'error' || job.status === 'cancelled' || job.status === 'expired') {
    finishQualityRefresh(false);
    state.appliedInspect = receipt;
    const message = job.error || (job.status === 'cancelled' ? 'Media lookup cancelled.' : 'This lookup is no longer available. Search again.');
    if (state.appendSearch) searchFailure(message); else notice(message, job.status === 'error');
    const input = $('sourceInput').value.trim();
    if (job.status === 'error' && (input === state.inspectInput || input === job.input || (!input && !state.inspectInput))) {
      void offerPostHelp(state.inspectInput || job.input, message, !!state.inspectInput && !state.quietInspection, true);
    }
  }
}
function resetSearch() {
  searchObserver?.disconnect(); state.searchQuery = ''; state.searchNextPage = null; state.searchSeen.clear(); state.searchBusy = false; state.appendSearch = false; state.searchFailed = false;
  $('loadMoreResults').hidden = true; $('searchStatus').textContent = '';
}
function renderSearchFooter() {
  searchObserver?.disconnect();
  $('searchStatus').textContent = state.searchBusy ? 'Loading more results…' : state.searchFailed ? $('searchStatus').textContent : state.searchNextPage === null ? 'No more results for this search.' : '';
  $('loadMoreResults').hidden = state.searchNextPage === null;
  $('loadMoreResults').disabled = state.searchBusy;
  $('loadMoreResults').textContent = state.searchFailed ? 'Try loading more again' : 'Load more results';
  if (!state.searchBusy && !state.searchFailed && state.searchNextPage !== null) searchObserver?.observe($('loadMoreResults'));
}
function searchFailure(message) {
  state.searchBusy = false; state.searchFailed = true; $('searchStatus').textContent = message; renderSearchFooter();
}
async function loadMoreResults() {
  if (!user() || state.pending || state.searchBusy || state.searchNextPage === null || $('searchResults').hidden || !state.searchQuery) return;
  await inspect(state.searchQuery, {append:true, searchPage:state.searchNextPage});
}
function renderResults(results, job) {
  const list = $('resultList');
  if (!state.appendSearch) { list.replaceChildren(); state.searchSeen.clear(); }
  state.searchQuery = job.input; state.searchNextPage = Number.isInteger(job.searchNextPage) && job.searchNextPage > (job.searchPage || 0) ? job.searchNextPage : null;
  state.searchBusy = false; state.searchFailed = false; $('searchResults').hidden = false;
  for (const result of results) {
    const url = safeURL(result.url || result.webpage_url); if (!url || state.searchSeen.has(url)) continue;
    state.searchSeen.add(url);
    const row = document.createElement('button'); row.type = 'button'; row.className = 'search-result';
    row.append(thumbnail(result.thumbnail));
    const detail = document.createElement('span'); detail.className = 'item-detail';
    const title = document.createElement('span'); title.className = 'item-title'; title.textContent = result.title || url;
    const meta = document.createElement('span'); meta.className = 'item-meta'; meta.style.display = 'block'; meta.textContent = [sourceLabel(result), result.uploader, durationLabel(result.duration)].filter(Boolean).join(' · ');
    detail.append(title, meta); row.append(detail); row.onclick = () => { $('sourceInput').value = url; void inspect(url); }; list.append(row);
  }
  renderSearchFooter();
  if (!list.children.length) { $('searchResults').hidden = true; notice('No matching media was found. Try another search.', true); }
}
function gcd(a, b) { return b ? gcd(b, a % b) : a; }
function codec(value) { if (!value || value === 'none' || value === 'unknown') return ''; const text = String(value); return /^avc[13]/i.test(text) ? 'H.264' : /^(hevc|hev1|hvc1)/i.test(text) ? 'H.265' : /^av01/i.test(text) ? 'AV1' : /^mp4a/i.test(text) ? 'AAC' : /^vp0?9/i.test(text) ? 'VP9' : text; }
function selectMedia(media) {
  finishQualityRefresh(); state.selectedQuality = state.quality;
  const sameMedia = state.selected?.url === media.url;
  if (!sameMedia) { resetMoisesHandoff(); state.downloadMode = media.mediaType === 'audio' ? 'audio' : 'video'; }
  state.selected = media; $('selection').hidden = false; $('searchResults').hidden = true;
  $('selectionTitle').textContent = media.title || 'Selected media'; $('selectionSource').textContent = [sourceLabel(media), durationLabel(media.duration)].filter(Boolean).join(' · '); imageSource($('selectionImage'), media.thumbnail);
  sourceLink($('selectionSourceLink'), media.url, media.title);
  const info = $('mediaInfo'); info.replaceChildren(); const entries = [];
  const audio = media.mediaType === 'audio' || (media.vcodec === 'none' && media.acodec && media.acodec !== 'none');
  if (!audio && Number(media.width) > 0 && Number(media.height) > 0) { const w = Math.round(media.width), h = Math.round(media.height), factor = gcd(w, h); entries.push(['Aspect ratio', w / factor + ':' + h / factor], ['Resolution', w + ' × ' + h]); }
  if (!audio && Number(media.fps) > 0) entries.push(['Frame rate', Number(media.fps).toFixed(2).replace(/\.00$/, '') + ' fps']);
  if (!audio && codec(media.vcodec)) entries.push(['Video codec', codec(media.vcodec)]);
  if (codec(media.acodec)) entries.push(['Audio codec', codec(media.acodec)]);
  if (audio && Number(media.abr) > 0) entries.push(['Bitrate', Math.round(Number(media.abr)) + ' kbps']);
  if (audio && Number(media.asr) > 0) entries.push(['Sample rate', Number(media.asr) / 1000 + ' kHz']);
  if (audio && Number(media.audioChannels) > 0) entries.push(['Channels', Number(media.audioChannels) === 2 ? 'Stereo' : Number(media.audioChannels) === 1 ? 'Mono' : String(media.audioChannels)]);
  if (!entries.length) { const empty = document.createElement('div'); empty.className = 'metadata-empty'; empty.textContent = 'This source did not report technical details.'; info.append(empty); }
  for (const [label, value] of entries) { const cell = document.createElement('div'), dt = document.createElement('dt'), dd = document.createElement('dd'); dt.textContent = label; dd.textContent = value; cell.append(dt, dd); info.append(cell); }
  renderOutputControls();
  $('mediaNote').hidden = !media.note; $('mediaNote').textContent = media.note || ''; notice();
  renderDownloadStatus(); void flushDownloadQueue();
}
function renderOutputControls() {
  const media = state.selected; if (!media) return;
  const original = ['image', 'gallery'].includes(media.mediaType), audio = media.mediaType === 'audio' || state.downloadMode === 'audio';
  if (media.mediaType === 'audio') state.downloadMode = 'audio';
  $('downloadModeControls').hidden = original || media.mediaType === 'audio';
  for (const radio of document.querySelectorAll('input[name=downloadMode]')) radio.checked = radio.value === state.downloadMode;
  $('outputFormatControl').hidden = original;
  const formats = audio ? ['m4a', 'mp3', 'wav'] : ['mp4', 'mov'];
  $('outputFormat').replaceChildren(...formats.map(value => { const option = document.createElement('option'); option.value = value; option.textContent = value.toUpperCase(); return option; }));
  $('outputFormat').value = audio ? state.audioFormat : state.videoFormat;
  $('qualityControls').hidden = audio || original; $('originalAudio').hidden = !audio && !original;
  $('originalAudio').textContent = original ? media.mediaType === 'image' ? 'Original image' : 'Images stay original · videos use MP4' : 'Highest available audio source';
  renderDownloadStatus();
}
// A user's click is a durable, idempotent intent for the chosen format. The
// quality lookup may still be running, but it must never disable this button.
function downloadOptions() {
  return {downloadMode:state.selected?.mediaType === 'audio' ? 'audio' : state.downloadMode,
    videoFormat:state.selected?.mediaType === 'gallery' ? 'mp4' : state.videoFormat,
    audioFormat:state.audioFormat};
}
function downloadKey(input, quality, options) {
  return JSON.stringify([input, options.downloadMode === 'audio' ? 'max' : quality, options]);
}
function currentDownloadKey() {
  return state.selected?.url ? downloadKey(state.selected.url, state.quality, downloadOptions()) : '';
}
function qualityLabel(value) { return {small:'Small', balanced:'Balanced', max:'Max'}[value] || value; }
function discardQueuedDownload() {
  resetMoisesHandoff();
  if (state.nativePostJob) { state.nativePostJob = null; notice(); }
  if (state.queuedDownload && !state.queuedDownload.fromRetry) state.queuedDownload = null;
  state.downloadError = '';
}
// Safari can share a typed video file into Photos on a fresh tap. Keep the
// prepared file in memory only, tied to this account and download.
function photoVideoType(job) {
  if (!isAppleBrowser()) return '';
  const ext = (job.filename || '').split('.').pop().toLowerCase();
  return ['mp4','mov','m4v'].includes(ext) ? (MEDIA_MIME_TYPES[ext] || 'video/mp4') : '';
}
function canPrepareShare(job) {
  return typeof navigator.share === 'function' && typeof navigator.canShare === 'function' &&
    Number(job.size) > 0 && Number(job.size) <= FILE_SHARE_LIMIT;
}
function makeShareFile(job, blob) {
  if (!blob.size || blob.size > FILE_SHARE_LIMIT) throw new Error(photoVideoType(job) ? 'Use Vision to save this video directly to Photos, or download the file.' : 'Use Save file for this larger download.');
  const file = new File([blob], job.filename || 'media', {type:photoVideoType(job) || blob.type || 'application/octet-stream'});
  if (!navigator.canShare({files:[file]})) throw new Error(photoVideoType(job) ? 'This browser cannot share this file. Use Vision or download the file.' : 'This file cannot be shared by your browser. Use Save file instead.');
  return file;
}
async function shareVideo(ready) {
  if (ready.sharing || ready.epoch !== accountEpoch() || !user()) return;
  if (!ready.photoFile) { await openActions(ready.id); return; }
  ready.sharing = true;
  try { await navigator.share({files:[ready.photoFile]}); }
  catch (error) {
    if (error.name !== 'AbortError' && state.readyDownload === ready && ready.epoch === accountEpoch())
      notice('Couldn’t share this video. Retry or open Vision to save to Photos.', true);
  } finally { ready.sharing = false; }
}
function preparingPhotos(intent) {
  return isAppleBrowser() && intent.delivery === 'save' && intent.options.downloadMode === 'video' &&
    !['image', 'gallery'].includes(state.selected?.mediaType);
}
function renderDownloadStatus() {
  const button = $('downloadButton'), status = $('downloadStatus'), fallback = $('downloadFallback');
  const key = currentDownloadKey(), input = state.selected?.url;
  const queued = key && state.queuedDownload?.key === key, submitting = key && state.submittingDownload?.key === key;
  const running = key && [...state.autoSaveJobs.entries()].find(([, intent]) => intent.key === key);
  const ready = key && state.readyDownload?.key === key && seconds(state.readyDownload.expiresAt) > Date.now() + 5000 ? state.readyDownload : null;
  let message = '', working = false;
  if (queued) {
    message = state.qualityRefreshing ? 'Download queued · Checking ' + qualityLabel(state.quality) + ' quality…' : 'Download queued · Preparing your request…';
    working = true;
  } else if (submitting) {
    message = 'Submitting your download to FUPCJ Server…'; working = true;
  } else if (running) {
    const job = getJob(running[0]);
    const progress = Number.isFinite(Number(job?.progress)) && job?.progress != null ? ' · ' + Math.round(job.progress) + '%' : '';
    message = running[1].delivering ? 'File ready · Preparing secure download…' : (job?.phase || (job?.status === 'queued' ? 'Queued on FUPCJ Server' : 'Processing on FUPCJ Server')) + progress + (running[1].delivery === 'moises' ? ' · Preparing for Moises' : preparingPhotos(running[1]) ? ' · Preparing for Photos' : ' · Saving automatically when ready');
    working = true;
  } else if (ready) {
    if (ready.photos) {
      message = ready.photoFile ? 'Tap Save to Photos, then choose Save Video in the share sheet.'
        : 'To save this video to Photos, use Vision. You can also save it to Files below.';
    } else message = ready.delivery === 'moises' ? moisesReadyMessage() : 'File ready. Download started automatically where supported. You can also save it below.';
  } else if (state.downloadError && input) {
    message = state.downloadError;
  } else if (state.qualityRefreshing && input) {
    message = 'Checking ' + qualityLabel(state.quality) + ' quality… You can tap Download now.';
    working = true;
  }
  $('downloadLabel').textContent = ready?.photos ? (ready.photoFile ? 'Save to Photos' : 'Video options') : 'Download';
  fallback.textContent = ready?.photos ? 'Save to Files' : 'Save file manually';
  button.disabled = false;
  button.dataset.working = String(working);
  status.textContent = message; status.hidden = !message;
  if (message) button.setAttribute('aria-describedby', 'downloadStatus');
  else button.removeAttribute('aria-describedby');
  fallback.hidden = !ready;
  if (ready) { fallback.href = ready.url; fallback.download = ready.filename; }
  else { fallback.removeAttribute('href'); fallback.removeAttribute('download'); }
  renderMoisesControl();
}
function triggerBrowserSave(url, filename) {
  // The backend sets Content-Disposition: attachment. Cross-origin download
  // attributes alone are insufficient, especially on mobile Safari.
  const link = document.createElement('a');
  link.href = url; link.download = filename || 'media'; link.rel = 'noreferrer'; link.hidden = true;
  document.body.append(link);
  try { link.click(); } finally { link.remove(); }
}
async function flushDownloadQueue() {
  const intent = state.queuedDownload;
  if (!intent || !user() || state.pending || state.submittingDownload) return;
  if (!intent.fromRetry) {
    if (state.selected?.url !== intent.input || currentDownloadKey() !== intent.key) {
      state.queuedDownload = null; renderDownloadStatus(); return;
    }
    if (state.qualityRefreshing) return;
  }
  state.queuedDownload = null; state.submittingDownload = intent;
  const epoch = accountEpoch(); state.pending = true; renderDownloadStatus();
  try {
    let job = intent.preparedId && getJob(intent.preparedId);
    if (!job) {
      // An older processor may ignore export settings and return MKV or Opus.
      const capability = await request('/vortex/capabilities');
      if (epoch !== accountEpoch()) return;
      if (!capability.videoFormats?.includes(intent.options.videoFormat) || !capability.audioFormats?.includes(intent.options.audioFormat)) {
        throw new Error('Update Vision PC on FUPCJ Server to enable MP4/MOV video and M4A/MP3/WAV audio downloads, then try again.');
      }
      job = await submitJob('download', intent.input, intent.quality, intent.options);
      if (epoch !== accountEpoch()) return;
    }
    if (window.VisionNative?.isNative && intent.delivery === 'save') {
      await window.VisionNative.adoptVortexJob(job.id);
      if (epoch !== accountEpoch()) return;
      const watched = {...intent, id:job.id};
      state.nativeTransfers.set(job.id, watched);
      if (intent.fromRetry || currentDownloadKey() === intent.key) {
        state.nativePostJob = watched;
        reportNativeDownload();
      }
    } else {
      state.autoSaveJobs.set(job.id, {...intent, delivering:false});
      notice(intent.delivery === 'moises' ? 'Preparing your file. Keep Vortex open, then tap Open in Moises when it is ready.' : preparingPhotos(intent)
        ? 'Keep Vortex open while your video is prepared for Photos.'
        : 'Download accepted. Keep Vortex open to save automatically when the file is ready; it will also remain in Download history.');
    }
    renderJobs(); renderProcessing(); checkAutoSaves(); renderDownloadStatus(); scheduleRefresh(500);
  } catch (error) {
    if (epoch === accountEpoch()) { state.downloadError = error.message; notice(error.message, true); if (intent.delivery === 'moises' && currentDownloadKey() === intent.key) moisesNotice(error.message, true); renderDownloadStatus(); scheduleRefresh(1000); }
  } finally {
    if (epoch === accountEpoch()) {
      state.pending = false;
      if (state.submittingDownload === intent) state.submittingDownload = null;
      renderDownloadStatus(); void flushDownloadQueue();
    }
  }
}
function downloadSelected(input = state.selected?.url, quality = state.quality, options = null, delivery = 'save') {
  if (!input || !user()) return;
  const fromRetry = options !== null;
  const chosen = options || downloadOptions(), effectiveQuality = chosen.downloadMode === 'audio' ? 'max' : quality;
  const key = downloadKey(input, effectiveQuality, chosen);
  const prepared = !fromRetry && state.readyDownload?.key === key && seconds(state.readyDownload.expiresAt) > Date.now() + 5000;
  // Download can follow a Moises export. Adopt that same job on iPhone
  // instead of sending its browser ticket to Files.
  const nativeSave = window.VisionNative?.isNative && delivery === 'save';
  if (prepared && !nativeSave) {
    if (delivery === 'save' && state.readyDownload.photos) return shareVideo(state.readyDownload);
    if (delivery === 'save') triggerBrowserSave(state.readyDownload.url, state.readyDownload.filename);
    return;
  }
  // Repeated taps must not create duplicate server jobs or duplicate downloads.
  // Upgrade a still-preparing Moises export to a native transfer. Removing
  // its browser intent also invalidates a ticket response already in flight.
  const preparing = nativeSave && [...state.autoSaveJobs].find(([, intent]) =>
    intent.key === key && intent.delivery === 'moises');
  if (preparing) state.autoSaveJobs.delete(preparing[0]);
  const existing = [state.queuedDownload, state.submittingDownload, ...state.autoSaveJobs.values(), ...state.nativeTransfers.values()].find(intent => intent?.key === key);
  if (existing) { if (delivery === 'save') existing.delivery = 'save'; renderDownloadStatus(); return; }
  state.downloadError = '';
  state.nativePostJob = null;
  state.queuedDownload = {key, input, quality:effectiveQuality, options:chosen, fromRetry, delivery,
    preparedId:preparing ? preparing[0] : prepared && nativeSave ? state.readyDownload.id : undefined};
  renderDownloadStatus(); void flushDownloadQueue();
}
function validateTicketURL(job, ticket) {
  const url = new URL(ticket.url, BACKEND);
  if (url.origin !== new URL(BACKEND).origin || url.pathname !== '/api' + jobPath(job.id) + '/file' || url.username || url.password) {
    throw new Error('FUPCJ Server returned an invalid download address.');
  }
  return url;
}
// A completed local save never makes the failed server job downloadable.
// Keep the server record intact and show the phone outcome separately.
function nativeFileReady(job) {
  return ['photos', 'files', 'ready', 'photosDenied', 'photosRestricted'].includes(state.nativeStatuses.get(job.id));
}
function nativeOutcome(job) {
  const status = state.nativeStatuses.get(job.id);
  switch (status) {
    case 'photos': return 'Saved to Photos on this iPhone.';
    case 'files': return 'Saved to Files on this iPhone.';
    case 'ready': return 'Downloaded to iPhone. Open Vision Downloads for save options.';
    case 'photosDenied': return 'Downloaded to iPhone. Allow Vision to add to Photos in Settings.';
    case 'photosRestricted': return 'Downloaded to iPhone. Photos access is restricted on this device.';
    case 'recovering': return 'Checking Instagram on this iPhone…';
    case 'cancelled': return 'iPhone transfer cancelled.';
    case 'active': return job.status === 'complete' ? 'Transferring to iPhone…' : '';
    case 'failed': return job.status === 'error' ? '' : 'iPhone transfer failed. Open Vision Downloads to retry.';
    default: return '';
  }
}
function reportNativeDownload() {
  const watched = state.nativePostJob, sourceJob = watched && getJob(watched.id);
  if (!sourceJob || (!watched.fromRetry && watched.key !== currentDownloadKey())) return;
  const local = nativeOutcome(sourceJob);
  const failed = local ? state.nativeStatuses.get(watched.id) === 'failed' : sourceJob.status === 'error';
  const text = local || (ACTIVE.has(sourceJob.status) ? 'Download accepted. Vision will transfer it in the background when ready.'
    : sourceJob.status === 'complete' ? 'File ready on FUPCJ Server. Check Vision Downloads for the iPhone transfer.'
    : sourceJob.error || 'Download ' + sourceJob.status + '.');
  if (watched.announced === text) return;
  watched.announced = text;
  notice(text, failed);
  if (!watched.fromRetry && sourceJob.status === 'error' && !local && !watched.offered) {
    watched.offered = true;
    void offerPostHelp(watched.input, sourceJob.error, true);
  } else if (local && !failed) {
    watched.offered = false;
    $('postHelp').hidden = true;
  }
}
async function checkNativeTransfers() {
  if (!window.VisionNative?.isNative && !state.nativePostJob) return;
  reportNativeDownload(); // Older Vision versions only report server state.
  const query = window.VisionNative?.vortexJobStatuses;
  const epoch = accountEpoch(), poll = ++state.nativePoll;
  // Keep checking transfers adopted here even if a lost server connection
  // leaves a stale "queued" or "processing" snapshot. Prefer them to history.
  const ids = state.jobs.filter(job => job.kind === 'download' && (state.nativeTransfers.has(job.id) || !ACTIVE.has(job.status)))
    .sort((a, b) => Number(state.nativeTransfers.has(b.id)) - Number(state.nativeTransfers.has(a.id)) ||
      Number(b.createdAt || 0) - Number(a.createdAt || 0)).slice(0, 50).map(job => job.id);
  if (typeof query === 'function' && ids.length) {
    let statuses;
    // A transient bridge failure says nothing about an in-flight transfer.
    // Keep duplicate protection until the phone can report its status.
    try { statuses = await query(ids); } catch { return; }
    if (epoch !== accountEpoch() || poll !== state.nativePoll || !user()) return;
    if (statuses) {
      let changed = false;
      for (const id of ids) {
        if (!getJob(id) || state.nativeStatuses.get(id) === statuses?.[id]) continue;
        if (statuses?.[id]) state.nativeStatuses.set(id, statuses[id]);
        else state.nativeStatuses.delete(id);
        changed = true;
      }
      if (changed) { reportNativeDownload(); renderJobs(); renderProcessing(); }
    }
  }
  for (const id of state.nativeTransfers.keys()) {
    if (!ACTIVE.has(getJob(id)?.status) && !['active','recovering'].includes(state.nativeStatuses.get(id))) state.nativeTransfers.delete(id);
  }
}
function checkAutoSaves() {
  if (document.hidden) return; // Browser downloads should not fire from hidden tabs.
  void checkNativeTransfers();
  for (const [id, intent] of state.autoSaveJobs) {
    if (intent.delivering) continue;
    const job = getJob(id);
    if (!job) continue;
    if (job.status === 'complete' && job.resultReady) {
      intent.delivering = true; renderDownloadStatus();
      void (async () => {
        const epoch = accountEpoch();
        try {
          const ticket = await request(jobPath(id) + '/ticket', {method:'POST'});
          if (epoch !== accountEpoch() || state.autoSaveJobs.get(id) !== intent) return;
          const url = validateTicketURL(job, ticket);
          const photos = intent.delivery === 'save' && !!photoVideoType(job);
          let photoFile = null;
          if (photos && canPrepareShare(job) && currentDownloadKey() === intent.key) {
            try {
              const blob = await request(jobPath(id) + '/file', {binary:true, timeout:90000});
              if (epoch !== accountEpoch() || state.autoSaveJobs.get(id) !== intent || !user()) return;
              if (currentDownloadKey() === intent.key) photoFile = makeShareFile(job, blob);
            } catch { /* Leave the explicit download and history options available. */ }
          }
          if (epoch !== accountEpoch() || state.autoSaveJobs.get(id) !== intent || !user()) return;
          if (photos && currentDownloadKey() !== intent.key) {
            state.autoSaveJobs.delete(id); renderDownloadStatus();
            notice('Video ready in Download history. Open its options to save it.');
            return;
          }
          state.readyDownload = {id, epoch, photos, photoFile, key:intent.key, input:intent.input, filename:job.filename || 'media', url:url.href, expiresAt:ticket.expiresAt, delivery:intent.delivery || 'save'};
          state.autoSaveJobs.delete(id); renderDownloadStatus();
          if (intent.delivery === 'moises') {
            if (currentDownloadKey() === intent.key) moisesNotice(moisesReadyMessage());
          } else if (photos) {
            notice();
          } else {
            triggerBrowserSave(url.href, job.filename || 'media');
            notice('Your file is ready. The download should start automatically. If your browser blocks it, tap Save file below or use Download history.');
          }
        } catch (error) {
          if (epoch === accountEpoch() && state.autoSaveJobs.get(id) === intent) {
            state.autoSaveJobs.delete(id);
            state.downloadError = 'File is ready, but automatic saving failed. Open Download history to save it.';
            notice('Automatic download could not start: ' + error.message + '. Use Download history to save the file.', true);
            if (intent.delivery === 'moises' && currentDownloadKey() === intent.key) moisesNotice('Could not prepare the file. Use Download history to save it, then import inside Moises.', true);
            renderDownloadStatus();
          }
        }
      })();
    } else if (['complete', 'error', 'cancelled', 'expired'].includes(job.status)) {
      state.autoSaveJobs.delete(id);
      state.downloadError = job.error || (job.status === 'complete' ? 'File was not available to save.' : 'Download ' + job.status + '.');
      notice('Automatic download was not started: ' + state.downloadError, true);
      if (job.status === 'error' && currentDownloadKey() === intent.key) offerPostHelp(intent.input, job.error, true);
      if (intent.delivery === 'moises' && currentDownloadKey() === intent.key) moisesNotice(state.downloadError, true);
      renderDownloadStatus();
    }
  }
}

function moisesNotice(message = '', error = false) {
  const status = $('moisesStatus');
  status.textContent = message; status.hidden = !message; status.classList.toggle('error', error);
}
function moisesEligibleMedia() { return ['audio', 'video'].includes(state.selected?.mediaType); }
function isAppleMobile() {
  return /iPhone|iPad|iPod/.test(navigator.userAgent || '') || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}
function moisesReadyMessage() {
  return isAppleMobile() ? 'File ready. Tap Open in Moises to run your shortcut.' : 'File ready. Tap Open in Moises to prepare it for sharing, or save it below.';
}
function resetMoisesHandoff() {
  state.moisesPreparing?.controller.abort();
  state.moisesShortcutRequest?.controller.abort();
  state.moisesShortcutRequest = null;
  state.moisesContext = null; state.moisesPrepared = null; state.moisesPreparing = null; state.moisesSharing = null;
  $('moisesOpenButton').disabled = false; $('moisesOpenButton').removeAttribute('aria-busy');
  moisesNotice();
}
function moisesContextCurrent(context) {
  if (!context || context.epoch !== accountEpoch() || context.uid !== user()?.uid || context.key !== currentDownloadKey() || !moisesEligibleMedia()) return false;
  if (!context.jobId) return true;
  const job = getJob(context.jobId), ready = state.readyDownload;
  return ready?.key === context.key && ready.url === context.url && job?.kind === 'download' && job.status === 'complete' && job.resultReady &&
    Number(job.size) > 0 && Number(job.size) <= FILE_SHARE_LIMIT && (!job.expiresAt || seconds(job.expiresAt) > Date.now() + 5000);
}
function renderMoisesControl() {
  if (state.moisesContext && !moisesContextCurrent(state.moisesContext)) resetMoisesHandoff();
  if (state.moisesShortcutRequest && !moisesShortcutContextCurrent(state.moisesShortcutRequest)) resetMoisesHandoff();
  const button = $('moisesOpenButton');
  button.hidden = !moisesEligibleMedia();
  button.disabled = !!(state.moisesPreparing || state.moisesSharing || state.moisesShortcutRequest);
  if (button.disabled) button.setAttribute('aria-busy', 'true'); else button.removeAttribute('aria-busy');
  $('moisesSetupButton').hidden = button.hidden || !isAppleMobile();
  $('moisesSetupButton').textContent = state.moisesShortcutConfigured ? 'Shortcut setup / help' : 'Set up iPhone shortcut';
}
async function openInMoises() {
  if (isAppleMobile()) return openMoisesShortcut();
  return shareMoisesFile();
}
function showMoisesSetup() { $('moisesSetupDialog').showModal(); }
function completeMoisesSetup() {
  state.moisesShortcutConfigured = true;
  try { localStorage.setItem(MOISES_SHORTCUT_SETUP_KEY, 'ready'); } catch {}
  $('moisesSetupDialog').close();
  renderMoisesControl();
  moisesNotice('Shortcut setup saved. Tap Open in Moises when your file is ready.');
}
function moisesShortcutJobReady(job) {
  return job?.kind === 'download' && job.status === 'complete' && job.resultReady &&
    Number.isFinite(Number(job.size)) && Number(job.size) > 0 && seconds(job.expiresAt) > Date.now() + 5000;
}
function moisesShortcutContextCurrent(context) {
  return context.epoch === accountEpoch() && context.uid === user()?.uid && context.key === currentDownloadKey() &&
    moisesEligibleMedia() && state.readyDownload === context.ready && moisesShortcutJobReady(getJob(context.jobId));
}
function moisesShortcutFileURL(job, ready) {
  const url = validateTicketURL(job, ready);
  // Only pass the existing scoped file capability to the installed shortcut.
  // Never pass Firebase tokens, arbitrary URLs, extra query parameters or fragments.
  const ticket = url.searchParams.get('ticket');
  if (url.protocol !== 'https:' || url.hash || url.searchParams.size !== 1 || !ticket ||
      ticket.length > 1024 || !/^[A-Za-z0-9_.-]+$/.test(ticket)) throw new Error('Invalid secure media link. Refresh Vortex, then try again.');
  return url;
}
function launchMoisesShortcut(fileURL) {
  const url = 'shortcuts://run-shortcut?name=' + encodeURIComponent(MOISES_SHORTCUT_NAME) + '&input=text&text=' + encodeURIComponent(fileURL.href);
  // This must run synchronously from the user's tap, never after ticket retrieval.
  window.location.assign(url);
}
async function openMoisesShortcut() {
  renderMoisesControl();
  const identity = user(), key = currentDownloadKey();
  if (!identity || !key || !moisesEligibleMedia()) { moisesNotice('Select an audio or video first.', true); return; }
  if (!state.moisesShortcutConfigured) { showMoisesSetup(); return; }
  if (state.moisesShortcutRequest) return;
  const ready = state.readyDownload;
  if (!ready || ready.key !== key) {
    downloadSelected(undefined, undefined, null, 'moises');
    moisesNotice('Preparing your file. Keep Vortex open, then tap Open in Moises when it is ready.');
    return;
  }
  let job, fileURL;
  try {
    const match = new URL(ready.url, BACKEND).pathname.match(/^\/api\/vortex\/jobs\/([\w-]{1,120})\/file$/);
    job = match && getJob(match[1]);
    if (!moisesShortcutJobReady(job)) throw new Error('The media file is no longer available. Tap Download to prepare it again.');
    if (!MEDIA_MIME_TYPES[String(job.filename || ready.filename).split('.').pop().toLowerCase()]) throw new Error('Choose M4A, MP3 or WAV audio, or MP4/MOV video for Moises.');
    fileURL = moisesShortcutFileURL(job, ready);
  } catch (error) { moisesNotice(error.message, true); return; }
  if (seconds(ready.expiresAt) > Date.now() + 60000) {
    moisesNotice('Opening your shortcut. If nothing opens, check Shortcut setup / help.');
    try { launchMoisesShortcut(fileURL); }
    catch { moisesNotice('Could not open Shortcuts. Check Shortcut setup / help, or save the file and import it inside Moises.', true); }
    return;
  }
  const context = {uid:identity.uid, epoch:accountEpoch(), key, jobId:job.id, ready, controller:new AbortController()};
  state.moisesShortcutRequest = context; renderMoisesControl();
  moisesNotice('Refreshing your file link…');
  try {
    const ticket = await request(jobPath(job.id) + '/ticket', {method:'POST', signal:context.controller.signal});
    if (state.moisesShortcutRequest !== context || !moisesShortcutContextCurrent(context)) return;
    const url = moisesShortcutFileURL(job, ticket);
    if (seconds(ticket.expiresAt) <= Date.now() + 60000) throw new Error('This file is about to expire. Tap Download to prepare it again.');
    state.moisesShortcutRequest = null;
    state.readyDownload = {...ready, url:url.href, expiresAt:ticket.expiresAt};
    renderDownloadStatus();
    moisesNotice('Ready. Tap Open in Moises to run your shortcut.');
  } catch (error) {
    if (state.moisesShortcutRequest === context && moisesShortcutContextCurrent(context)) moisesNotice(error.message, true);
  } finally {
    if (state.moisesShortcutRequest === context) state.moisesShortcutRequest = null;
    renderMoisesControl();
  }
}
async function shareMoisesFile() {
  renderMoisesControl();
  const identity = user(), key = currentDownloadKey();
  if (!identity || !key || !moisesEligibleMedia()) { moisesNotice('Select an audio or video first.', true); return; }
  if (typeof navigator.share !== 'function' || typeof navigator.canShare !== 'function') {
    moisesNotice('File sharing is unavailable in this browser. Save to Files, then import the file inside Moises.', true); return;
  }
  if (state.moisesPreparing || state.moisesSharing) return;
  const prepared = state.moisesPrepared;
  if (prepared && moisesContextCurrent(prepared)) {
    state.moisesSharing = prepared; renderMoisesControl();
    moisesNotice('Select Moises in the Share Sheet if available, or save to Files and import inside Moises.');
    try {
      // Call share directly from this fresh tap. A fetch here would lose iOS activation.
      // Web Share cannot select Moises or control its import/upload screens.
      await navigator.share({files:[prepared.file]});
      if (state.moisesSharing === prepared && moisesContextCurrent(prepared)) {
        state.moisesPrepared = null;
        moisesNotice('File handed to the selected app. Finish importing inside Moises.');
      }
    } catch (error) {
      if (state.moisesSharing === prepared && moisesContextCurrent(prepared)) {
        if (error.name === 'AbortError') moisesNotice('Ready. Tap Open in Moises again and select Moises if available.');
        else moisesNotice('Could not open the Share Sheet. Try again, or save to Files and import inside Moises.', true);
      }
    } finally {
      if (state.moisesSharing === prepared) { state.moisesSharing = null; renderMoisesControl(); }
    }
    return;
  }
  const context = {uid:identity.uid, epoch:accountEpoch(), key};
  state.moisesContext = context;
  const ready = state.readyDownload;
  if (!ready || ready.key !== key) {
    // Reuse the idempotent export queue, without starting a separate browser save.
    downloadSelected(undefined, undefined, null, 'moises');
    moisesNotice('Preparing your file. Tap Open in Moises again when it is ready.'); return;
  }
  let job;
  try {
    const url = new URL(ready.url, BACKEND), match = url.pathname.match(/^\/api\/vortex\/jobs\/([\w-]{1,120})\/file$/);
    if (!match) throw new Error('Invalid secure media link.');
    job = getJob(match[1]);
    if (!job) throw new Error('The media file is not ready. Refresh Vortex, then try again.');
    validateTicketURL(job, ready);
  } catch {
    moisesNotice('Invalid or unavailable secure media link. Refresh Vortex, then try again.', true); return;
  }
  if (job.kind !== 'download' || job.status !== 'complete' || !job.resultReady || (job.expiresAt && seconds(job.expiresAt) <= Date.now() + 5000)) {
    moisesNotice('The media file is no longer ready. Tap Download to prepare it again.', true); return;
  }
  const size = Number(job.size);
  if (!(size > 0) || size > FILE_SHARE_LIMIT) {
    moisesNotice('This file exceeds Vortex’s 32 MB sharing limit or has no reported size. Save to Files, then import it inside Moises.', true); return;
  }
  Object.assign(context, {jobId:job.id, url:ready.url, controller:new AbortController()});
  state.moisesPreparing = context; renderMoisesControl(); moisesNotice('Preparing file for Moises…');
  try {
    // An expired delivery ticket is harmless here: this fetch uses the current
    // account’s Authorization header, and no secure URL/token is shared with apps.
    const blob = await request(jobPath(job.id) + '/file', {binary:true, timeout:90000, signal:context.controller.signal});
    if (state.moisesPreparing !== context || !moisesContextCurrent(context)) return;
    if (!blob.size || blob.size > FILE_SHARE_LIMIT) throw new Error('This file cannot be shared within Vortex’s 32 MB limit. Save to Files and import inside Moises.');
    const filename = job.filename || ready.filename || 'media.' + (state.downloadMode === 'audio' ? state.audioFormat : state.videoFormat);
    const mime = MEDIA_MIME_TYPES[String(filename).split('.').pop().toLowerCase()];
    if (!mime) throw new Error('Share MP4/MOV video or M4A/MP3/WAV audio. Save other formats to Files and import inside Moises.');
    const file = new File([blob], filename, {type:mime});
    if (!navigator.canShare({files:[file]})) throw new Error('This browser cannot share this file. Save to Files and import inside Moises.');
    state.moisesPrepared = {...context, file};
    moisesNotice('Ready. Tap Open in Moises again, then select Moises in the Share Sheet if available.');
  } catch (error) {
    if (state.moisesPreparing === context && moisesContextCurrent(context)) moisesNotice(error.message, true);
  } finally {
    if (state.moisesPreparing === context) { state.moisesPreparing = null; renderMoisesControl(); }
  }
}

function thumbnail(value) {
  const wrap = document.createElement('span'); wrap.className = 'thumbnail'; wrap.innerHTML = icons.media;
  const url = safeURL(value);
  if (url) { const img = document.createElement('img'); img.className = 'thumbnail'; img.alt = ''; img.loading = 'lazy'; img.referrerPolicy = 'no-referrer'; img.src = url; img.onerror = () => img.replaceWith(wrap); return img; }
  return wrap;
}
function sourceLink(link, value, title) {
  const url = safeURL(value); link.className = 'source-thumbnail'; link.target = '_blank'; link.rel = 'noopener noreferrer';
  if (url) { link.href = url; link.setAttribute('aria-label', 'Open ' + (title || 'original media') + ' at its source (new tab)'); }
  else { link.removeAttribute('href'); link.removeAttribute('aria-label'); }
}
function renderJobs() {
  const jobs = state.jobs.filter(job => job.kind === 'download' && state.sessionJobs.has(job.id)).sort((a, b) => Number(b.createdAt || 0) - Number(a.createdAt || 0));
  $('emptyActivity').hidden = jobs.length > 0;
  const list = $('activityList'), existing = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const [position, job] of jobs.entries()) {
    let row = existing.get(job.id);
    if (!row) {
      row = document.createElement('article'); row.className = 'activity-item'; row.dataset.id = job.id;
      row.append(document.createElement('a'));
      const detail = document.createElement('div'); detail.className = 'item-detail';
      for (const cls of ['item-title', 'item-meta', 'item-status', 'item-expiry']) { const line = document.createElement('p'); line.className = cls; detail.append(line); }
      const more = document.createElement('button'); more.className = 'icon-button'; more.type = 'button'; more.innerHTML = icons.more; more.setAttribute('aria-haspopup', 'dialog'); more.onclick = () => void openActions(job.id);
      row.append(detail, more);
      let timer = 0, origin = null;
      row.addEventListener('pointerdown', event => { if (event.pointerType === 'mouse' || event.target.closest('button,a')) return; origin = [event.clientX, event.clientY]; timer = setTimeout(() => { timer = 0; void openActions(job.id); }, 600); });
      const stop = () => { clearTimeout(timer); timer = 0; };
      row.addEventListener('pointermove', event => { if (origin && Math.hypot(event.clientX - origin[0], event.clientY - origin[1]) > 8) stop(); });
      row.addEventListener('pointerup', stop); row.addEventListener('pointercancel', stop);
      row.addEventListener('contextmenu', event => { if (event.target.closest('button,a')) return; event.preventDefault(); stop(); void openActions(job.id); });
    }
    existing.delete(job.id);
    const thumbURL = safeURL(job.media?.thumbnail || job.thumbnail);
    sourceLink(row.firstElementChild, job.media?.url || job.input, titleFor(job));
    if (row.dataset.thumbnail !== thumbURL) { row.firstElementChild.replaceChildren(thumbnail(thumbURL)); row.dataset.thumbnail = thumbURL; }
    row.classList.toggle('active', ACTIVE.has(job.status) && !nativeFileReady(job));
    row.querySelector('.item-title').textContent = titleFor(job);
    const audio = job.downloadMode === 'audio' || job.media?.mediaType === 'audio';
    row.querySelector('.item-meta').textContent = [sourceLabel(job.media) || job.source || job.engine, (job.format || job.filename?.split('.').pop() || (audio ? job.audioFormat : job.videoFormat) || '').toUpperCase(), audio ? 'Audio' : job.quality ? {small:'Small', balanced:'Balanced', max:'Max'}[job.quality] || job.quality : '', sizeLabel(job.size)].filter(Boolean).join(' · ');
    const local = nativeOutcome(job);
    const status = row.querySelector('.item-status'); status.classList.toggle('error', local ? state.nativeStatuses.get(job.id) === 'failed' : job.status === 'error');
    const progress = typeof job.progress === 'number' && Number.isFinite(job.progress) ? ' · ' + Math.round(job.progress) + '%' : '';
    status.textContent = local || (job.status === 'error' ? job.error || 'Download failed' : job.status === 'complete' ? 'Ready to save' : job.status === 'expired' ? 'File deleted after five days' : job.status === 'cancelled' ? 'Cancelled' : (job.phase || (job.status === 'queued' ? 'Queued on FUPCJ Server' : 'Processing on FUPCJ Server')) + progress);
    const expiry = row.querySelector('.item-expiry');
    expiry.textContent = job.status === 'complete' && job.expiresAt
      ? (nativeFileReady(job) ? 'Server copy · ' : '') + expiryLabel(job.expiresAt) : '';
    row.querySelector('button').setAttribute('aria-label', 'Actions for ' + titleFor(job));
    // Keep existing nodes in place so polling never steals keyboard focus.
    if (list.children[position] !== row) list.insertBefore(row, list.children[position] || null);
  }
  for (const row of existing.values()) row.remove();
  renderHistory();
  if (state.actionId && $('actionDialog').open) {
    const job = getJob(state.actionId);
    if (!job) $('actionDialog').close();
    else if (nativeFileReady(job) && $('actionStatus').dataset.nativeOutcome !== nativeOutcome(job)) {
      $('actionStatus').dataset.nativeOutcome = $('actionStatus').textContent = nativeOutcome(job);
      $('cancelJob').hidden = $('postAction').hidden = true;
    }
  }
}
function historyStatus(job) {
  const local = nativeOutcome(job);
  if (local) return local;
  if (job.status === 'complete') return job.resultReady ? 'Ready' : 'Finished';
  if (job.status === 'expired') return 'Expired';
  if (job.status === 'error') return 'Failed';
  if (job.status === 'cancelled') return 'Cancelled';
  if (job.status === 'queued') return 'Queued';
  const progress = job.progress == null ? NaN : Number(job.progress);
  return job.status === 'processing' ? (Number.isFinite(progress) && progress >= 0 ? Math.round(progress) + '%' : 'Processing') : 'Pending';
}
function historyDate(job) {
  const value = Number(job.completedAt || job.createdAt);
  return Number.isFinite(value) && value > 0 ? new Date(value * 1000).toLocaleDateString(undefined, {month:'short', day:'numeric'}) : '';
}
function renderHistory() {
  const jobs = state.jobs.filter(job => job.kind === 'download')
    .sort((a, b) => Number(b.createdAt || 0) - Number(a.createdAt || 0) || String(b.id).localeCompare(String(a.id)));
  $('historyEmpty').hidden = jobs.length > 0;
  $('historyEmpty').textContent = state.historyLoaded ? 'No downloads yet.' : 'Loading history…';
  $('historyCount').textContent = state.historyLoaded ? jobs.length + (state.cursor ? '+' : '') : '';
  const list = $('historyList'), existing = new Map([...list.children].map(row => [row.dataset.id, row]));
  for (const [position, job] of jobs.entries()) {
    let row = existing.get(job.id);
    if (!row) {
      row = document.createElement('div'); row.className = 'history-item'; row.dataset.id = job.id;
      row.setAttribute('role', 'listitem');
      const source = document.createElement('a'); source.className = 'history-source';
      const info = document.createElement('button'); info.className = 'history-info'; info.type = 'button';
      const title = document.createElement('span'); title.className = 'history-item-title';
      const meta = document.createElement('span'); meta.className = 'history-item-meta';
      info.append(title, meta); info.onclick = () => void openActions(job.id);
      const more = document.createElement('button'); more.className = 'icon-button history-actions'; more.type = 'button';
      more.innerHTML = icons.more; more.setAttribute('aria-haspopup', 'dialog'); more.onclick = () => void openActions(job.id);
      row.append(source, info, more);
    }
    existing.delete(job.id);
    const source = row.firstElementChild;
    sourceLink(source, job.media?.url || job.input, titleFor(job)); source.classList.add('history-source');
    const thumbURL = safeURL(job.media?.thumbnail || job.thumbnail);
    if (row.dataset.thumbnail !== thumbURL) { source.replaceChildren(thumbnail(thumbURL)); row.dataset.thumbnail = thumbURL; }
    row.querySelector('.history-item-title').textContent = titleFor(job);
    const format = (job.format || job.filename?.split('.').pop() || (job.downloadMode === 'audio' ? job.audioFormat : job.videoFormat) || '').toUpperCase();
    row.querySelector('.history-item-meta').textContent = [historyStatus(job), format, historyDate(job)].filter(Boolean).join(' · ');
    row.classList.toggle('active', ACTIVE.has(job.status) && !nativeFileReady(job));
    row.querySelector('.history-info').setAttribute('aria-label', 'Open actions for ' + titleFor(job));
    row.querySelector('.history-actions').setAttribute('aria-label', 'More actions for ' + titleFor(job));
    if (list.children[position] !== row) list.insertBefore(row, list.children[position] || null);
  }
  for (const row of existing.values()) row.remove();
}
function terminalText(text) {
  if (state.terminal === text) return;
  state.terminal = text; clearTimeout(state.terminalTimer); const line = $('terminalLine');
  if (reducedMotion.matches || !line.textContent) { line.textContent = text; line.className = ''; return; }
  line.className = 'depart';
  state.terminalTimer = setTimeout(() => { line.textContent = state.terminal; line.className = 'arrive'; }, 180);
}
function renderProcessing() {
  const inspectJob = getJob(state.inspectId), job = (!state.quietInspection && !state.appendSearch && inspectJob && ACTIVE.has(inspectJob.status) ? inspectJob : null) || state.jobs.find(item => item.kind === 'download' && state.sessionJobs.has(item.id) && ACTIVE.has(item.status) && !nativeFileReady(item));
  $('processing').hidden = !job;
  if (!job) return;
  terminalText(job.phase || (job.status === 'queued' ? 'Queued on FUPCJ Server' : 'Processing media on FUPCJ Server'));
  const progress = typeof job.progress === 'number' && Number.isFinite(job.progress) ? Math.max(0, Math.min(100, job.progress)) : null;
  $('progressPercent').textContent = progress === null ? '' : Math.round(progress) + '%';
  $('progressTrack').classList.toggle('indeterminate', progress === null);
  if (progress === null) { $('progressTrack').removeAttribute('aria-valuenow'); $('progressTrack').setAttribute('aria-valuetext', job.phase || 'Working; percentage not available'); $('progressFill').style.width = ''; }
  else { $('progressTrack').setAttribute('aria-valuenow', String(progress)); $('progressTrack').removeAttribute('aria-valuetext'); $('progressFill').style.width = progress + '%'; }
}

function updateReexportOptions(job) {
  const original = ['image', 'gallery'].includes(job.media?.mediaType);
  const sourceAudio = job.media?.mediaType === 'audio';
  if (sourceAudio) $('reexportMode').value = 'audio';
  $('reexportMode').disabled = sourceAudio;
  const audio = $('reexportMode').value === 'audio';
  $('reexportModeRow').hidden = original || sourceAudio;
  $('reexportFormatRow').hidden = original;
  $('reexportQualityRow').hidden = original || audio;
  $('reexportSubmit').textContent = original ? 'Download again' : 'Queue re-export';
  const formats = audio ? ['m4a', 'mp3', 'wav'] : ['mp4', 'mov'];
  const previouslyChosen = $('reexportFormat').value;
  const preferred = audio ? job.audioFormat || 'm4a' : job.videoFormat || 'mp4';
  $('reexportFormat').replaceChildren(...formats.map(value => {
    const option = document.createElement('option'); option.value = value; option.textContent = value.toUpperCase(); return option;
  }));
  $('reexportFormat').value = formats.includes(previouslyChosen) ? previouslyChosen : formats.includes(preferred) ? preferred : formats[0];
}
function toggleReexport() {
  const job = getJob(state.actionId);
  if (!job) return;
  if (!safeURL(job.media?.url || job.input)) { $('actionStatus').textContent = 'The original source is unavailable for re-export.'; return; }
  const open = $('reexportPanel').hidden;
  $('reexportPanel').hidden = !open;
  $('retryJob').setAttribute('aria-expanded', String(open));
  if (open) {
    updateReexportOptions(job);
    ($('reexportModeRow').hidden ? $('reexportFormatRow').hidden ? $('reexportSubmit') : $('reexportFormat') : $('reexportMode')).focus();
  }
}
function submitReexport() {
  const id = state.actionId, job = getJob(id), epoch = state.actionEpoch;
  if (!job || !user()) return;
  const input = safeURL(job.media?.url || job.input);
  if (!input) { $('actionStatus').textContent = 'The original source is unavailable for re-export.'; return; }
  const original = ['image', 'gallery'].includes(job.media?.mediaType);
  const mode = original ? (job.downloadMode || 'video') : job.media?.mediaType === 'audio' ? 'audio' : $('reexportMode').value;
  const format = $('reexportFormat').value;
  const options = {downloadMode:mode, videoFormat:mode === 'video' && !original ? format : job.videoFormat || 'mp4',
                   audioFormat:mode === 'audio' && !original ? format : job.audioFormat || 'm4a'};
  const quality = mode === 'audio' ? 'max' : original ? job.quality || 'balanced' : $('reexportQuality').value;
  const key = downloadKey(input, quality, options);
  $('reexportSubmit').disabled = true;
  $('actionStatus').textContent = 'Queuing your new export…';
  // The shared Vortex queue accepts the click now and submits on the processor's
  // schedule. Do not bypass its duplicate protection or auto-save handling.
  downloadSelected(input, quality, options);
  const queued = state.queuedDownload?.key === key || state.submittingDownload?.key === key ||
    [...state.autoSaveJobs.values()].some(intent => intent.key === key);
  if (!actionCurrent(id, epoch)) return;
  if (queued) { $('actionDialog').close(); if (state.menu) closeMenu(false); }
  else { $('actionStatus').textContent = state.downloadError || 'Unable to queue re-export. Please try again.'; $('reexportSubmit').disabled = false; }
}

function actionCurrent(id, epoch) { return !!user() && state.actionId === id && state.actionEpoch === epoch && $('actionDialog').open; }
async function prepareTicket(job, epoch = state.actionEpoch) {
  if (window.VisionNative?.isNative) {
    if (!actionCurrent(job.id, epoch)) return;
    const save = $('saveFile'); save.href = '#'; save.hidden = false;
    save.onclick = async event => {
      event.preventDefault();
      try { await window.VisionNative.adoptVortexJob(job.id); await window.VisionNative.openDownloads(); }
      catch (error) { if (actionCurrent(job.id, epoch)) $('actionStatus').textContent = error.message || 'Open Downloads to retry this file.'; }
    };
    $('actionStatus').textContent = nativeOutcome(job) || 'Save with Vision for Photos or a Files destination.';
    return;
  }
  $('saveFile').onclick = handleSaveFile;
  const ticket = await request(jobPath(job.id) + '/ticket', {method:'POST'});
  if (!actionCurrent(job.id, epoch)) return;
  const url = validateTicketURL(job, ticket);
  state.ticket = {url:url.href, expiresAt:ticket.expiresAt};
  const save = $('saveFile'); save.href = url.href; save.download = job.filename || 'media'; save.rel = 'noreferrer'; save.hidden = false;
  $('actionStatus').textContent = (job.expiresAt ? expiryLabel(job.expiresAt) + '. ' : '') +
    (photoVideoType(job)
      ? (canPrepareShare(job) ? 'Prepare for Photos, then share the video and choose Save Video.' : 'Use Vision to save this video to Photos. Safari can download it to Files.')
      : 'Download opens your file. On iPhone, use the browser’s Share menu to save to Files.');
}
async function openActions(id) {
  const job = getJob(id); if (!job || !user()) return;
  state.actionId = id; const epoch = ++state.actionEpoch; state.share = null; state.ticket = null;
  $('reexportPanel').hidden = true; $('reexportSubmit').disabled = false; $('retryJob').setAttribute('aria-expanded', 'false');
  $('reexportMode').value = job.media?.mediaType === 'audio' || job.downloadMode === 'audio' ? 'audio' : 'video';
  $('reexportQuality').value = ['small', 'balanced', 'max'].includes(job.quality) ? job.quality : 'balanced';
  updateReexportOptions(job);
  const post = !nativeFileReady(job) && job.status === 'error' && vortexRestrictedPost(job.input, job.error);
  $('postAction').hidden = !post;
  $('postAction').textContent = post ? post.provider + ' video options' : '';
  $('postAction').onclick = post ? () => showPostOptions(post) : null;
  $('actionTitle').textContent = titleFor(job);
  $('actionStatus').dataset.nativeOutcome = nativeOutcome(job);
  $('actionStatus').textContent = nativeOutcome(job) || job.error || job.phase || '';
  $('saveFile').hidden = true; $('saveFile').removeAttribute('href'); $('shareFile').hidden = true; $('shareFile').disabled = false; $('shareFile').textContent = 'Prepare to share';
  $('retryJob').hidden = ACTIVE.has(job.status) || job.kind === 'inspect' || !safeURL(job.media?.url || job.input); $('cancelJob').hidden = !ACTIVE.has(job.status) || nativeFileReady(job); $('cancelJob').textContent = job.kind === 'inspect' ? 'Cancel lookup' : 'Cancel download';
  $('deleteJob').hidden = job.kind === 'inspect'; $('deleteJob').disabled = false; $('cancelJob').disabled = false;
  if (!$('actionDialog').open) $('actionDialog').showModal();
  if (job.status === 'complete' && job.resultReady) {
    $('actionStatus').textContent = 'Preparing your secure download…';
    // Avoid loading large videos into mobile memory. File sharing is opt-in and
    // capped; direct attachment delivery streams files of any accepted size.
    $('shareFile').hidden = !canPrepareShare(job);
    $('saveFile').textContent = photoVideoType(job) ? 'Save to Files' : 'Download';
    if (photoVideoType(job)) $('shareFile').textContent = 'Prepare for Photos';
    try { await prepareTicket(job, epoch); } catch (error) { if (actionCurrent(id, epoch)) $('actionStatus').textContent = error.message; }
  }
}
async function shareAction() {
  const id = state.actionId, job = getJob(id), epoch = state.actionEpoch; if (!job) return;
  if (state.share) {
    // This call is made directly from the second tap, preserving iOS activation.
    try { await navigator.share(photoVideoType(job) ? {files:[state.share]} : {files:[state.share], title:titleFor(job)}); } catch (error) { if (error.name !== 'AbortError' && actionCurrent(id, epoch)) $('actionStatus').textContent = 'Sharing is unavailable here. Use Save file instead.'; }
    return;
  }
  $('shareFile').disabled = true; $('actionStatus').textContent = 'Preparing the file for your share sheet…';
  try {
    const blob = await request(jobPath(id) + '/file', {binary:true, timeout:90000});
    if (!actionCurrent(id, epoch)) return;
    state.share = makeShareFile(job, blob);
    $('shareFile').textContent = photoVideoType(job) ? 'Save to Photos' : 'Share file';
    $('actionStatus').textContent = photoVideoType(job) ? 'Tap Save to Photos, then choose Save Video in the share sheet.' : 'Ready. Tap Share file to open your share sheet.';
  } catch (error) { if (actionCurrent(id, epoch)) $('actionStatus').textContent = error.message; }
  finally { if (actionCurrent(id, epoch)) $('shareFile').disabled = false; }
}
async function cancelAction() {
  const id = state.actionId, epoch = accountEpoch(); $('cancelJob').disabled = true;
  try { await request(jobPath(id) + '/cancel', {method:'POST'}); if (epoch !== accountEpoch()) return; $('actionDialog').close(); await refresh(); }
  catch (error) { if (epoch === accountEpoch()) { $('actionStatus').textContent = error.message; $('cancelJob').disabled = false; } }
}
async function deleteAction() {
  const id = state.actionId, job = getJob(id), epoch = accountEpoch(); if (!job) return;
  if (!await confirmAction(ACTIVE.has(job.status) ? 'Remove “' + titleFor(job) + '” from the queue and delete its history?' : 'Delete “' + titleFor(job) + '” and its saved file and history?')) return;
  if (epoch !== accountEpoch()) return;
  $('deleteJob').disabled = true;
  try {
    await request(jobPath(id), {method:'DELETE'});
    if (epoch !== accountEpoch()) return;
    state.deletedIds.add(id); state.revision++; state.olderJobs.delete(id);
    state.sessionJobs.delete(id); state.autoSaveJobs.delete(id);
    state.nativeTransfers.delete(id); state.nativeStatuses.delete(id);
    if (state.nativePostJob?.id === id) { state.nativePostJob = null; notice(); }
    if (state.readyDownload?.url && new URL(state.readyDownload.url, BACKEND).pathname === '/api' + jobPath(id) + '/file') state.readyDownload = null;
    state.jobs = state.jobs.filter(item => item.id !== id);
    if (state.cursor === id) { state.cursor = null; state.olderLoaded = false; state.olderJobs.clear(); scheduleRefresh(500); }
    $('loadOlder').hidden = !state.cursor; $('actionDialog').close();
    renderJobs(); renderProcessing(); renderDownloadStatus();
  }
  catch (error) { if (epoch === accountEpoch()) { $('actionStatus').textContent = error.message; $('deleteJob').disabled = false; } }
}

$('menuButton').onclick = () => setMenu(!state.menu); $('closeMenu').onclick = () => closeMenu(); $('menuScrim').onclick = () => closeMenu();
$('profileButton').onclick = openAccount; $('menuAccount').onclick = openAccount; $('menuSignOut').onclick = () => void signOutAction(); $('accountSignOut').onclick = () => void signOutAction();
for (const button of document.querySelectorAll('.close-dialog')) button.onclick = () => button.closest('dialog').close();
for (const dialog of document.querySelectorAll('dialog')) dialog.addEventListener('click', event => { if (event.target !== dialog) return; const box = dialog.getBoundingClientRect(); if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) dialog.close(); });
$('actionDialog').addEventListener('close', () => { state.actionId = ''; state.actionEpoch++; state.share = null; state.ticket = null; $('reexportPanel').hidden = true; $('saveFile').removeAttribute('href'); });
document.addEventListener('keydown', event => {
  if (!state.menu) return;
  if (event.key === 'Escape') { event.preventDefault(); closeMenu(); }
  if (event.key === 'Tab') { const elements = [...$('navigation').querySelectorAll('a,button')], first = elements[0], last = elements.at(-1); if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); } else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); } }
});
$('sourceForm').onsubmit = event => { event.preventDefault(); submitSource(); };
$('localVideoDialog').onclose = () => {
  if (!$('localVideoDialog').open) $('localVideoLink').removeAttribute('href');
};
$('sourceInput').addEventListener('paste', () => { setTimeout(() => submitSource(true), 0); });
$('sourceInput').addEventListener('input', clearPostHelp);
$('sourceInput').addEventListener('input', () => { if (state.searchQuery && $('sourceInput').value.trim() !== state.searchQuery) { resetSearch(); $('searchResults').hidden = true; } if (state.selected && $('sourceInput').value.trim() !== state.selected.url) { clearTimeout(state.qualityTimer); discardQueuedDownload(); finishQualityRefresh(); state.selected = null; $('selection').hidden = true; renderDownloadStatus(); } });
$('clearResults').onclick = () => { state.lookupGeneration++; state.pending = false; $('sourceSubmit').disabled = false; resetSearch(); rememberInspection(''); $('searchResults').hidden = true; };
$('loadMoreResults').onclick = () => void loadMoreResults();
for (const radio of document.querySelectorAll('input[name=quality]')) radio.onchange = () => { discardQueuedDownload(); state.quality = radio.value; if (state.selected?.url) queueQualityRefresh(); };
for (const radio of document.querySelectorAll('input[name=downloadMode]')) radio.onchange = () => { discardQueuedDownload(); state.downloadMode = radio.value; renderOutputControls(); };
$('outputFormat').onchange = () => { discardQueuedDownload(); state[state.downloadMode === 'audio' ? 'audioFormat' : 'videoFormat'] = $('outputFormat').value; renderDownloadStatus(); };
$('downloadButton').onclick = () => downloadSelected(); $('refreshButton').onclick = () => void refresh();
$('moisesOpenButton').onclick = () => void openInMoises();
$('moisesSetupButton').onclick = showMoisesSetup;
$('moisesSetupDone').onclick = completeMoisesSetup;
$('downloadFallback').onclick = event => { if (!state.readyDownload || seconds(state.readyDownload.expiresAt) <= Date.now() + 5000) { event.preventDefault(); notice('This secure save link expired. Open Download history and choose Download to get a new link.', true); renderDownloadStatus(); } };
$('loadOlder').onclick = () => void loadOlder();
$('shareFile').onclick = () => void shareAction(); $('cancelJob').onclick = () => void cancelAction(); $('deleteJob').onclick = () => void deleteAction();
$('retryJob').onclick = toggleReexport;
$('reexportMode').onchange = () => { const job = getJob(state.actionId); if (job) updateReexportOptions(job); };
$('reexportSubmit').onclick = submitReexport;
function handleSaveFile(event) { if (!state.ticket || seconds(state.ticket.expiresAt) <= Date.now() + 5000) { event.preventDefault(); const job = getJob(state.actionId), epoch = state.actionEpoch; if (job) void prepareTicket(job, epoch).then(() => { if (actionCurrent(job.id, epoch)) $('actionStatus').textContent = 'Download refreshed. Tap Save file again.'; }).catch(error => { if (actionCurrent(job.id, epoch)) $('actionStatus').textContent = error.message; }); } }
$('saveFile').onclick = handleSaveFile;
window.addEventListener('pagehide', () => { if ($('browserDialog').open) { resetBrowserDialog(); $('browserDialog').close(); }  resetMoisesHandoff(); state.visitEpoch++; state.sessionJobs.clear(); renderJobs(); renderProcessing(); });
window.addEventListener('online', () => void refresh()); window.addEventListener('offline', () => { showServerVersion(); $('connectionStatus').textContent = 'You are offline. Accepted jobs continue on FUPCJ Server.'; $('connectionStatus').classList.add('offline'); });
document.addEventListener('visibilitychange', () => { if (document.hidden) clearTimeout(state.timer); else { checkAutoSaves(); void refresh(); void loadProfile(); } }); window.addEventListener('pageshow', () => { if (user()) { checkAutoSaves(); void refresh(); void loadProfile(); } });
// Same touch thresholds and protections as Vision and Venture.
window.MobileMenuSwipe.install({
 enabled:()=>!!user()&&!$('application').inert&&!$('application').hidden&&!document.documentElement.classList.contains('mobile-portrait-required'),
 isOpen:()=>state.menu,
 open:()=>setMenu(true,false),
 close:()=>closeMenu(false)
});
void loadMenuAnimation();
void initAuth(accountChanged).catch(error => { settleAuth(null); $('authStatus').textContent = authError(error); });


// History has its own panel so a long download list never scrolls the app menu.
function installHistoryPanel(){
 const section=document.querySelector('#navigation .nav-history');if(!section)return;
 const dialog=document.createElement('dialog');dialog.id='downloadHistoryDialog';dialog.className='modal download-history-dialog';
 const close=document.createElement('button');close.className='icon-button';close.type='button';close.setAttribute('aria-label','Close download history');close.textContent='×';close.onclick=()=>dialog.close();
 dialog.append(close,section);document.body.append(dialog);
 const button=document.createElement('button');button.type='button';button.id='openDownloadHistory';button.className='text-button';button.textContent='Download history';button.onclick=()=>{closeMenu(false);dialog.showModal();};
 const links=document.querySelector('#navigation nav');links.before(button);links.classList.add('nav-app-links');$('navigation').append(links);
}
installHistoryPanel();
