import {policyError, startCamera} from './camera.js';

const byId = id => document.getElementById(id);
const names = {low: '저', medium: '중', high: '고'};
const attentionNames = {CASUAL: '일상 활동', FOCUSED: '집중 중', UNKNOWN: '식별 불가'};
const historyKey = 'mindmate.' + byId('policy-version').textContent.toLowerCase() + '.web.observations.1';
const decisionPolicy = byId('policy-version').dataset.policy;
const maxAgeSeconds = 20;
let mode = 'camera';
let level = 'medium';
let levelChosen = false;
let thresholds = {};
let currentSession = null;
let cameraLive = false;
let cameraNotice = '';
let cameraHold = false;
let currentObservation = false;
let lastObservation = null;
let freshnessTimer;
let mock = null;
let mockNotice = '';
let mockRequest = null;
let history = [];

function scoreText(value) {
  if (!Number.isFinite(value)) return '—';
  return Number(value.toFixed(2)) === value ? value.toFixed(2) : String(value);
}

function stamp(seconds, date = false) {
  const time = new Date(seconds * 1000);
  if (!Number.isFinite(time.getTime())) return '—';
  const clock = time.toLocaleTimeString('ko-KR', {hourCycle: 'h23', hour: '2-digit', minute: '2-digit',
                                                second: '2-digit', fractionalSecondDigits: 3});
  return date ? time.toLocaleDateString('ko-KR') + ' ' + clock : clock;
}

function allows(verdict) {
  return verdict?.passed === true && !verdict.reason;
}

function policyReason(verdict, observation) {
  if (verdict.reason === '점수 미달') {
    return '점수(' + scoreText(observation.score) + ')가 ' + names[level] + ' 강도 임계값('
      + scoreText(verdict.threshold) + ')보다 낮습니다.';
  }
  if (verdict.reason) return verdict.reason;
  return (attentionNames[observation.attention] || '관측된 활동') + ' 장면에서 '
    + scoreText(observation.score) + '점으로 ' + names[level] + ' 강도 임계값(' + scoreText(verdict.threshold) + ')을 통과했습니다.';
}

function renderDecision() {
  const camera = mode === 'camera';
  const observation = camera ? lastObservation?.result : mock;
  const latestCapture = lastObservation?.frames.at(-1)?.timestamp;
  const fresh = currentObservation && (Date.now() / 1000 - latestCapture < maxAgeSeconds);
  const active = camera ? Boolean(fresh && observation) : Boolean(observation);
  const historical = camera && Boolean(observation) && !active;
  const selected = observation?.levels?.[level];
  const threshold = selected?.threshold ?? thresholds[level];
  let title = '관측 대기';
  let why = '첫 관측이 끝나면 개입 가능 여부와 이유를 표시합니다.';
  let tone = 'idle';
  if (active && selected) {
    const allowed = allows(selected);
    title = allowed ? '개입 가능' : '개입 보류';
    why = policyReason(selected, observation);
    tone = allowed ? 'allow' : 'hold';
  } else if (!camera) {
    title = mockNotice ? '입력 확인' : '계산 중';
    why = mockNotice || '입력한 조건으로 세 강도의 결과를 계산합니다.';
  } else if (cameraNotice) {
    title = cameraHold ? '판정 보류' : '관측 대기';
    why = cameraNotice;
  } else if (historical) {
    why = '마지막 촬영 후 ' + maxAgeSeconds + '초가 지났습니다. 다음 장면을 기다립니다.';
  } else if (currentSession) {
    why = '카메라의 첫 장면과 모델 응답을 기다리고 있습니다.';
  }
  byId('decision').dataset.tone = tone;
  byId('decision-origin').textContent = camera ? '실제 카메라' : '모의 입력';
  byId('verdict').textContent = title;
  byId('why').textContent = why;
  byId('score').textContent = scoreText(observation?.score);
  byId('metric-caption').textContent = historical ? '이전 판정 점수' : '개입 적합도 점수';
  byId('threshold').textContent = scoreText(threshold);
  byId('fill').style.width = (Number.isFinite(observation?.score) ? observation.score * 100 : 0) + '%';
  byId('marker').hidden = !Number.isFinite(threshold);
  byId('marker').style.left = (threshold || 0) * 100 + '%';
  const pass = selected?.passed;
  const gate = pass === true ? '점수 기준 통과' : pass === false ? '점수 기준 미통과' : '점수 기준 대기';
  byId('gate').textContent = (historical ? '이전 판정 · ' : '') + gate;
  byId('level-caption').textContent = historical ? '개입 강도 · 이전 장면 비교' : '개입 강도';
  for (const key of Object.keys(names)) {
    const verdict = observation?.levels?.[key];
    const comparison = verdict ? (allows(verdict) ? '가능' : '보류') + ' · ' : '';
    byId(key + '-summary').textContent = comparison + scoreText(verdict?.threshold ?? thresholds[key]);
  }
  byId('evidence').hidden = !(camera && lastObservation);
  byId('evidence-title').textContent = historical ? '이전 판정에 사용한 장면' : '판정에 사용한 장면';
  byId('save-mock').disabled = !mock || !Number.isFinite(mock.score);
}

