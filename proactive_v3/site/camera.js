const sampleMs = 5000;
const toleranceMs = 200;
const maxEdge = 640;

export function policyError(result, expected) {
  // 이전 서버는 score_v3만 지원하며 응답에 정책을 넣지 않는다.
  return (result?.decision_policy ?? 'score_v3') === expected ? '' :
    '서버의 관측 정책이 바뀌었습니다. 페이지를 새로고침하세요.';
}

function deviceError(error) {
  switch (error.name) {
    case 'NotAllowedError':
    case 'SecurityError':
      return '카메라 접근 권한이 거부되었습니다. 브라우저와 운영체제에서 카메라 사용을 허용하세요.';
    case 'NotFoundError':
    case 'OverconstrainedError':
      return '사용할 카메라를 찾을 수 없습니다. 카메라 연결을 확인하세요.';
    case 'NotReadableError':
    case 'AbortError':
      return '카메라를 열 수 없습니다. 연결과 다른 앱의 카메라 사용 여부를 확인하세요.';
    default:
      return '카메라 영상을 시작할 수 없습니다. 장치와 브라우저 설정을 확인하세요.';
  }
}

function captureJpeg(canvas, video) {
  const scale = Math.min(1, maxEdge / Math.max(video.videoWidth, video.videoHeight));
  canvas.width = Math.max(1, Math.round(video.videoWidth * scale));
  canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
  canvas.getContext('2d', {alpha: false}).drawImage(video, 0, 0, canvas.width, canvas.height);
  const url = canvas.toDataURL('image/jpeg', 0.9);
  const prefix = 'data:image/jpeg;base64,';
  if (!url.startsWith(prefix) || url.length <= prefix.length) throw new Error('jpeg_encoding');
  return url.slice(prefix.length);
}

