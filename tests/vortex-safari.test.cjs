const {test} = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const vm = require('node:vm');

// Run the generated Share extension resource without Xcode or a signed-in device.
const source = execFileSync(process.platform === 'win32' ? 'python' : 'python3', [
  '-B', '-c', 'from generate_project import safari_script; print(safari_script())'
], {cwd: path.join(__dirname, '../ios'), encoding: 'utf8'});
const script = new vm.Script(source);
const file = 'https://video-abc.xx.fbcdn.net/v/clip.mp4?oh=ab%2Fx%3D&oe=0001';
const post = 'https://www.facebook.com/share/v/abc/';

function player(fields = {}) {
  return {
    videoWidth: 720, videoHeight: 1280, duration: 41.5, currentSrc: file, readyState: 4,
    paused: true, played: {length: 1}, getAttribute: () => null,
    getBoundingClientRect: () => ({left: 0, top: 0, right: 360, bottom: 640, width: 360, height: 640}),
    ...fields
  };
}

function share(page, videos, subframe = false) {
  const context = {
    location: new URL(page), URL, innerWidth: 390, innerHeight: 720,
    document: {hidden: true, querySelectorAll: () => videos},
    getComputedStyle: () => ({display: 'block', visibility: 'visible', opacity: '1'})
  };
  context.window = context;
  context.top = subframe ? {} : context;
  script.runInNewContext(context);
  const results = [];
  context.ExtensionPreprocessingJS.run({completionFunction: value => results.push({...value})});
  assert.equal(results.length, 1);
  return results[0];
}

test('Safari Share returns a played direct video after the sheet covers the page', () => {
  for (const [page, url] of [[post, file], ['https://www.instagram.com/reel/abc/', 'https://scontent.cdninstagram.com/v/reel.mp4']]) {
    assert.deepEqual(share(page, [player({currentSrc: url})]), {
      vortexSafari: 1, page, state: 'ready', url, width: 720, height: 1280, duration: 41.5
    });
  }
});

test('Safari Share never includes a media address from blocked or ambiguous playback', () => {
  for (const [state, videos] of [
    ['idle', []], ['idle', [player({played: {length: 0}})]],
    ['idle', [player({checkVisibility: () => false})]], ['ambiguous', [player(), player()]],
    ['restricted', [player({mediaKeys: {}})]], ['restricted', [player({getAttribute: () => 'nodownload'})]],
    ['stream', [player({currentSrc: 'blob:https://facebook.com/abc'})]],
    ['stream', [player({currentSrc: file + '&byte_start=128'})]],
    ['stream', [player({currentSrc: 'https://example.com/clip.mp4'})]]
  ]) {
    assert.deepEqual(share(post, videos), {vortexSafari: 1, page: post, state});
  }
});

test('Safari Share preserves ordinary page links and isolates private hosts and frames', () => {
  for (const page of ['https://example.org/video?v=1', 'https://facebook.com.example.org/reel/3/']) {
    assert.deepEqual(share(page, [player()]), {vortexSafari: 1, page, state: 'page'});
  }
  for (const page of ['https://www.facebook.com/login/', 'https://instagram.com/accounts/login/', file, 'https://fb.watch/abc/']) {
    assert.deepEqual(share(page, [player()]), {vortexSafari: 1, page, state: 'idle'});
  }
  assert.deepEqual(share(post, [player()], true), {vortexSafari: 1, page: '', state: 'idle'});
  assert.doesNotMatch(source, /document\.cookie|localStorage|sessionStorage|console\.|fetch\s*\(|XMLHttpRequest|sendBeacon/);
});