function renderEvidence(result, frames) {
  const pictures = frames.map((frame, index) => {
    const box = document.createElement('figure');
    const image = document.createElement('img');
    image.alt = '모델이 본 ' + (index + 1) + '번째 장면';
    image.src = 'data:image/jpeg;base64,' + frame.jpeg;
    const caption = document.createElement('figcaption');
    caption.textContent = stamp(frame.timestamp);
    box.append(image, caption);
    return box;
  });
  byId('frames').replaceChildren(...pictures);
  byId('decision-time').textContent = '판정 완료 ' + stamp(result.decided_at, true);
  byId('attention').textContent = (attentionNames[result.attention] || '식별 불가') + ' · ' + result.attention;
  for (const field of ['past', 'now', 'reason']) byId(field).textContent = result[field] || '—';
}

function updateCameraControls() {
  const active = Boolean(currentSession);
  byId('camera-toggle').classList.toggle('active', active);
  byId('camera-toggle').querySelector('span').textContent = active ? '관측 중지' : '카메라 시작';
  byId('camera-video').classList.toggle('live', cameraLive);
  byId('camera-light').classList.toggle('live', cameraLive);
  byId('camera-light').textContent = cameraLive ? '실시간' : active ? '연결 중' : '꺼짐';
  byId('standby').hidden = cameraLive;
  byId('standby-title').textContent = active ? '카메라 연결 중' : '카메라 대기 중';
  byId('standby-tip').textContent = active ? '브라우저에서 카메라 접근을 허용하세요.' : '시작하면 10초 동안의 장면을 모아 판단합니다.';
}

function stopCamera(message = '관측을 중지했습니다. 카메라 시작을 눌러 다시 관측하세요.') {
  const session = currentSession;
  if (!session) return;
  currentSession = null;
  session.controller.abort();
  session.stop?.();
  cameraLive = false;
  cameraHold = false;
  currentObservation = false;
  cameraNotice = message;
  clearTimeout(freshnessTimer);
  byId('camera-stage').textContent = message;
  updateCameraControls();
  renderDecision();
}

function beginCamera() {
  if (mode !== 'camera' || currentSession) return;
  const session = {controller: new AbortController(), stop: null};
  currentSession = session;
  currentObservation = false;
  cameraNotice = '';
  cameraHold = false;
  byId('camera-stage').textContent = '카메라 연결 중';
  updateCameraControls();
  renderDecision();
  const active = () => currentSession === session;
  try {
    session.stop = startCamera(byId('camera-video'), {
      signal: session.controller.signal,
      decisionPolicy,
      onLive() {
        if (!active()) return;
        cameraLive = true;
        updateCameraControls();
      },
      onStatus(message) {
        if (active()) byId('camera-stage').textContent = message;
      },
      onResult(result, frames) {
        if (!active()) return;
        lastObservation = {result, frames};
        currentObservation = true;
        cameraNotice = '';
        cameraHold = false;
        renderEvidence(result, frames);
        renderDecision();
        addRecord('카메라', result, frames.at(-1).timestamp);
        clearTimeout(freshnessTimer);
        const expires = (frames.at(-1).timestamp + maxAgeSeconds) * 1000;
        freshnessTimer = setTimeout(renderDecision, Math.max(0, expires - Date.now() + 10));
      },
      onError(message, context) {
        if (!active()) return;
        cameraNotice = message;
        cameraHold = context?.status === 422;
        currentObservation = false;
        byId('camera-stage').textContent = message;
        if (cameraHold && context.id && context.frames?.length) {
          addRecord('카메라', {id: context.id, decided_at: context.decided_at}, context.frames.at(-1).timestamp, message);
        }
        renderDecision();
      },
      onStop() {
        if (active()) stopCamera(cameraNotice || '카메라가 중지되었습니다. 다시 시작할 수 있습니다.');
      }
    });
  } catch {
    stopCamera('카메라를 열 수 없습니다. 브라우저의 카메라 권한과 연결 상태를 확인하세요.');
  }
}

async function fetchJson(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  const mismatch = policyError(data, decisionPolicy);
  if (mismatch) throw new Error(mismatch);
  if (!response.ok) throw new Error(data.error || '요청을 처리하지 못했습니다.');
  return data;
}