/** 사용자 동작에서 호출한다. 반환한 stop은 권한 요청 중에도 즉시 세션을 취소한다. */
export function startCamera(video, {signal, decisionPolicy = 'score_v3', onStatus, onLive, onResult, onError, onStop} = {}) {
  const requestController = new AbortController();
  const canvas = document.createElement('canvas');
  let stream;
  let stopped = false;
  let frameHandle;
  let ticker;
  let samples = [];
  let target = 0;
  let lastMediaTime;
  let lastFrameNumber;
  let lastFrameAt;
  let requestAt = null;
  let lastStatus;
  const frameCallbacks = typeof video.requestVideoFrameCallback === 'function';

  function status(message) {
    if (message !== lastStatus) {
      lastStatus = message;
      onStatus?.(message);
    }
  }

  function stop() {
    if (stopped) return;
    stopped = true;
    requestController.abort();
    clearInterval(ticker);
    if (frameHandle !== undefined) {
      if (frameCallbacks) video.cancelVideoFrameCallback(frameHandle);
      else clearTimeout(frameHandle);
    }
    signal?.removeEventListener('abort', stop);
    document.removeEventListener('visibilitychange', visibilityChanged);
    window.removeEventListener('pagehide', pageHidden);
    for (const track of stream?.getTracks() ?? []) {
      track.removeEventListener('ended', trackEnded);
      track.stop();
    }
    if (stream && video.srcObject === stream) {
      video.pause();
      video.srcObject = null;
    }
    samples = [];
    canvas.width = canvas.height = 0;
    onStop?.();
  }

  function endWithError(message) {
    if (stopped) return;
    status(message);
    onError?.(message);
    stop();
  }

  function pageHidden() {
    status('화면을 벗어나 카메라를 중지했습니다.');
    stop();
  }

  function visibilityChanged() {
    if (document.hidden) pageHidden();
  }

  function trackEnded() {
    endWithError('카메라 연결이 끊겼습니다. 장치를 확인하고 다시 시작하세요.');
  }

  function refreshStatus() {
    const now = performance.now();
    if (requestAt !== null) {
      const seconds = Math.floor((now - requestAt) / 1000);
      status(`GPU 판정 대기 · ${seconds}초 경과 · 첫 응답은 1분 이상 걸릴 수 있습니다.`);
    } else if (now - lastFrameAt > 2000) {
      status('새 카메라 프레임을 기다리고 있습니다. 장치 연결을 확인하세요.');
    } else {
      status(`10초 구간 수집 중 · ${samples.length}/3장`);
    }
  }

  async function observe(frames) {
    const id = crypto.randomUUID();
    requestAt = performance.now();
    refreshStatus();
    try {
      const response = await fetch('/api/observe', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({id, frames, decision_policy: decisionPolicy}),
        signal: requestController.signal,
      });
      if (stopped) return;
      const result = await response.json().catch(() => null);
      if (stopped) return;
      const mismatch = policyError(result, decisionPolicy);
      if (mismatch) return endWithError(mismatch);
      if (!response.ok) {
        const label = response.status === 422 ? '관측 보류' :
          response.status === 503 ? 'GPU 요청 실패' : '관측 요청 실패';
        const detail = typeof result?.error === 'string' ? result.error : `HTTP ${response.status}`;
        onError?.(`${label} · ${detail}`, {id, frames, status: response.status, decided_at: Date.now() / 1000});
        return;
      }
      if (result?.id !== id || !Number.isFinite(result.score) || result.score < 0 || result.score > 1 ||
          !Number.isFinite(result.decided_at)) {
        onError?.('GPU 응답 오류 · 요청 ID, 점수 또는 판정 시각을 확인할 수 없습니다.');
        return;
      }
      onResult?.(result, frames);
    } catch {
      if (!stopped) onError?.('관측 서버 연결 실패 · 로컬 서버 실행 상태와 네트워크를 확인하세요.');
    } finally {
      requestAt = null;
      if (!stopped) refreshStatus();
    }
  }

  function nextFrame() {
    if (stopped) return;
    if (frameCallbacks) frameHandle = video.requestVideoFrameCallback(frame);
    else {
      frameHandle = setTimeout(() => frame(performance.now(), {
        mediaTime: video.currentTime, presentedFrames: video.getVideoPlaybackQuality?.().totalVideoFrames,
      }), 100);
    }
  }

  function frame(now, metadata) {
    if (stopped) return;
    const track = stream.getVideoTracks()[0];
    const captureAt = metadata.captureTime ?? metadata.presentationTime ?? now;
    if (video.readyState < 2 || !video.videoWidth || !video.videoHeight || track?.muted ||
        metadata.mediaTime === lastMediaTime || !Number.isFinite(captureAt) || Math.abs(now - captureAt) > toleranceMs ||
        (metadata.presentedFrames !== undefined && metadata.presentedFrames === lastFrameNumber)) {
      nextFrame();
      return;
    }
    // 중단된 영상이 재개되면 이전 세션의 이미지를 새 타임스탬프로 다시 보내지 않는다.
    if (now - lastFrameAt > 2000 || metadata.mediaTime < lastMediaTime) samples = [];
    lastFrameAt = now;
    lastMediaTime = metadata.mediaTime;
    lastFrameNumber = metadata.presentedFrames;
    if (samples.length === 0 || captureAt >= target) {
      // 타이머 지연으로 5초 지점을 놓쳤으면 실제 프레임으로 새 10초 구간을 연다.
      if (samples.length === 0 || captureAt - target > toleranceMs) {
        samples = [];
        target = captureAt;
      }
      try {
        samples.push({timestamp: (performance.timeOrigin + captureAt) / 1000, jpeg: captureJpeg(canvas, video)});
      } catch {
        endWithError('카메라 프레임을 JPEG로 변환할 수 없습니다. 카메라를 다시 시작하세요.');
        return;
      }
      target += sampleMs;
      if (samples.length === 3) {
        const frames = samples;
        samples = [frames[2]];
        // 긴 GPU 요청 도중 완성된 구간은 대기열에 쌓지 않는다.
        if (requestAt === null) void observe(frames);
      }
      if (!stopped) refreshStatus();
    }
    nextFrame();
  }

  async function open() {
    if (!navigator.mediaDevices?.getUserMedia) {
      endWithError('카메라 API를 사용할 수 없습니다. localhost 또는 HTTPS 주소로 접속하세요.');
      return;
    }
    status('카메라 접근 권한을 확인하고 있습니다.');
    try {
      const acquired = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: {width: {ideal: 640}, height: {ideal: 480}},
      });
      if (stopped) {
        acquired.getTracks().forEach(track => track.stop());
        return;
      }
      stream = acquired;
      const track = stream.getVideoTracks()[0];
      if (!track || track.readyState === 'ended') {
        trackEnded();
        return;
      }
      track.addEventListener('ended', trackEnded);
      video.muted = true;
      video.playsInline = true;
      video.srcObject = stream;
      await video.play();
      if (stopped) return;
      lastFrameAt = performance.now();
      onLive?.();
      if (stopped) return;
      refreshStatus();
      ticker = setInterval(refreshStatus, 1000);
      nextFrame();
    } catch (error) {
      endWithError(deviceError(error));
    }
  }

  if (signal?.aborted || document.hidden) {
    stop();
  } else {
    signal?.addEventListener('abort', stop, {once: true});
    window.addEventListener('pagehide', pageHidden);
    document.addEventListener('visibilitychange', visibilityChanged);
    void open();
  }
  return stop;
}
