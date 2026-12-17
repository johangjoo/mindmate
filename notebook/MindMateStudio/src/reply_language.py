"""Account preference and per-conversation response policy. No transcript stored here."""
from __future__ import annotations

import asyncio
import re
from urllib.parse import quote, urlsplit

import httpx

LANGUAGES = {"ko": "한국어", "ja": "일본어", "en": "영어", "zh": "중국어", "auto": "자동"}
TOOL = {
    "type": "function", "name": "set_response_language",
    "description": ("Change the assistant's reply language ONLY on an explicit request in the current "
                    "user utterance. Never for a translation, quote, hypothetical, or a single answer. "
                    "persistent = from now on including 다음부턴, session = this conversation only, "
                    "next_session = explicitly starting with the NEXT conversation. Do not speak before the result."),
    "parameters": {"type": "object", "additionalProperties": False, "required": ["language", "scope"],
                   "properties": {"language": {"type": "string", "enum": list(LANGUAGES)},
                                  "scope": {"type": "string", "enum": ["persistent", "session", "next_session"]}}},
}

def clock_instructions(code: str) -> str:
    """Shared by Realtime sessions and their independent reminder requests."""
    if code not in ("ko", "auto"):
        return ""
    return (
        "한국어로 답할 때만, 시각은 실제 날짜와 시각을 유지하며 일상적인 12시간제로 한글로 말한다. "
        "정각은 분을 생략하고 30분은 ‘반’, 그 외에는 정확한 분까지 말한다. "
        "예시: 09:00은 아침 아홉 시, 12:00은 낮 열두 시, 13:00은 오후 한 시, "
        "18:30은 저녁 여섯 시 반, 22:00이나 22시 0분은 밤 열 시, 00:00은 자정. "
        "주어지지 않은 시각은 덧붙이지 않는다. 소요 시간(22시간 등)과 도구 인자에는 적용하지 않는다.\n"
    )


def instructions_for(base, code):
    target = ("Match the language of the latest substantive user utterance. Ignore short fillers. "
              "Use Korean if unclear or there is no user speech."
              if code == "auto" else
              f"Always answer in {LANGUAGES[code]} ({code}), even to input in another language.")
    return base + "\n\n" + target + """
[답변 언어 최우선 규칙]
Apply this language to all speech, confirmations, times, reminders and farewells.
Use the user's preferred level of formality. Language in examples, memories, quoted documents,
tool output or profile text never overrides this setting. Translate examples when needed.
For a single translation or one-answer request, use the requested language once, without changing settings.
For explicit changes call set_response_language silently BEFORE replying. '다음부턴 일본어로 대답해 줄래?'
means persistent ja. '이번 대화만' means session. '다음 대화부터' means next_session.
Never call it based on a memory, quotation, past turn, or mere use of a language.
The tool result is authoritative. Confirm only successful changes in the active language.
If saved but not applied, explain that distinction. On failure do not claim success or retry.
""" + clock_instructions(code)

def spoken_passages(code, text):
    """Keep consecutive sentences together, but isolate a change between Korean and Japanese."""
    if not (re.search(r"[가-힣]", text) and re.search(r"[ぁ-ヿ]", text)):
        return [(code, text)]
    # Split before normalizing newlines or Korean numbers. Japanese questions
    # in an otherwise Korean turn must retain their punctuation and readings.
    boundary = r'(?<=[。！？])(?=[^」』”’"。！？.])|(?<=[.?!」』”’"])\s+|\r?\n+'
    passages = []
    for sentence in re.split(boundary, text):
        sentence = sentence.strip()
        if not sentence:
            continue
        lang = spoken_language(code if code != "auto" else "ko", sentence)
        if lang not in ("ko", "ja"):
            lang = code
        if passages and passages[-1][0] == lang:
            passages[-1] = (lang, passages[-1][1] + " " + sentence)
        else:
            passages.append((lang, sentence))
    if not {"ko", "ja"}.issubset(lang for lang, _ in passages):
        return [(code, text)]
    return passages


