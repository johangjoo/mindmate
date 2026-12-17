/* The Pi runtime owns settings. Reconnecting never sends defaults. */
(function () {
  "use strict";
  var demo = new URLSearchParams(location.search).get("demo") === "1";
  var diagnostics = new URLSearchParams(location.search).get("diagnostics") === "1";
  document.body.classList.toggle("robot-mode", !diagnostics);
  document.body.classList.toggle("diagnostics-mode", diagnostics);
  var characters = (window.CHARACTERS && window.CHARACTERS.characters) || [];
  var character = characters[0];
  var ws = null, connected = false, retry = 500, snapshot = {}, animation = null, frame = 0;
  var wakeTimer = null;
  var robotWake = document.getElementById("robotWake"), robotPir = document.getElementById("robotPir");
  var robotGesture = document.getElementById("robotGesture");
  var robotIntervention = document.getElementById("robotIntervention");
  var activeAvatar = null, pendingAvatar = null, avatarKey = null, avatarEpoch = 0, avatarScope = null, avatarError = "";
  var avatarRetryTimer = null, avatarRetryDelay = 5000;
  var reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  var ids = ["replyLanguage", "languageStatus", "sprite", "avatarNotice", "statusText", "connectionText", "noticeText", "voiceOutput", "ttsStatus", "memoryToggle", "memoryStatus", "memoryHint", "frequencyRule", "automaticStatus", "proactiveStatus", "frameTransferHint", "gestureTest", "sceneTest", "sceneStatus", "sceneResult", "sceneReason", "sceneDetails", "sceneObservation", "gestureStatus", "gestureLabel", "pirStatus", "pirLabel", "pirNotice", "cameraView", "cameraPreview"];
  var el = {sceneMethod:document.getElementById("sceneMethod")};
  ids.forEach(function (id) { el[id] = document.getElementById(id); });
  var frequencyButtons = Array.from(document.querySelectorAll("[data-frequency]"));
  var modeLabels = {idle:"호출어 대기", connecting:"연결 중", listening:"듣는 중", thinking:"응답 준비 중", speaking:"말하는 중", saving:"대화 저장 중", error:"연결 확인 필요"};
  var gestureLabels = {off:"카메라 대기", starting:"카메라 켜는 중", ready:"카메라 켜짐", hand:"손 감지", open:"손바닥 · 0.6초 유지", stop:"손바닥 인식", clipped:"손끝 잘림 · 손을 뒤로", stale:"카메라 신호 지연", error:"카메라 연결 확인"};
  var robotGestureLabels = {off:"손 감지 꺼짐", starting:"손 감지 준비 중", ready:"손 감지 준비", hand:"손 감지", open:"손바닥 · 0.6초 유지", stop:"손바닥 인식", clipped:"손끝 잘림 · 손을 뒤로", stale:"손 감지 지연", error:"손 감지 연결 확인"};
  var interventionLabels = {idle:"선제개입 대기", collecting:"수집 중", judging:"판단 중", preparing:"개입 준비 중", playing:"선제개입", skipped:"개입 안 함", error:"판단 오류", disconnected:"선제개입 연결 대기"};
  var pirLabels = {off:"인체감지 꺼짐", starting:"인체감지 확인 중", clear:"움직임 없음", motion:"움직임 감지", error:"인체감지 연결 확인"};
  var memoryLabels = {idle:"정리 대기", loading:"기억 불러오는 중", ready:"기억 준비됨", saving:"원문 저장 중", waiting:"기억 정리 대기", saved:"기억 정리 완료", raw_saved:"원문 저장됨", busy:"기억 정리 진행 중", error:"저장 상태 확인 필요", disabled:"저장 꺼짐"};
  var sceneLabels = {idle:"분석 대기", collecting:"사진 수집 중", analyzing:"분석 중", draining:"이전 요청 종료 중", complete:"분석 완료", error:"분석 연결 확인 필요", cancelled:"분석 취소됨"};
  var powerButton = document.getElementById("powerButton");
  var powerDialog = document.getElementById("powerDialog");
  var powerCancel = document.getElementById("powerCancel");
  var powerConfirm = document.getElementById("powerConfirm");
  var powerStatus = document.getElementById("powerStatus");
  var powerPending = false, powerAccepted = false, powerRequested = false, powerTimer = null;
  function powerResult(ok, message) {
    if (!powerRequested || powerAccepted) return;
    clearTimeout(powerTimer); powerTimer = null; powerPending = false;
    powerStatus.hidden = false;
    if (ok === true) {
      powerAccepted = true; powerButton.disabled = true;
      powerConfirm.disabled = true; powerCancel.disabled = true;
      if (!powerDialog.open) powerDialog.showModal();
      powerStatus.textContent = "종료 요청을 접수했습니다. 화면이 꺼질 때까지 기다려 주세요.";
    } else {
      powerConfirm.disabled = false; powerCancel.disabled = false;
      powerStatus.textContent = message || "종료 요청을 확인하지 못했습니다. 로봇이 켜져 있으면 다시 시도해 주세요.";
    }
  }
  function closePowerDialog() {
    if (powerPending || powerAccepted) return;
    powerDialog.close(); powerButton.focus();
  }
  powerButton.addEventListener("click", function () {
    if (powerDialog.open) return;
    powerStatus.hidden = true; powerStatus.textContent = "";
    powerDialog.showModal(); powerCancel.focus();
  });
  powerCancel.addEventListener("click", closePowerDialog);
  powerDialog.addEventListener("cancel", function (event) {
    event.preventDefault(); closePowerDialog();
  });
  powerConfirm.addEventListener("click", function () {
    if (powerPending || powerAccepted) return;
    powerStatus.hidden = false;
    if (demo || location.protocol === "file:") {
      powerStatus.textContent = "미리보기에서는 전원을 종료할 수 없습니다."; return;
    }
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) {
      powerStatus.textContent = "로봇에 연결되지 않아 종료할 수 없습니다. 연결 후 다시 시도해 주세요."; return;
    }
    powerPending = true; powerConfirm.disabled = true; powerCancel.disabled = true;
    powerStatus.textContent = "종료 요청 중";
    powerRequested = true;
    try {
      ws.send(JSON.stringify({type:"robot_poweroff", confirm:"poweroff"}));
      if (powerPending) powerTimer = setTimeout(function () { powerResult(false); }, 10000);
    } catch (_) {
      powerResult(false);
    }
  });
  function send(message) {
    if (connected && ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
  }
  function showFrame(name) {
    if (activeAvatar) {
      var next = activeAvatar.images[name];
      if (el.sprite !== next) {
        next.id = "sprite"; next.className = "sprite"; next.alt = "마인드메이트";
        el.sprite.replaceWith(next);
        el.sprite = next;
      }
    } else if (character) {
      el.sprite.src = name === "idle" ? character.sprites.idle : (character.sprites.talk || [character.sprites.idle])[name === "talk_2" ? 1 : 0] || character.sprites.idle;
    }
    el.sprite.classList.toggle("is-idle", connected && snapshot.mode === "idle");
    el.sprite.dataset.avatar = activeAvatar ? activeAvatar.id : "default";
    el.sprite.dataset.frame = name;
  }
  function sprite(talking) {
    if (animation) clearInterval(animation);
    animation = null; frame = 0;
    showFrame(talking ? "talk_1" : "idle");
    if (talking && !reducedMotion.matches && !document.hidden) animation = setInterval(function () {
      showFrame(++frame % 2 ? "talk_2" : "talk_1");
    }, 250);
  }
  function avatarNotice() {
    el.avatarNotice.textContent = avatarError || (pendingAvatar && snapshot.mode !== "idle" ? "대화 종료 후 캐릭터 변경" : snapshot.avatar_notice || "");
    el.avatarNotice.hidden = !el.avatarNotice.textContent;
  }
  function applyPendingAvatar() {
    if (pendingAvatar && snapshot.mode === "idle") {
      activeAvatar = pendingAvatar.avatar;
      pendingAvatar = null;
      sprite(false);
    }
    avatarNotice();
  }
  function decodeFrame(url) {
    return new Promise(function (resolve, reject) {
      var image = new Image();
      var timer = setTimeout(function () { reject(new Error("Image timeout")); }, 15000);
      function fail() { clearTimeout(timer); reject(new Error("Invalid avatar image")); }
      image.onerror = fail;
      image.onload = function () {
        if (image.naturalWidth !== 768 || image.naturalHeight !== 768) { fail(); return; }
        Promise.resolve(typeof image.decode === "function" ? image.decode() : undefined).then(function () {
          clearTimeout(timer); resolve(image);
        }, fail);
      };
      image.src = url;
    });
  }
  function syncAvatar(state, retrying) {
    if (!connected) { avatarNotice(); return; }
    var scope = state.avatar_scope;
    if (typeof scope !== "string" || !/^[0-9a-f]{64}$/.test(scope)) { applyPendingAvatar(); return; }
    if (scope !== avatarScope) {
      // Account changes discard the previous person's images immediately.
      avatarScope = scope; avatarEpoch++; avatarKey = null; pendingAvatar = null; activeAvatar = null; avatarError = "";
      sprite(state.mode === "speaking");
    }
    var key = JSON.stringify([scope, state.avatar_selection_version, state.avatar]);
    if (key === avatarKey) { applyPendingAvatar(); return; }
    if (avatarRetryTimer) clearTimeout(avatarRetryTimer);
    avatarRetryTimer = null;
    if (!retrying) avatarRetryDelay = 5000;
    avatarKey = key;
    var epoch = ++avatarEpoch;
    pendingAvatar = null; avatarError = "";
    if (state.avatar === null) {
      pendingAvatar = {avatar:null};
      applyPendingAvatar();
      return;
    }
    var selected = state.avatar;
    var names = ["idle", "talk_1", "talk_2"];
    var valid = selected && /^[0-9a-f]{32}$/.test(selected.avatar_id) && Number.isSafeInteger(selected.revision) && selected.revision > 0 && Number.isSafeInteger(state.avatar_selection_version) && state.avatar_selection_version >= 0 && selected.frames && Object.keys(selected.frames).sort().join() === names.slice().sort().join();
    if (valid) valid = names.every(function (name) {
      return typeof selected.frames[name] === "string" && new RegExp("^/avatar/" + scope + "/" + selected.avatar_id + "/" + name + "\\.png\\?v=[0-9a-f]{64}$").test(selected.frames[name]);
    });
    if (!valid) { avatarError = "캐릭터 정보 확인 실패 · 기존 화면 유지"; avatarNotice(); return; }
    Promise.all(names.map(function (name) { return decodeFrame(selected.frames[name]); })).then(function (images) {
      if (epoch !== avatarEpoch) return;
      var frames = {}; names.forEach(function (name, index) { frames[name] = images[index]; });
      pendingAvatar = {avatar:{id:selected.avatar_id, images:frames}};
      applyPendingAvatar();
    }, function () {
      if (epoch !== avatarEpoch) return;
      avatarError = "캐릭터 이미지 확인 실패 · 기존 화면 유지";
      avatarNotice();
      // Retry only the local cached images. Never request generation or change
      // the selected account/avatar; clear and new selections cancel this epoch.
      avatarRetryTimer = setTimeout(function () {
        avatarRetryTimer = null;
        if (epoch !== avatarEpoch || !connected) return;
        avatarKey = null;
        syncAvatar(snapshot, true);
      }, avatarRetryDelay);
      avatarRetryDelay = Math.min(30000, avatarRetryDelay * 2);
    });
    avatarNotice();
  }
  reducedMotion.addEventListener("change", function () { sprite(snapshot.mode === "speaking"); });
  document.addEventListener("visibilitychange", function () { sprite(snapshot.mode === "speaking"); });
  function sensor(name, value, labels) {
    el[name + "Status"].dataset.state = labels[value] ? value : "off";
    el[name + "Label"].textContent = labels[value] || labels.off;
  }
  function indicator(node, state, label) {
    if (node.dataset.state !== state) node.dataset.state = state;
    if (node.lastElementChild.textContent !== label) node.lastElementChild.textContent = label;
  }
  function showVoiceStatus() {
    var mode = snapshot.mode;
    var light = mode === "error" ? "error" : ["listening", "thinking", "speaking"].includes(mode) ? "ready" : "off";
    if (wakeTimer !== null) indicator(robotWake, "heard", "호출어 감지");
    else indicator(robotWake, light, el.statusText.textContent);
  }
  function robotStatus(previousSeq) {
    if (!connected) {
      clearTimeout(wakeTimer);
      wakeTimer = null;
    } else if (Number.isSafeInteger(previousSeq) && snapshot.wake_seq > previousSeq) {
      clearTimeout(wakeTimer);
      wakeTimer = setTimeout(function () {
        wakeTimer = null;
        showVoiceStatus();
      }, 2000);
    }
    showVoiceStatus();
    indicator(robotPir, el.pirStatus.dataset.state, connected ? el.pirLabel.textContent : "인체감지 연결 대기");
    var gesture = Object.prototype.hasOwnProperty.call(robotGestureLabels, snapshot.gesture) ? snapshot.gesture : "off";
    // The shared camera stays on in standby, but its hand inference is paused.
    if (!connected || (snapshot.mode === "idle" && !snapshot.gesture_test && gesture !== "error" && gesture !== "stale")) gesture = "off";
    indicator(robotGesture, gesture, connected ? robotGestureLabels[gesture] : "손 감지 연결 대기");
    // Only the backend's explicit playback state denotes an intervention.
    var intervention = Object.prototype.hasOwnProperty.call(interventionLabels, snapshot.intervention_state) ? snapshot.intervention_state : "idle";
    if (!connected) intervention = "disconnected";
    var interventionLabel = interventionLabels[intervention];
    if (intervention === "collecting") {
      var count = snapshot.scene_progress && snapshot.scene_progress.count;
      count = Number.isInteger(count) ? Math.max(0, Math.min(3, count)) : 0;
      interventionLabel += " " + count + "/3";
    }
    indicator(robotIntervention, intervention, interventionLabel);
  }
  function render(state) {
    var wasSpeaking = snapshot.mode === "speaking";
    var previousSeq = snapshot.wake_seq;
    snapshot = state;
    var idle = connected && state.mode === "idle";
    el.connectionText.textContent = demo ? "화면 미리보기" : connected ? "연결됨" : "다시 연결 중";
    el.statusText.textContent = connected ? (modeLabels[state.mode] || "대기 중") : "음성 연결 대기";
    el.statusText.classList.toggle("is-speaking", state.mode === "speaking");
    if (wasSpeaking !== (state.mode === "speaking")) sprite(state.mode === "speaking");
    syncAvatar(state);
    el.sprite.classList.toggle("is-idle", connected && state.mode === "idle");
    el.noticeText.textContent = state.notice || "";
    el.voiceOutput.textContent = state.tts_model === "qwen-1.7b" ? "Qwen 1.7B" : state.tts_model || "";
    el.ttsStatus.textContent = {ready:"연결됨",checking:"연결 확인 중",error:"음성 서버 연결 실패",retrying:"다시 연결 중"}[state.tts_status] || state.tts_status || "연결 확인 중";
    var languages = {ko:"한국어",ja:"일본어",en:"영어",zh:"중국어",auto:"자동"};
    var active = state.active_language;
    el.replyLanguage.value = state.response_language || "ko";
    el.replyLanguage.disabled = !connected || !state.language_ready || !Number.isSafeInteger(state.language_version);
    el.languageStatus.textContent = state.language_notice || (active && active !== state.response_language ?
      "현재 대화 · " + languages[active] : "");
    el.languageStatus.hidden = !el.languageStatus.textContent;
    var saving = state.memory_enabled !== false;
    el.memoryToggle.textContent = saving ? "켜짐" : "꺼짐";
    el.memoryToggle.setAttribute("aria-pressed", String(saving));
    el.memoryToggle.disabled = !idle;
    var count = Number.isInteger(state.memory_pending_count) ? " · " + state.memory_pending_count + "/5회" : "";
    el.memoryStatus.textContent = saving ? (memoryLabels[state.memory_status] || "확인 중") + count : "새 대화 저장 꺼짐";
    el.memoryHint.textContent = saving ? "원문은 매회 저장 · 기억은 5회마다 정리 · 일정은 매회 처리" : "기존 기억은 조회 · 새 대화는 저장하지 않음";
    var frequency = state.proactive_frequency || "high";
    frequencyButtons.forEach(function (button) {
      button.disabled = !idle || state.frequency_settings_version === null;
      button.setAttribute("aria-pressed", String(button.dataset.frequency === frequency));
    });
    var scored = state.proactive_method === "v3_5";
    var consecutive = state.proactive_method === "jhj";
    var judgement = state.scene_judgement;
    el.sceneMethod.textContent = scored ? "YSI V3.5" : consecutive ? "JHJ" : "";
    el.frequencyRule.textContent = scored && judgement && judgement.frequency === frequency ?
      "여가·휴식 중 " + judgement.threshold.toFixed(2) + "점 이상" :
      consecutive ? "연속 " + ({high:1,medium:2,low:3}[frequency] || 1) + "회 허용 시 통과" : "";
    var automatic = state.scene_auto === true;
    el.automaticStatus.textContent = connected ? (automatic ? "자동 발화 켜짐" : "자동 발화 꺼짐") : "자동 발화 확인 중";
    el.proactiveStatus.textContent = automatic && connected ? (state.proactive || "조건 확인 중") : "";
    el.proactiveStatus.hidden = !el.proactiveStatus.textContent;
    el.frameTransferHint.textContent = automatic ? "움직임·허용시간·알릴 일정 조건 충족 시 사진 3장 자동 전송. 수동 분석도 서버로 전송." : "장면 분석 시 사진 3장을 서버로 전송";
    sensor("gesture", state.gesture, gestureLabels);
    sensor("pir", state.pir, pirLabels);
    if (!diagnostics) robotStatus(previousSeq);
    el.pirNotice.textContent = connected && state.pir === "error" && typeof state.pir_notice === "string" ? state.pir_notice : "";
    el.pirNotice.hidden = !el.pirNotice.textContent;
    var busy = ["collecting","analyzing","draining"].indexOf(state.scene_status) !== -1;
    el.gestureTest.disabled = !idle || busy;
    el.gestureTest.textContent = automatic ? (state.gesture_test ? "미리보기 끄기" : "미리보기 켜기") : (state.gesture_test ? "카메라 끄기" : "카메라 켜기");
    el.sceneTest.disabled = !idle || busy;
    el.sceneStatus.textContent = state.scene_notice || sceneLabels[state.scene_status] || "분석 대기";
    if (scored) {
      var activity = {CASUAL:"여가·휴식",FOCUSED:"집중 중",UNKNOWN:"활동 불명"};
      el.sceneResult.textContent = connected && !busy && judgement && judgement.frequency === frequency &&
        Number.isFinite(judgement.score) && state.scene_status === "complete" ?
        (activity[judgement.attention] || "활동 불명") + " · " + judgement.score + "점" : "";
    } else {
      el.sceneResult.textContent = judgement ? ((judgement.condition_met ? "빈도 조건 충족" : "보류") + " · " + (judgement.streak || 0) + "/" + (judgement.required || 1) + "회") : "";
    }
    var reason = judgement && typeof judgement.reason === "string" ? judgement.reason : "";
    el.sceneReason.textContent = reason;
    el.sceneReason.hidden = !reason;
    var observation = typeof state.scene_observation === "string" ? state.scene_observation : "";
    el.sceneObservation.textContent = observation;
    el.sceneDetails.hidden = !observation;
    if (!observation) el.sceneDetails.open = false;
    var preview = connected && (!automatic || state.gesture_test) && typeof state.camera_preview === "string" && state.camera_preview.startsWith("data:image/jpeg;base64,") ? state.camera_preview : null;
    el.cameraView.hidden = !diagnostics || !preview;
    if (diagnostics && preview && el.cameraPreview.getAttribute("src") !== preview) el.cameraPreview.src = preview;
    else if (!diagnostics || !preview) el.cameraPreview.removeAttribute("src");
  }
  el.replyLanguage.addEventListener("change", function () {
    send({type:"set_response_language", language:el.replyLanguage.value, version:snapshot.language_version});
    el.replyLanguage.value = snapshot.response_language || "ko";
  });
  el.memoryToggle.addEventListener("click", function () { send({type:"set_memory_enabled", enabled:snapshot.memory_enabled === false}); });
  frequencyButtons.forEach(function (button) { button.addEventListener("click", function () { send({type:"set_proactive_frequency", frequency:button.dataset.frequency, settings_version:snapshot.frequency_settings_version}); }); });
  el.gestureTest.addEventListener("click", function () { send({type:"set_gesture_test", enabled:!snapshot.gesture_test}); });
  el.sceneTest.addEventListener("click", function () { send({type:"request_scene_analysis"}); });
  function connect() {
    if (location.protocol === "file:") { el.noticeText.textContent = "http://127.0.0.1:8766에서 열어 주세요."; return; }
    var socket = new WebSocket((location.protocol === "https:" ? "wss://" : "ws://") + location.host + "/ws");
    ws = socket;
    socket.onmessage = function (event) {
      if (socket !== ws) return;
      var state;
      try { state = JSON.parse(event.data); } catch (_) { return; }
      if (state.type === "state") { connected = true; retry = 500; render(state); }
      else if (state.type === "robot_poweroff_result") powerResult(state.ok);
      else if (state.type === "error") el.noticeText.textContent = state.message;
    };
    socket.onerror = function () { socket.close(); };
    socket.onclose = function () {
      if (socket !== ws) return;
      connected = false;
      if (powerPending) powerResult(false, "연결이 끊겨 종료 여부를 확인하지 못했습니다. 로봇이 켜져 있으면 다시 시도해 주세요.");
      if (avatarRetryTimer) clearTimeout(avatarRetryTimer);
      avatarRetryTimer = null; avatarKey = null; avatarEpoch++; pendingAvatar = null;
      render(Object.assign({}, snapshot, {mode:"connecting", wake_seq:undefined, camera_preview:null,gesture:"off",pir:"off"}));
      setTimeout(connect, retry); retry = Math.min(5000, retry * 2);
    };
  }
  window.MindmateUI = {getState:function () { return Object.assign({}, snapshot, {connected:connected, demo:demo}); }};
  sprite(false);
  render({mode:"connecting"});
  if (demo) {
    connected = true;
    render({mode:"idle", tts_status:"ready", tts_model:"qwen-1.7b", memory_enabled:true, memory_status:"waiting", memory_pending_count:2, proactive_frequency:"high", gesture:"off", pir:"clear", scene_status:"idle", scene_auto:true, proactive:"움직임 대기"});
  } else connect();
})();