async function evaluateMock() {
  mockRequest?.abort();
  const request = new AbortController();
  mockRequest = request;
  mock = null;
  mockNotice = '';
  const score = byId('score-number').valueAsNumber;
  if (!Number.isFinite(score) || score < 0 || score > 1) {
    mockNotice = '0에서 1 사이의 점수를 입력하세요.';
    renderDecision();
    return;
  }
  byId('score-range').value = score;
  renderDecision();
  const body = {score, attention: byId('mock-attention').value, speaking: byId('speaking').checked,
                dnd: byId('dnd').checked, has_task: byId('has-task').checked, decision_policy: decisionPolicy};
  try {
    const result = await fetchJson('/api/mock', {method: 'POST', headers: {'Content-Type': 'application/json'},
                                                 body: JSON.stringify(body), signal: request.signal});
    if (request.signal.aborted) return;
    mock = result;
  } catch (error) {
    if (request.signal.aborted) return;
    mockNotice = '모의 판정 서버 연결을 확인하세요. ' + error.message;
  }
  renderDecision();
}

function addRecord(source, result, captured, failure = '') {
  const verdict = result.levels?.[level];
  const record = {
    id: result.id || crypto.randomUUID(), source, captured, decided: result.decided_at, level,
    score: result.score ?? null, threshold: verdict?.threshold ?? thresholds[level],
    passed: verdict?.passed ?? null, reason: failure || verdict?.reason || '',
    outcome: failure || !allows(verdict) ? '개입 보류' : '개입 가능', rating: ''
  };
  if (history.some(entry => entry.id === record.id)) return;
  history.unshift(record);
  history.length = Math.min(history.length, 100);
  byId('records').prepend(recordRow(record));
  while (byId('records').childElementCount > 100) byId('records').lastElementChild.remove();
  updateHistory(true);
}

function recordRow(record) {
  const row = document.createElement('li');
  const text = document.createElement('div');
  const heading = document.createElement('strong');
  heading.textContent = record.source + ' · ' + stamp(record.captured, true) + ' · ' + record.outcome;
  const detail = document.createElement('p');
  const gate = record.passed === true ? '통과' : record.passed === false ? '미통과' : '판정 불가';
  detail.textContent = '판정 ' + stamp(record.decided) + ' · 점수 ' + scoreText(record.score) + ' · '
    + names[record.level] + ' ≥ ' + scoreText(record.threshold) + ' · ' + gate + (record.reason ? ' · ' + record.reason : '');
  const ratings = document.createElement('div');
  ratings.className = 'ratings';
  for (const label of ['지금 말 걸어도 괜찮음', '지금은 기다렸으면 함']) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.setAttribute('aria-pressed', String(record.rating === label));
    button.addEventListener('click', () => {
      record.rating = label;
      for (const item of ratings.children) item.setAttribute('aria-pressed', String(item === button));
      updateHistory(true);
    });
    ratings.append(button);
  }
  text.append(heading, detail);
  row.append(text, ratings);
  return row;
}

function updateHistory(save) {
  byId('record-count').textContent = history.length;
  const message = byId('history-message');
  message.textContent = history.length ? '최근 100개 판정과 평가를 이 브라우저에 보관합니다.' : '저장된 판정이 없습니다.';
  if (save) {
    try { localStorage.setItem(historyKey, JSON.stringify(history)); }
    catch { message.textContent = '저장 공간을 사용할 수 없어 이번 실행 동안만 기록합니다.'; }
  }
}

try {
  const saved = JSON.parse(localStorage.getItem(historyKey) || '[]');
  if (Array.isArray(saved)) history = saved.filter(row => row && typeof row.id === 'string' && Object.hasOwn(names, row.level)).slice(0, 100);
} catch { /* 손상되었거나 읽을 수 없는 저장소에서는 새 기록으로 시작한다. */ }
byId('records').append(...history.map(recordRow));
updateHistory(false);

for (const input of document.querySelectorAll('input[name="mode"]')) {
  input.addEventListener('change', () => {
    if (!input.checked) return;
    mode = input.value;
    stopCamera();
    mockRequest?.abort();
    byId('camera-pane').hidden = mode !== 'camera';
    byId('mock-pane').hidden = mode !== 'mock';
    if (mode === 'mock') evaluateMock();
    else renderDecision();
  });
}
for (const input of document.querySelectorAll('input[name="level"]')) {
  input.addEventListener('change', () => {
    if (input.checked) {
      levelChosen = true;
      level = input.value;
      renderDecision();
    }
  });
}
byId('camera-toggle').addEventListener('click', () => currentSession ? stopCamera() : beginCamera());
byId('score-range').addEventListener('input', event => {
  byId('score-number').value = event.target.value;
  evaluateMock();
});
byId('score-number').addEventListener('input', evaluateMock);
for (const field of ['mock-attention', 'speaking', 'dnd', 'has-task']) byId(field).addEventListener('change', evaluateMock);
byId('save-mock').addEventListener('click', () => {
  if (mock) addRecord('모의', mock, mock.decided_at);
});
fetchJson('/api/settings').then(settings => {
  thresholds = settings.thresholds;
  if (!levelChosen && Object.hasOwn(names, settings.default_level)) {
    level = settings.default_level;
    document.querySelector('input[name="level"][value="' + level + '"]').checked = true;
  }
  renderDecision();
}).catch(error => {
  byId('camera-stage').textContent = '로컬 관측 서버를 확인하세요. ' + error.message;
});
