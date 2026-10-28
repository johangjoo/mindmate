/* Kiosk view: voice runtime snapshots are the source of truth. */
(function () {
  "use strict";

  var demo = new URLSearchParams(window.location.search).get("demo") === "1";
  var connected = false;
  var chars = (window.CHARACTERS && window.CHARACTERS.characters) || [];
  var el = {
    sprite: document.getElementById("sprite"),
    charName: document.getElementById("charName"),
    statusText: document.getElementById("statusText"),
    switcher: document.getElementById("switcher"),
    demoTalk: document.getElementById("demoTalk"),
    connection: document.getElementById("connectionText"),
    notice: document.getElementById("noticeText"),
  };

  var currentIndex = 0;
  var mode = "idle"; // "idle" | "speaking"
  var blinkTimer = null;
  var talkTimer = null;
  var talkFrame = 0;

  function currentChar() {
    return chars[currentIndex];
  }

  function setSprite(src) {
    if (el.sprite.getAttribute("src") !== src) {
      el.sprite.setAttribute("src", src);
    }
  }

  function showIdleBase() {
    setSprite(currentChar().sprites.idle);
  }

  // 모든 스프라이트를 미리 로드해 전환 시 깜빡임/지연을 없앤다.
  function preload() {
    chars.forEach(function (ch) {
      var urls = [ch.sprites.idle, ch.sprites.blink].concat(ch.sprites.talk || []);
      urls.forEach(function (u) {
        var img = new Image();
        img.src = u;
      });
    });
  }

  // ── 깜빡임 루프 (idle 상태에서만) ──
  function scheduleBlink() {
    clearTimeout(blinkTimer);
    var delay = 2000 + Math.random() * 3000;
    blinkTimer = setTimeout(function () {
      if (mode !== "idle") {
        scheduleBlink();
        return;
      }
      setSprite(currentChar().sprites.blink);
      setTimeout(function () {
        if (mode === "idle") showIdleBase();
        scheduleBlink();
      }, 140);
    }, delay);
  }

  // ── 말하기 루프 ──
  function startSpeaking() {
    if (mode === "speaking") return;
    mode = "speaking";
    clearTimeout(blinkTimer);
    el.statusText.textContent = "말하는 중";
    el.statusText.classList.add("is-speaking");
    el.sprite.classList.add("is-speaking");
    var frames = currentChar().sprites.talk;
    talkFrame = 0;
    clearInterval(talkTimer);
    talkTimer = setInterval(function () {
      setSprite(frames[talkFrame % frames.length]);
      talkFrame++;
    }, 180);
  }

  function stopSpeaking() {
    if (mode !== "speaking") return;
    mode = "idle";
    clearInterval(talkTimer);
    talkTimer = null;
    el.statusText.textContent = "대기 중";
    el.statusText.classList.remove("is-speaking");
    el.sprite.classList.remove("is-speaking");
    showIdleBase();
    scheduleBlink();
  }

  // ── 캐릭터 전환 ──
  function selectCharacter(index) {
    if (index < 0 || index >= chars.length) return;
    currentIndex = index;
    var ch = currentChar();

    document.documentElement.style.setProperty("--accent", ch.color);
    el.charName.textContent = ch.name;

    // 전환 시 애니메이션 초기화 후 상태에 맞게 다시 시작
    var wasSpeaking = mode === "speaking";
    clearInterval(talkTimer);
    talkTimer = null;
    clearTimeout(blinkTimer);
    mode = "idle";
    el.statusText.classList.remove("is-speaking");
    el.sprite.classList.remove("is-speaking");
    showIdleBase();

    updateSwitcherActive();


    if (wasSpeaking) {
      startSpeaking();
    } else {
      el.statusText.textContent = "대기 중";
      scheduleBlink();
    }
  }

  function buildSwitcher() {
    el.switcher.innerHTML = "";
    chars.forEach(function (ch, i) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "char-btn";
      btn.dataset.index = String(i);

      var chip = document.createElement("span");
      chip.className = "chip";
      chip.style.background = ch.color;

      var label = document.createElement("span");
      label.textContent = ch.name;

      btn.appendChild(chip);
      btn.appendChild(label);
      btn.addEventListener("click", function () {
        requestCharacter(ch.id);
      });
      el.switcher.appendChild(btn);
    });
  }

  function updateSwitcherActive() {
    var btns = el.switcher.querySelectorAll(".char-btn");
    btns.forEach(function (b) {
      b.classList.toggle("active", Number(b.dataset.index) === currentIndex);
    });
  }

  var labels = {
    idle: "호출어 대기", connecting: "연결 중", listening: "듣는 중",
    thinking: "응답 준비 중", speaking: "말하는 중", saving: "기억 저장 중",
    error: "연결 확인 필요"
  };
  var ws = null;
  var retryDelay = 500;

  function selectById(id) {
    for (var i = 0; i < chars.length; i++) {
      if (chars[i].id === id) {
        if (i !== currentIndex) selectCharacter(i);
        return true;
      }
    }
    return false;
  }

  function requestCharacter(id) {
    if (demo) return selectById(id);
    if (!connected || !ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify({ type: "set_character", character_id: id }));
    return true;
  }

  function setConnected(on) {
    connected = on;
    el.connection.textContent = demo ? "화면 미리보기" : (on ? "연결됨" : "다시 연결 중");
    el.switcher.querySelectorAll("button").forEach(function (button) {
      button.disabled = !on && !demo;
    });
    if (!on && !demo) {
      stopSpeaking();
      el.statusText.textContent = "음성 프로그램 대기";
      el.notice.textContent = "음성 프로그램에 연결되면 자동으로 시작합니다.";
    }
  }

  function applyState(state) {
    if (!selectById(state.character_id)) return;
    if (state.mode === "speaking") startSpeaking();
    else stopSpeaking();
    el.statusText.textContent = labels[state.mode] || "대기 중";
    el.notice.textContent = state.pending_character_id ? "캐릭터를 전환하고 있습니다…" : (state.notice || "");
    el.switcher.querySelectorAll("button").forEach(function (button, i) {
      button.classList.toggle("pending", chars[i].id === state.pending_character_id);
      button.setAttribute("aria-pressed", String(chars[i].id === state.character_id));
    });
  }

  function connect() {
    if (window.location.protocol === "file:") {
      el.notice.textContent = "음성 연결은 http://127.0.0.1:8766 에서 열어 주세요.";
      return;
    }
    var socket = new WebSocket("ws://" + window.location.host + "/ws");
    ws = socket;
    socket.onmessage = function (event) {
      if (ws !== socket) return;
      var state;
      try { state = JSON.parse(event.data); } catch (_) { return; }
      if (state.type === "state") {
        retryDelay = 500;
        setConnected(true);
        applyState(state);
      } else if (state.type === "error") {
        el.notice.textContent = state.message;
      }
    };
    socket.onerror = function () { socket.close(); };
    socket.onclose = function () {
      if (ws !== socket) return;
      setConnected(false);
      setTimeout(connect, retryDelay);
      retryDelay = Math.min(5000, retryDelay * 2);
    };
  }

  // Commands go through the voice runtime; server snapshots never echo commands.
  window.MindmateUI = {
    selectCharacterById: requestCharacter,
    getState: function () {
      return { mode: mode, characterId: currentChar().id, connected: connected, demo: demo };
    }
  };

  // ── 데모 버튼(임시): 음성 연동 전 말하기 애니메이션 확인용 ──
  function wireDemo() {
    el.demoTalk.addEventListener("click", function () {
      if (mode === "speaking") stopSpeaking();
      else startSpeaking();
    });
  }

  function init() {
    if (!chars.length) {
      el.charName.textContent = "캐릭터 설정 없음";
      el.statusText.textContent = "characters.js 확인";
      return;
    }
    preload();
    buildSwitcher();
    el.demoTalk.hidden = !demo;
    if (demo) wireDemo();
    selectCharacter(0);
    setConnected(false);
    if (demo) el.statusText.textContent = "대기 중";
    else connect();
  }

  init();
})();
