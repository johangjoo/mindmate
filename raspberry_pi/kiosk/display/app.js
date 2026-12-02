/* The Pi runtime owns settings. Reconnecting never sends defaults. */
(function () {
  "use strict";
  var demo = new URLSearchParams(location.search).get("demo") === "1";
  var characters = (window.CHARACTERS && window.CHARACTERS.characters) || [];
  var character = characters[0];
  var ws = null, connected = false, retry = 500, snapshot = {}, animation = null, frame = 0;
  var ids = ["sprite", "statusText", "connectionText", "noticeText", "voiceOutput", "ttsStatus", "memoryToggle", "memoryStatus", "memoryHint", "frequencyRule", "automaticStatus", "proactiveStatus", "frameTransferHint", "gestureTest", "sceneTest", "sceneStatus", "sceneResult", "sceneReason", "sceneDetails", "sceneObservation", "gestureStatus", "gestureLabel", "pirStatus", "pirLabel", "pirNotice", "cameraView", "cameraPreview"];
  var el = {};
  ids.forEach(function (id) { el[id] = document.getElementById(id); });
  var frequencyButtons = Array.from(document.querySelectorAll("[data-frequency]"));
  var modeLabels = {idle:"호출어 대기", connecting:"연결 중", listening:"듣는 중", thinking:"응답 준비 중", speaking:"말하는 중", saving:"대화 저장 중", error:"연결 확인 필요"};
  var gestureLabels = {off:"카메라 대기", starting:"카메라 켜는 중", ready:"카메라 켜짐", hand:"손 감지", open:"손바닥 · 0.6초 유지", stop:"응답 중단", stale:"카메라 신호 지연", error:"카메라 연결 확인"};
  var pirLabels = {off:"인체감지 꺼짐", starting:"인체감지 확인 중", clear:"움직임 없음", motion:"움직임 감지", error:"인체감지 연결 확인"};
  var memoryLabels = {idle:"정리 대기", loading:"기억 불러오는 중", ready:"기억 준비됨", saving:"원문 저장 중", waiting:"기억 정리 대기", saved:"기억 정리 완료", raw_saved:"원문 저장됨", busy:"기억 정리 진행 중", error:"저장 상태 확인 필요", disabled:"저장 꺼짐"};
  var sceneLabels = {idle:"분석 대기", collecting:"사진 수집 중", analyzing:"분석 중", draining:"이전 요청 종료 중", complete:"분석 완료", error:"분석 연결 확인 필요", cancelled:"분석 취소됨"};
  function send(message) {
    if (connected && ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(message));
  }
  function sprite(talking) {
    if (!character) return;
    if (animation) clearInterval(animation);
    animation = null;
    el.sprite.src = character.sprites.idle;
    if (talking) animation = setInterval(function () {
      var frames = character.sprites.talk || [character.sprites.idle];
      el.sprite.src = frames[frame++ % frames.length];
    }, 180);
  }
  function sensor(name, value, labels) {
    el[name + "Status"].dataset.state = labels[value] ? value : "off";
    el[name + "Label"].textContent = labels[value] || labels.off;
  }
  function render(state) {
    var wasSpeaking = snapshot.mode === "speaking";
    snapshot = state;
    var idle = connected && state.mode === "idle";
    el.connectionText.textContent = demo ? "화면 미리보기" : connected ? "연결됨" : "다시 연결 중";
    el.statusText.textContent = connected ? (modeLabels[state.mode] || "대기 중") : "음성 연결 대기";
    el.statusText.classList.toggle("is-speaking", state.mode === "speaking");
    if (wasSpeaking !== (state.mode === "speaking")) sprite(state.mode === "speaking");
    el.noticeText.textContent = state.notice || "";
    el.voiceOutput.textContent = state.tts_model === "qwen-1.7b" ? "Qwen 1.7B" : state.tts_model || "";
    el.ttsStatus.textContent = {ready:"연결됨",checking:"연결 확인 중",error:"음성 서버 연결 실패",retrying:"다시 연결 중"}[state.tts_status] || state.tts_status || "연결 확인 중";
    var saving = state.memory_enabled !== false;
    el.memoryToggle.textContent = saving ? "켜짐" : "꺼짐";
    el.memoryToggle.setAttribute("aria-pressed", String(saving));
    el.memoryToggle.disabled = !idle;
    var count = Number.isInteger(state.memory_pending_count) ? " · " + state.memory_pending_count + "/5회" : "";
    el.memoryStatus.textContent = saving ? (memoryLabels[state.memory_status] || "확인 중") + count : "새 대화 저장 꺼짐";
    el.memoryHint.textContent = saving ? "원문은 매회 저장 · 기억과 일정은 5회마다 정리" : "기존 기억은 조회 · 새 대화는 저장하지 않음";
    var frequency = state.proactive_frequency || "high";
    frequencyButtons.forEach(function (button) {
      button.disabled = !idle || state.frequency_settings_version === null;
      button.setAttribute("aria-pressed", String(button.dataset.frequency === frequency));
    });
    el.frequencyRule.textContent = "연속 " + ({high:1,medium:2,low:3}[frequency] || 1) + "회 허용 시 통과";
    var automatic = state.scene_auto === true;
    el.automaticStatus.textContent = connected ? (automatic ? "자동 발화 켜짐" : "자동 발화 꺼짐") : "자동 발화 확인 중";
    el.proactiveStatus.textContent = automatic && connected ? (state.proactive || "조건 확인 중") : "";
    el.proactiveStatus.hidden = !el.proactiveStatus.textContent;
    el.frameTransferHint.textContent = automatic ? "움직임·허용시간·알릴 일정 조건 충족 시 사진 3장 자동 전송. 수동 분석도 서버로 전송." : "장면 분석 시 사진 3장을 서버로 전송";
    sensor("gesture", state.gesture, gestureLabels);
    sensor("pir", state.pir, pirLabels);
    el.pirNotice.textContent = connected && state.pir === "error" && typeof state.pir_notice === "string" ? state.pir_notice : "";
    el.pirNotice.hidden = !el.pirNotice.textContent;
    var busy = ["collecting","analyzing","draining"].indexOf(state.scene_status) !== -1;
    el.gestureTest.disabled = !idle || busy;
    el.gestureTest.textContent = automatic ? (state.gesture_test ? "미리보기 끄기" : "미리보기 켜기") : (state.gesture_test ? "카메라 끄기" : "카메라 켜기");
    el.sceneTest.disabled = !idle || busy;
    el.sceneStatus.textContent = state.scene_notice || sceneLabels[state.scene_status] || "분석 대기";
    var judgement = state.scene_judgement;
    el.sceneResult.textContent = judgement ? ((judgement.condition_met ? "빈도 조건 충족" : "보류") + " · " + (judgement.streak || 0) + "/" + (judgement.required || 1) + "회") : "";
    var reason = judgement && typeof judgement.reason === "string" ? judgement.reason : "";
    el.sceneReason.textContent = reason;
    el.sceneReason.hidden = !reason;
    var observation = typeof state.scene_observation === "string" ? state.scene_observation : "";
    el.sceneObservation.textContent = observation;
    el.sceneDetails.hidden = !observation;
    if (!observation) el.sceneDetails.open = false;
    var preview = connected && (!automatic || state.gesture_test) && typeof state.camera_preview === "string" && state.camera_preview.startsWith("data:image/jpeg;base64,") ? state.camera_preview : null;
    el.cameraView.hidden = !preview;
    if (preview && el.cameraPreview.getAttribute("src") !== preview) el.cameraPreview.src = preview;
    else if (!preview) el.cameraPreview.removeAttribute("src");
  }
  el.memoryToggle.addEventListener("click", function () { send({type:"set_memory_enabled", enabled:snapshot.memory_enabled === false}); });
  frequencyButtons.forEach(function (button) { button.addEventListener("click", function () { send({type:"set_proactive_frequency", frequency:button.dataset.frequency, settings_version:snapshot.frequency_settings_version}); }); });
  el.gestureTest.addEventListener("click", function () { send({type:"set_gesture_test", enabled:!snapshot.gesture_test}); });
  el.sceneTest.addEventListener("click", function () { send({type:"request_scene_analysis"}); });
  function connect() {
    if (location.protocol === "file:") { el.noticeText.textContent = "http://127.0.0.1:8766에서 열어 주세요."; return; }
    var socket = new WebSocket("ws://" + location.host + "/ws");
    ws = socket;
    socket.onmessage = function (event) {
      if (socket !== ws) return;
      var state;
      try { state = JSON.parse(event.data); } catch (_) { return; }
      if (state.type === "state") { connected = true; retry = 500; render(state); }
      else if (state.type === "error") el.noticeText.textContent = state.message;
    };
    socket.onerror = function () { socket.close(); };
    socket.onclose = function () {
      if (socket !== ws) return;
      connected = false;
      render(Object.assign({}, snapshot, {mode:"connecting", camera_preview:null,gesture:"off",pir:"off"}));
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
