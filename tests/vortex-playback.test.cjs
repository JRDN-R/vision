// Run the embedded WebKit probe itself, with no network or user account.
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const source = fs.readFileSync('ios/App/MetaPlayback.swift', 'utf8');
const probe = new vm.Script(source.match(/static let inspect = #"""([\s\S]*?)"""#/)[1]);
const fb = 'https://video-abc.xx.fbcdn.net/v/t42/Fb123.mp4?oe=1234&oh=a%2Bb%3D';
const ig = 'https://scontent.cdninstagram.com/o1/v/t2/f2/m86/example.mp4?efg=ABC';
const page = 'https://www.facebook.com/watch/?v=1';
function player(fields = {}) {
  return {
    error:null, readyState:4, videoWidth:720, videoHeight:1280, duration:57.2, currentSrc:fb,
    paused:false, played:{length:1}, getAttribute:() => null,
    getBoundingClientRect:() => ({top:20, left:0, bottom:660, right:360, width:360, height:640}),
    ...fields
  };
}
function context(videos, href = page) {
  const scope = {
    location:new URL(href), URL, innerHeight:844, innerWidth:390,
    getComputedStyle:v => ({visibility:'visible', opacity:'1', display:'block', ...v.style}),
    document:{hidden:false, querySelectorAll:selector => {assert.equal(selector, 'video'); return videos;}}
  };
  scope.window = scope.top = scope;
  return vm.createContext(scope);
}
function read(scope) {
  return JSON.parse(JSON.stringify(probe.runInContext(scope)));
}
function inspect(fields, href) { return read(context([player(fields)], href)); }

test('preserves only the selected player’s original signed file URL and metadata', () => {
  for (const [href, src] of [[page,fb], ['https://m.instagram.com/reel/XYZ/',ig],
                             ['https://mbasic.facebook.com/story.php?id=123',fb]]) {
    assert.deepEqual(inspect({currentSrc:src, disableRemotePlayback:true}, href),
                     {state:'ready', url:src, width:720, height:1280, duration:57.2});
  }
  assert.equal(inspect({paused:true}).url, fb);
  assert.equal(inspect({currentSrc:fb.replace('.mp4', '.MOV')}).state, 'ready');
  assert.equal(inspect({currentSrc:ig.replace('.mp4', '.m4v')}).state, 'ready');
});

test('no results in subframes, hidden documents, sign-in pages or unrelated origins', () => {
  for (const url of ['https://facebook.com.evil.test/watch', 'http://instagram.com/reels/1',
      'https://www.instagram.com/accounts/login/', 'https://www.facebook.com/checkpoint/',
      'https://facebook.com:8443/', 'https://someone@facebook.com/', 'https://example.org/']) {
    assert.deepEqual(inspect({}, url), {state:'idle'});
  }
  const hidden = context([player()]);
  hidden.document.hidden = true;
  assert.deepEqual(read(hidden), {state:'idle'});
  hidden.document.hidden = false;
  hidden.top = {};
  assert.deepEqual(read(hidden), {state:'idle'});
});

test('hidden players, small previews, unplayed video and stale playback do not count', () => {
  const video = player();
  const scope = context([video]);
  assert.equal(read(scope).url, fb);
  video.currentSrc = ig;
  assert.equal(read(scope).url, ig);
  video.currentSrc = '';
  assert.deepEqual(read(scope), {state:'stream'});
  for (const fields of [
    {paused:true, played:{length:0}}, {readyState:0}, {videoWidth:0}, {error:{}},
    {style:{opacity:'0'}}, {style:{visibility:'hidden'}}, {checkVisibility:()=>false},
    {getBoundingClientRect:()=>({top:40, bottom:96, left:12, right:96, width:84, height:56})},
    {getBoundingClientRect:()=>({top:730, bottom:1370, left:10, right:370, width:360, height:640})}
  ]) assert.deepEqual(inspect(fields), {state:'idle'});
  assert.deepEqual(read(context([])), {state:'idle'});
});

test('an active player wins over a paused one but equally active videos are ambiguous', () => {
  const videos = [player({currentSrc:ig, paused:true}), player()];
  const scope = context(videos);
  assert.equal(read(scope).url, fb);
  videos[0].paused = false;
  assert.deepEqual(read(scope), {state:'ambiguous'});
  videos.forEach(v=>v.paused=true);
  assert.deepEqual(read(scope), {state:'ambiguous'});
});

test('explicit download restrictions and encrypted playback are respected', () => {
  for (const fields of [{mediaKeys:{}}, {webkitKeys:{}}, {controlsList:{contains:n=>n==='nodownload'}},
    {getAttribute:key=>key==='controlslist' ? 'nofullscreen NoDownload' : null}]) {
    assert.deepEqual(inspect(fields), {state:'restricted'});
  }
  assert.deepEqual(read(context([player({paused:true}), player({mediaKeys:{}})])), {state:'restricted'});
});

test('untrusted, partial, live and segmented media never return a download URL', () => {
  for (const src of ['blob:https://facebook.com/123', 'data:video/mp4,123', 'file:///tmp/movie.mp4',
    'https://evilfbcdn.net/a.mp4', 'https://video.fbcdn.net.evil.test/video.mp4',
    'https://cdninstagram.com/movie.mp4', 'https://127.0.0.1/video.mp4',
    'https://user:pass@video.fbcdn.net/video.mp4', 'https://video.fbcdn.net:444/video.mp4',
    'https://video.fbcdn.net/folder/seg19.mp4', 'https://video.fbcdn.net/dash/a.mp4',
    fb.replace('https:', 'http:'), fb + '#frag', fb + '&byte%73tart=0', fb + '&byte_end=2',
    fb + '&range=0-3', fb + '&start_byte=42', fb + '&segment=1', fb + '&chunk=10',
    ig.replace('.mp4', '.m3u8'), ig.replace('.mp4', '.m4s'), ig.replace('.mp4', '.mpd'),
    ig.replace('.mp4', '.mp3'), ig.replace('.mp4', '.jpg'), ig + 'a'.repeat(8192)]) {
    assert.deepEqual(inspect({currentSrc:src}), {state:'stream'});
  }
  for (const fields of [{srcObject:{}}, {duration:Infinity}, {duration:NaN}, {duration:0}]) {
    assert.deepEqual(inspect(fields), {state:'stream'});
  }
});

const posts = vm.createContext({window:{}, URL});
vm.runInContext(fs.readFileSync('web/vortex-post.js', 'utf8'), posts);
test('post handoff accepts known routes, strips tracking and never forwards a login or open redirect', () => {
  const failure = 'The media website requires sign-in for this request.';
  for (const [raw, provider, clean] of [
    ['https://www.facebook.com/share/v/xY-3/?mibextid=test','Facebook','https://www.facebook.com/share/v/xY-3/'],
    ['https://m.facebook.com/watch/?v=37&next=https://example.org','Facebook','https://m.facebook.com/watch/?v=37'],
    ['https://facebook.com/story.php?story_fbid=456&id=789&token=123','Facebook','https://facebook.com/story.php?story_fbid=456&id=789'],
    ['fb.watch/abc123/','Facebook','https://fb.watch/abc123/'],
    ['www.instagram.com/reel/Ab_c-1/?igsh=test','Instagram','https://www.instagram.com/reel/Ab_c-1/'],
    ['https://instagram.com/name/reels/XYZ/#key','Instagram','https://instagram.com/name/reels/XYZ/']
  ]) {
    assert.deepEqual({...posts.vortexRestrictedPost(raw, failure)}, {provider, url:clean});
  }
  for (const raw of ['https://facebook.com.evil.test/reel/1/', 'https://l.facebook.com/l.php?u=abc',
                     'https://facebook.com/login/?next=abc', 'https://facebook.com/watch/?v=bad',
                     'https://anyone@facebook.com/share/v/abc/', 'https://instagram.com:8000/p/ABC',
                     'https://instagram.com/accounts/login/', 'https://www.youtube.com/watch?v=37', fb, ig]) {
    assert.equal(posts.vortexRestrictedPost(raw, failure), null, raw);
  }
  for (const error of ['DRM-protected', 'Sign in to your Vision account.', 'Source is limiting requests.', 'Disk full.']) {
    assert.equal(posts.vortexRestrictedPost(page, error), null, error);
  }
});

test('only a user click hands the cleaned post URL to the native viewer, with a regular browser fallback', async () => {
  const post = posts.vortexPost(page);
  const calls = [], failures = [];
  let prevented = 0;
  const click = () => posts.vortexOpenPost(post, {preventDefault:()=>prevented++}, text=>failures.push(text));
  click();
  assert.equal(prevented, 0);
  posts.window.VisionNative = {openVortexPost:async (...args) => {calls.push(args);}};
  click();
  assert.deepEqual(calls, [[page]]);
  assert.equal(prevented, 1);
  posts.window.VisionNative.openVortexPost = async () => {throw Error('not signed in');};
  click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(failures.length, 1);
  assert.equal(prevented, 2);
});