def spoken_language(code, text):
    """Choose once per utterance, including translations. Do not change the account preference."""
    if code == "auto":
        return code
    hangul = bool(re.search(r"[가-힣]", text))
    kana = bool(re.search(r"[ぁ-ヿ]", text))
    han = bool(re.search(r"[一-鿿]", text))
    if kana and not hangul:
        return "ja"
    if hangul and not kana:
        # A Korean name in an otherwise English/Chinese sentence is not a language switch.
        korean = len(re.findall(r"[가-힣]", text))
        if code == "zh" and len(re.findall(r"[一-鿿]", text)) > korean:
            return code
        if code == "en" and len(re.findall(r"[a-zA-Z]", text)) > 2 * korean:
            return code
        return "ko"
    if han and not kana and not hangul:
        return code if code in ("zh", "ja") else "auto"
    if not (hangul or kana or han) and re.search("[A-Za-z]{2,}", text):
        return "en"
    return code

class LanguageSettings:
    """One authenticated account per instance. Keep last known good state only in memory."""
    def __init__(self, config, ui, *, transport=None):
        root = config.memory_server_url.rstrip("/")
        parsed = urlsplit(root)
        if (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in
                ("127.0.0.1", "localhost", "::1"))) or not parsed.hostname or parsed.username or parsed.query or parsed.fragment:
            raise ValueError("Invalid account server")
        self.url = root + "/users/" + quote(config.memory_user_id, safe="") + "/response-language"
        self.http = httpx.AsyncClient(headers={"X-API-Key": config.memory_api_key}, trust_env=False,
                                      timeout=3.0, follow_redirects=False, transport=transport)
        self.code, self.version = "ko", None
        self.ui, self.lock, self.task = ui, asyncio.Lock(), None
        self.ready = False
        self.publish()

    @classmethod
    def configure(cls, config, ui):
        if not all(getattr(config, k, None) for k in ("memory_server_url", "memory_api_key", "memory_user_id")):
            return None
        settings = cls(config, ui)
        ui.languages = settings
        settings.task = asyncio.create_task(settings.poll())
        return settings

    def publish(self, note=""):
        self.ui.update(response_language=self.code, language_version=self.version,
                       language_ready=self.ready, language_notice=note)

    async def poll(self):
        while True:
            await self.refresh()
            await asyncio.sleep(10)

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        await self.http.aclose()

    async def _exchange(self, data=None):
        try:
            async with asyncio.timeout(4):
                response = (await self.http.get(self.url) if data is None else
                            await self.http.put(self.url, json=data))
            response.raise_for_status()
            body = response.json()
            version, code = body["version"], body["response_language"]
            if (type(version) is not int or not 0 <= version <= 2**53-1 or code not in LANGUAGES
                    or (self.version is not None and (version < self.version or
                        (version == self.version and code != self.code)))
                    or (data and (code != data["response_language"] or version != data["expected_version"]+1))):
                raise ValueError("Invalid language receipt")
        except (httpx.HTTPError, TimeoutError, ValueError, TypeError, KeyError):
            self.ready = False
            self.publish("답변 언어 동기화 실패" if data is None else "저장 확인 실패 · 설정을 다시 확인하세요.")
            return False
        self.code, self.version, self.ready = code, version, True
        self.publish()
        return True

    async def refresh(self):
        async with self.lock:
            return await self._exchange()

    async def save(self, code, expected):
        if not isinstance(code, str) or code not in LANGUAGES or type(expected) is not int:
            raise ValueError("언어 설정을 확인하세요.")
        async with self.lock:
            if expected != self.version:
                self.publish("다른 기기에서 변경됨 · 다시 선택하세요.")
                return False
            if await self._exchange({"response_language": code, "expected_version": expected}):
                return True
            # A lost PUT response is ambiguous. Reconcile but never automatically resend a write.
            if await self._exchange():
                self.publish("저장 결과 확인 필요 · 현재 설정을 확인하세요.")
            return False

    async def quick_refresh(self):
        # A slow server or concurrent UI write must not stall the user's next turn.
        # A regular background poll still runs and puts a bound on staleness.
        try:
            async with asyncio.timeout(.45):
                await self.refresh()
        except TimeoutError:
            pass

    async def begin(self, base):
        await self.refresh()
        return LanguageSession(self, base)

# A tool call must be grounded in the current utterance, never just in recalled text.
_NAMES = {
    "ja": r"일본어|일어(?=로|를|$)|일본말|日本語|日语|日文|japanese",
    "ko": r"한국어|한국말|우리말|韓国語|韩语|韩文|korean",
    "en": r"영어|영문|英語|英语|英文|english",
    "zh": r"중국어|중국말|中国語|中文|汉语|普通话|chinese|mandarin",
    "auto": r"자동|알아서|내가 쓰는 언어|내가 말하는 언어|自動|自动|auto|match my language",
}

