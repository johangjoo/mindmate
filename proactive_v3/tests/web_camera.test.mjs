import test from 'node:test';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';

// 사이트는 브라우저 ES 모듈이다. Node 프로젝트 설정 없이 동일한 파일을 로드한다.
const source = await readFile(new URL('../site/camera.js', import.meta.url));
const {startCamera} = await import('data:text/javascript;base64,' + source.toString('base64'));
const flush = () => new Promise(resolve => setImmediate(resolve));

function pending() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return {promise, resolve, reject};
}

function browser(t, {polling = false} = {}) {
  function replace(name, value) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, name);
    Object.defineProperty(globalThis, name, {configurable: true, writable: true, value});
    t.after(() => {
      if (previous) Object.defineProperty(globalThis, name, previous);
      else delete globalThis[name];
    });
  }

  let now = 0, frameCallback, timerCallback, frameIndex = 0, requests = 0;
  const document = Object.assign(new EventTarget(), {hidden: false});
  const window = new EventTarget();
  const camera = pending();
  const track = Object.assign(new EventTarget(), {readyState: 'live', muted: false, stop() { this.stops++; }, stops: 0});
  const stream = {getTracks: () => [track], getVideoTracks: () => [track]};
  const video = {
    videoWidth: 1920, videoHeight: 1080, readyState: 4, pause() {}, async play() {},
    requestVideoFrameCallback(fn) {frameCallback = fn; return 27;},
    cancelVideoFrameCallback() {frameCallback = undefined;},
  };
  if (polling) {
    delete video.requestVideoFrameCallback;
    video.getVideoPlaybackQuality = () => ({totalVideoFrames: video.frameNumber});
    replace('setTimeout', fn => {frameCallback = fn; return 27;});
    replace('clearTimeout', () => {frameCallback = undefined;});
  }
  const canvas = {
    getContext: () => ({drawImage(image, x, y, w, h) {
      assert.equal(image, video);
      assert.equal(Math.max(w, h), 640);
      assert.equal(w / h, video.videoWidth / video.videoHeight);
    }}),
    toDataURL(type, quality) {
      assert.equal(type, 'image/jpeg');
      assert.equal(quality, .9);
      return 'data:image/jpeg;base64,' + Buffer.from(String(++frameIndex)).toString('base64');
    },
  };
  document.createElement = name => {assert.equal(name, 'canvas'); return canvas;};
  const http = [], permissions = [], statuses = [], errors = [], results = [], stopped = [];
  const callbacks = {
    onStatus: msg => statuses.push(msg),
    onResult: (r, f) => results.push({result: r, frames: f}),
    onError: (msg, context) => errors.push({msg, context}),
    onStop: () => stopped.push(true),
  };
  replace('performance', {now: () => now, timeOrigin: 1800000000000});
  replace('setInterval', fn => {timerCallback = fn; return 77;});
  replace('clearInterval', () => {timerCallback = undefined;});
  replace('navigator', {mediaDevices: {getUserMedia(options) {permissions.push(options); return camera.promise;}}});
  replace('crypto', {randomUUID: () => String(++requests)});
  replace('document', document);
  replace('window', window);
  replace('fetch', (path, options) => {
    const response = pending();
    http.push({path, options, body: JSON.parse(options.body), response});
    return response.promise;
  });

  function tick(at, metadata = {}) {
    now = at;
    video.currentTime = at / 1000;
    video.frameNumber = metadata.presentedFrames ?? at;
    if (frameCallback) frameCallback(now, {captureTime: now - 3, mediaTime: now / 1000, ...metadata});
  }
  function frames(start = 100, end = 10100) {
    for (let at = start; at <= end; at += 100) tick(at);
  }
  function answer(index, {status = 200, data} = {}) {
    const {body, response} = http[index];
    response.resolve({ok: status === 200, status, json: async () =>
      data ?? {id: body.id, score: .71, decided_at: 1800000042, attention: 'CASUAL'}});
  }
  async function live() {
    const stop = startCamera(video, callbacks);
    camera.resolve(stream);
    await flush();
    return stop;
  }
  return {camera, track, stream, video, document, window, callbacks, http, errors, results, statuses,
    stopped, permissions, frames, tick, answer, live, timer: () => timerCallback?.()};
}

test('송신시각 세 개와 서버 판정은 실제 전송 JPEG와 연결된다', async t => {
  const b = browser(t);
  const stop = await b.live();
  assert.equal(b.permissions.length, 1);
  assert.equal(b.permissions[0].audio, false);
  assert.equal(b.video.srcObject, b.stream);
  b.frames();
  const req = b.http[0];
  assert.equal(req.path, '/api/observe');
  assert.equal(req.body.decision_policy, 'score_v3');
  assert.equal(req.options.method, 'POST');
  assert.deepEqual(req.body.frames.map(f => f.timestamp), [1800000000.097, 1800000005.097, 1800000010.097]);
  assert.deepEqual(req.body.frames.map(f => f.jpeg), ['MQ==', 'Mg==', 'Mw==']);
  b.answer(0);
  await flush();
  assert.deepEqual(b.results[0].frames, req.body.frames);
  assert.equal(b.results[0].result.decided_at, 1800000042);
  stop();
  stop();
  assert.equal(b.track.stops, 1);
  assert.equal(b.video.srcObject, null);
});

