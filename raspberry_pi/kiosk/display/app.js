/* Mindmate 터치 디스플레이 앱 — 스프라이트 상태전환 + 캐릭터 전환
 *
 * 상태 모델:
 *   mode : "idle" | "speaking"   (지금은 데모 버튼, 나중에 음성 클라이언트가 제어)
 *   현재 캐릭터는 window.CHARACTERS.characters[currentIndex]
 *
 * 스프라이트 전환:
 *   idle    → 평소엔 idle, 2~5초마다 잠깐 blink 로 깜빡임
 *   speaking→ talk 프레임(talk1/talk2)을 번갈아 교체해 입 움직임
 *
 * 나중에 음성 클라이언트(WebSocket) 연동은 맨 아래 window.MindmateUI 만 호출하면 됨.
 */
(function () {
  "use strict";

  var chars = (window.CHARACTERS && window.CHARACTERS.characters) || [];
  var el = {
    sprite: document.getElementById("sprite"),
    charName: document.getElementById("charName"),
    statusText: document.getElementById("statusText"),
    switcher: document.getElementById("switcher"),
    demoTalk: document.getElementById("demoTalk"),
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

    // 활성 캐릭터를 백엔드에 통지 (연결 직전까지 stub — 실제 서버 호출은 아직 안 함)
    Backend.setActiveCharacter(ch.id);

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
        selectCharacter(i);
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

  // ── 백엔드 연동 (연결 직전까지만: 실제 서버/음성 클라이언트 호출은 아직 안 함) ──
  // 캐릭터를 바꾸면 음성 클라이언트/메모리 서버에 "지금 활성 캐릭터"를 알려야 한다.
  // 실제 연결 시 아래 TODO 두 곳만 채우면 끝난다. character_id 는 서버와 동일(study/cooking).
  var Backend = {
    voiceClientWsUrl: "ws://127.0.0.1:8765", // 음성 클라이언트(같은 Pi)가 띄울 로컬 WS (예정)
    userId: null,                             // TODO(연결): .env/설정에서 주입 (MINDMATE_USER_ID)
    ws: null,                                 // TODO(연결): new WebSocket(voiceClientWsUrl)
    activeCharacterId: null,

    // 활성 캐릭터를 백엔드에 통지 (지금은 stub — 상태만 저장하고 로그)
    setActiveCharacter: function (characterId) {
      this.activeCharacterId = characterId;
      // TODO(연결): 음성 클라이언트에 전송 → 다음 Realtime 세션이 이 캐릭터로 열림
      //   if (this.ws && this.ws.readyState === 1) {
      //     this.ws.send(JSON.stringify({ type: "set_character", character_id: characterId }));
      //   }
      // 음성 클라이언트는 이 값으로 서버 memory-pack 요청:
      //   GET /users/{userId}/characters/{characterId}/memory-pack
      console.log("[backend stub] active character =", characterId, "(서버 미연결)");
    }
  };

  // ── 공개 API: 나중에 음성 클라이언트(WebSocket)가 호출 ──
  // 예) 서버에서 {type:"state", mode:"speaking"} 수신 → MindmateUI.setSpeaking(true)
  window.MindmateUI = {
    setSpeaking: function (on) {
      if (on) startSpeaking();
      else stopSpeaking();
    },
    setStatus: function (text) {
      el.statusText.textContent = text;
    },
    selectCharacterById: function (id) {
      for (var i = 0; i < chars.length; i++) {
        if (chars[i].id === id) {
          selectCharacter(i);
          return true;
        }
      }
      return false;
    },
    getState: function () {
      return { mode: mode, characterId: currentChar() ? currentChar().id : null };
    },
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
    wireDemo();
    selectCharacter(0);
  }

  init();
})();