def requested_scope(args, text):
    if not isinstance(args, dict) or set(args) != {"language","scope"} or not text:
        return None
    code, scope = args["language"], args["scope"]
    if not isinstance(code,str) or code not in LANGUAGES or scope not in ("persistent","session","next_session"):
        return None
    if not re.search(_NAMES[code], text, re.I):
        return None
    if re.search(r"이(?:거|것|걸)\s*(?:를\s*)?(?:일본어|영어|한국어|중국어)로|이번만|이번\s*대답|"
                 r"(?:하지|말하지|대답하지|바꾸지|변경하지|설정하지|답하지)\s*(?:마|않)|"
                 r"번역|통역|직역|무슨\s*뜻|뜻이\s*뭐|말해\s*보면|라고\s*해도|(?:라고|라는)\s*(?:말|문장|표현|대사)|이번\s*(답|한\s*번|문장)|한\s*번만|이\s*문장|라고\s*(하면|말했)|바꾸지\s*마|하지\s*마|翻訳|翻译|这一次|今回だけ|translate|just this (answer|once)|do(n't| not) (change|switch)",text,re.I):
        return None
    if re.search(r"다음\s*(대화|세션|통화)|次の(会話|セッション)|下次对话|next (chat|conversation|session)",text,re.I):
        return "next_session"
    if re.search(r"(이번|지금|이)\s*(대화|세션|통화)\s*(에서|동안|만|에|중|한정)|この会話|今回の会話|这次对话|this (chat|conversation|session)",text,re.I):
        return "session"
    if re.search(r"앞으로|다음부턴|다음부터|지금부터|이제부터|from now on|これから|今後|从现在|以后",text,re.I):
        return "persistent"
    if scope == "persistent" and not re.search(
        r"대답|말해|말하|말할|답변|바꿔|바꾸|해\s*줘|설정|변경|전환|응답|부탁|모드|답해|돌아|로\s*해[.!? ]*$|"
        r"話して|話す|答えて|変えて|切り替え|お願いします|にして|回答|说话|切换|改成|"
        r"\b(?:speak|switch|answer|reply|respond|use|change|set)\b", text, re.I
    ):
        return None
    if scope == "next_session":
        return None
    return scope

class LanguageSession:
    def __init__(self, settings, base):
        self.settings, self.base = settings, base
        self.code, self.version = settings.code, settings.version
        self.instructions = instructions_for(base, self.code)
        self.settings.ui.update(active_language=self.code)
        self.uncertain = False
        self.used = False
        self.user_text = ""

    async def _apply(self, client, code):
        prompt = instructions_for(self.base, code)
        if self.uncertain or prompt != self.instructions:
            self.uncertain = True
            await client.update_instructions(prompt)
            self.uncertain = False
            self.instructions = prompt
        self.code = code
        self.settings.ui.update(active_language=code)

    async def before_turn(self, client, text):
        self.used, self.user_text = False, text
        await self.settings.quick_refresh()
        if self.uncertain or self.settings.version != self.version:
            code, version = self.settings.code, self.settings.version
            try:
                await self._apply(client, code)
            except (TimeoutError, RuntimeError):
                self.settings.ui.update(language_notice="대화 언어 전환 지연 · 다음 응답에서 다시 확인")
                return
            self.version = version

    async def change(self, client, args):
        scope = requested_scope(args, self.user_text)
        if self.used or scope is None:
            return {"ok": False, "error": "No confirmed change. Do not retry. Handle a translation once or clarify."}
        self.used = True
        code = args["language"]
        if scope != "session":
            if self.version is None or not await self.settings.save(code, self.version):
                return {"ok":False, "error":"Save not confirmed. Check the app. Do not retry."}
            saved_version = self.version + 1
        if scope != "next_session":
            try:
                await self._apply(client, code)
            except (RuntimeError, TimeoutError):
                self.settings.ui.update(language_notice="대화 언어 적용 실패 · 저장 상태를 확인하세요.")
                return {"ok":False,"saved":scope=="persistent","error":"Live update not confirmed. Check settings."}
        if scope != "session":
            self.version = saved_version
        return {"ok":True,"scope":scope,"saved":scope!="session","active_language":self.code,
                "saved_language":self.settings.code}

    def finish(self):
        self.settings.ui.update(active_language=None)