test('열린 V3.5 탭은 이전 V3 서버의 결과를 기록하지 않고 카메라를 중지한다', async t => {
  const b = browser(t);
  b.callbacks.decisionPolicy = 'score_v3_5';
  await b.live();
  b.frames();
  assert.equal(b.http[0].body.decision_policy, 'score_v3_5');
  b.answer(0); // 이전 V3 서버에는 응답 정책 필드가 없다.
  await flush();
  assert.equal(b.results.length, 0);
  assert.match(b.errors[0].msg, /새로고침/);
  assert.equal(b.track.stops, 1);
});

test('콜드 GPU 응답 중 한 요청만 실행하고 지난 구간을 대기열에 쌓지 않는다', async t => {
  const b = browser(t);
  const stop = await b.live();
  b.frames(100, 80100);
  b.timer();
  assert.match(b.statuses.at(-1), /70초 경과/);
  assert.equal(b.http.length, 1);
  b.answer(0);
  await flush();
  assert.equal(b.http.length, 1);
  b.frames(80200, 90100);
  assert.equal(b.http.length, 2);
  assert.equal(b.http[1].body.frames[0].timestamp, 1800000080.097);
  assert.notEqual(b.http[0].body.id, b.http[1].body.id);
  stop();
  assert.ok(b.http[1].options.signal.aborted);
  b.answer(1);
  await flush();
  assert.equal(b.results.length, 1);
});

test('영상 흐름이 지연되거나 같은 프레임을 반복하면 새 구간에서 다시 수집한다', async t => {
  const b = browser(t);
  const stop = await b.live();
  b.frames(100, 4800);
  b.tick(5500); // +5초 위치를 400ms 놓쳤다.
  b.frames(5600, 10400);
  assert.equal(b.http.length, 0);
  for (let at = 10500; at < 20000; at += 100) b.tick(at, {mediaTime: 10.4});
  assert.equal(b.http.length, 0);
  b.tick(20000, {captureTime: 18000}); // 이전 프레임의 지연된 콜백도 제외
  b.frames(20100, 30100);
  assert.equal(b.http[0].body.frames[0].timestamp, 1800000020.097);
  stop();
});

test('권한 대기 중 중지하거나 숨겨지면 나중에 획득한 카메라도 즉시 해제한다', async t => {
  const b = browser(t);
  const abort = new AbortController();
  startCamera(b.video, {...b.callbacks, signal: abort.signal});
  abort.abort();
  b.document.hidden = true;
  b.document.dispatchEvent(new Event('visibilitychange'));
  b.camera.resolve(b.stream);
  await flush();
  b.frames();
  assert.equal(b.track.stops, 1);
  assert.equal(b.stopped.length, 1);
  assert.equal(b.video.srcObject, undefined);
  assert.equal(b.http.length, 0);
});

test('프레임 콜백이 없는 브라우저에서도 재생 시간만 바뀐 정지 영상을 제외한다', async t => {
  const b = browser(t, {polling: true});
  const stop = await b.live();
  for (let at = 100; at <= 12100; at += 100) b.tick(at, {presentedFrames: 1});
  assert.equal(b.http.length, 0);
  b.frames(12200, 22200);
  assert.deepEqual(b.http[0].body.frames.map(f => f.timestamp), [1800000012.2, 1800000017.2, 1800000022.2]);
  stop();
});

test('페이지가 숨겨지면 진행 중 응답이 도착해도 결과나 오류를 게시하지 않는다', async t => {
  const b = browser(t);
  await b.live();
  b.frames();
  b.document.hidden = true;
  b.document.dispatchEvent(new Event('visibilitychange'));
  assert.equal(b.track.stops, 1);
  assert.ok(b.http[0].options.signal.aborted);
  b.answer(0, {status: 503, data: {error: 'GPU 미연결'}});
  await flush();
  assert.equal(b.errors.length, 0);
  assert.equal(b.results.length, 0);
  assert.equal(b.stopped.length, 1);
});

test('권한 거부는 카메라 세션을 끝내고 GPU를 호출하지 않는다', async t => {
  const b = browser(t);
  startCamera(b.video, b.callbacks);
  b.camera.reject(Object.assign(new Error(), {name: 'NotAllowedError'}));
  await flush();
  assert.match(b.errors[0].msg, /권한이 거부/);
  assert.equal(b.http.length, 0);
  assert.equal(b.stopped.length, 1);
});

test('GPU와 모델 오류를 구분하고 같은 설정에서 다음 10초 구간을 재시도한다', async t => {
  const b = browser(t);
  const stop = await b.live();
  b.frames();
  b.answer(0, {status: 503, data: {error: '서버 준비 중'}});
  await flush();
  assert.match(b.errors[0].msg, /GPU 요청 실패.*서버 준비 중/);
  b.frames(10200, 20100);
  b.answer(1, {status: 422, data: {error: '점수 누락'}});
  await flush();
  assert.match(b.errors[1].msg, /관측 보류.*점수 누락/);
  assert.deepEqual(b.errors[1].context.frames, b.http[1].body.frames);
  assert.equal(b.errors[1].context.status, 422);
  assert.equal(b.errors[1].context.id, b.http[1].body.id);
  b.frames(20200, 30100);
  b.answer(2, {data: {id: 'wrong', score: .9, decided_at: 5}});
  await flush();
  assert.match(b.errors[2].msg, /응답 오류/);
  assert.equal(b.results.length, 0);
  assert.equal(b.stopped.length, 0);
  stop();
});
