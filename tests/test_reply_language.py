"""No microphones, user accounts, external requests, or paid models."""
import asyncio
from dataclasses import replace
import json
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_farewell_session import FakeClient, FakeAudio, until
from test_voice_output_modes import make_options, FakeSocket
from console_session import run_console_session
from realtime_client import RealtimeClient
from reply_language import LanguageSettings, LANGUAGES, requested_scope, spoken_language, TOOL
from spoken_response import prepare_spoken_tts_text, add_spoken_tts_instructions
from session_prompt import build_instructions
from proactive.opener import ReminderOpener
from ui_bridge import KioskBridge


def change(code="ja", scope="persistent"):
    return {"language":code,"scope":scope}


class Socket(FakeSocket):
    def __init__(self):
        super().__init__()
        self.inbound = asyncio.Queue()
    async def __aiter__(self):
        while (data := await self.inbound.get()) is not None:
            yield json.dumps(data)


class ReplyLanguageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ui = KioskBridge()
        self.ui.pi_mode = True
        self.state = dict(response_language="ko", version=0)
        self.calls = []
        self.client = SimpleNamespace(update_instructions=AsyncMock())
        self.config = SimpleNamespace(memory_server_url="https://server.invalid",
            memory_user_id="test",memory_api_key="fake")
        self.settings = LanguageSettings(self.config,self.ui,transport=httpx.MockTransport(self.serve))
        self.ui.languages = self.settings
        self.failure = None
        self.session = await self.settings.begin("memory stays here")

    async def asyncTearDown(self):
        await self.settings.close()

    def serve(self,request):
        self.assertEqual(request.url.path,"/users/test/response-language")
        self.assertEqual(request.headers["X-API-Key"],"fake")
        self.calls.append(request.method)
        if self.failure:
            return self.failure(request)
        if request.method == "PUT":
            obj = json.loads(request.content)
            self.assertEqual(set(obj),{"response_language","expected_version"})
            if obj["expected_version"] != self.state["version"]:
                return httpx.Response(409)
            self.state.update(response_language=obj["response_language"],version=self.state["version"]+1)
        return httpx.Response(200,json=self.state)

    async def speak(self,text,args=None):
        await self.session.before_turn(self.client,text)
        return await self.session.change(self.client,args or change())

    async def test_persistent(self):
        res = await self.speak("다음부턴 일본어로 대답해 줄래?",change(scope="next_session"))
        self.assertTrue(res["saved"])
        self.assertEqual((self.session.code,self.state["response_language"]),("ja","ja"))
        self.assertIn("memory stays here",self.client.update_instructions.await_args.args[0])
        self.assertIn("(ja)",self.session.instructions)
        self.assertFalse((await self.session.change(self.client,change()))["ok"])
        self.session.finish()
        self.assertIsNone(self.ui.state["active_language"])
        self.assertEqual((await self.settings.begin("new")).code,"ja")
        self.assertEqual(self.calls.count("PUT"),1)

    async def test_before_turn_timeout_and_recovery(self):
        async def delay():
            await asyncio.sleep(3)
        with patch.object(self.settings,"refresh",side_effect=delay):
            await asyncio.wait_for(self.session.before_turn(self.client,"안녕"),.9)
        self.state.update(response_language="ja",version=1)
        self.client.update_instructions.side_effect=[TimeoutError(),None]
        await self.session.before_turn(self.client,"대답해")
        self.assertEqual(self.session.code,"ko")
        await self.session.before_turn(self.client,"다시")
        self.assertEqual(self.session.code,"ja")
        self.assertEqual(self.client.update_instructions.await_count,2)

    async def test_scope_and_names(self):
        for command in ("이번 대화 동안만 일본어로 해 줘","지금부터 이번 대화 동안만 일본어로 해줘"):
            self.assertEqual(requested_scope(change(),command),"session")
        self.assertEqual(spoken_language("en","Meet 민수 at 3 PM."),"en")
        self.assertEqual(spoken_language("zh","明天和홍길동见面。"),"zh")
        self.assertIsNone(requested_scope(change(),"이거 일본어로 말해봐"))

    async def test_one_chat_and_external_override(self):
        res = await self.speak("이번 대화만 일본어로 부탁해")
        self.assertFalse(res["saved"])
        self.assertNotIn("PUT",self.calls)
        await self.session.before_turn(self.client,"한국어 질문이어도 유지")
        self.assertEqual(self.session.code,"ja")
        self.state.update(response_language="en",version=1)
        await self.session.before_turn(self.client,"언어 변경")
        self.assertEqual(self.session.code,"en")
        self.assertEqual(self.ui.state["response_language"],"en")

    async def test_next_chat_keeps_current(self):
        res = await self.speak("다음 대화부터 일본어로 해줘")
        await self.session.before_turn(self.client,"하나 더")
        self.assertEqual((res["scope"],self.session.code),("next_session","ko"))
        self.client.update_instructions.assert_not_awaited()
        self.assertEqual((await self.settings.begin("new")).code,"ja")

    async def test_translations_quotes_and_bad_tools_never_persist(self):
        for text in ("일본어로 이 문장 번역해 줘", "일본어로 한 번만 말해봐", "일본어로 대답해 달라고 하면 어떻게 돼?",
                     "일본어 공부 중이야", "한국어로 바꿔 줘", "오늘은 안녕", "일본어로 바꾸지 마"):
            self.assertFalse((await self.speak(text))["ok"],text)
        for args in (None,True,[],change("invalid"),change(scope=True),dict(change(),user_id="other")):
            self.assertIsNone(requested_scope(args,"다음부턴 일본어로"))
        self.assertNotIn("PUT",self.calls)

    async def test_unsupported_receipts_offline_no_redirect(self):
        for status,data in ((200,{"response_language":"ja","version":False}),(200,{"version":1}),
                            (200,{"version":1,"response_language":"xx"}),(302,{}),(503,{})):
            self.failure=lambda req:httpx.Response(status,json=data,headers={"Location":"https://other.invalid"})
            self.assertFalse(await self.settings.refresh())
            self.assertEqual(self.settings.code,"ko")
            self.assertFalse(self.ui.state["language_ready"])

    async def test_stale_voice_change_does_not_overwrite_mobile(self):
        await self.session.before_turn(self.client,"앞으로 일본어로")
        self.state.update(response_language="zh",version=1)
        res=await self.session.change(self.client,change())
        self.assertFalse(res["ok"])
        self.assertEqual(self.calls.count("PUT"),1)
        self.assertEqual(self.settings.code,"zh")
        await self.session.before_turn(self.client,"좋아")
        self.assertEqual(self.session.code,"zh")

    async def test_dialog_not_saved_if_put_receipt_uncertain(self):
        self.failure=lambda req:httpx.Response(502)
        res=await self.speak("다음부터 일본어로 대답해")
        self.assertFalse(res["ok"])
        self.client.update_instructions.assert_not_awaited()
        self.assertEqual(self.calls.count("PUT"),1)

    async def test_ack_failure_reports_separate_saved_state(self):
        self.client.update_instructions.side_effect=TimeoutError
        res=await self.speak("일본어로 대답해")
        self.assertTrue(res["saved"])
        self.assertFalse(res["ok"])
        self.assertEqual(self.session.code,"ko")
        self.assertEqual(self.settings.code,"ja")

    async def test_pi_control_checks_version_and_waits_for_new_turn(self):
        self.ui.update(mode="speaking")
        cmd=dict(type="set_response_language",language="ja",version=0)
        self.assertTrue(await self.ui._pi_command(cmd))
        self.assertEqual(self.session.code,"ko")
        await self.ui._pi_command(dict(cmd,language="en"))
        self.assertEqual(self.calls.count("PUT"),1)
        await self.session.before_turn(self.client,"다음 응답")
        self.assertEqual(self.session.code,"ja")
        for key,value in (("version",False),("language",[]),("language","fr")):
            with self.assertRaises(ValueError):
                await self.ui._pi_command({**cmd,key:value})

    async def test_auto_and_target_scripts(self):
        self.assertEqual((await self.speak("답변 언어를 자동으로 설정해",change("auto")))["active_language"],"auto")
        self.assertEqual(spoken_language("ko","こんにちは。"),"ja")
        self.assertEqual(spoken_language("ja","안녕하세요"),"ko")
        self.assertEqual(spoken_language("ko","Hi, there!"),"en")
        self.assertEqual(spoken_language("zh","今天下午"),"zh")
        self.assertEqual(prepare_spoken_tts_text("午後3時に会いましょう。","ja"),"午後3時に会いましょう。")
        self.assertIn("2026/12/10", prepare_spoken_tts_text("2026/12/10","en"))
        for context in (None, {"user":{"robot_name":"a"},"text":"personal"}):
            prompt=add_spoken_tts_instructions(build_instructions(context)[0])
            self.assertNotIn("항상 한국어",prompt)

    async def test_realtime_clock_instructions_follow_current_reply_language(self):
        for code in LANGUAGES:
            self.state.update(response_language=code, version=self.state["version"] + 1)
            await self.session.before_turn(self.client, "일정 알려 줘")
            self.assertEqual(self.session.code, code)
            prompt = self.session.instructions
            self.assertIn("memory stays here", prompt)
            for example in ("밤 열 시", "오후 한 시", "저녁 여섯 시 반", "자정", "낮 열두 시", "22시간"):
                self.assertEqual(prompt.count(example), int(code in ("ko", "auto")))

    async def test_reminder_clock_rule_preserves_input_and_fallback(self):
        task = dict(title="보고서 제출", due_time="22:00", due_date="2026-12-15", kind="reminder")
        fallback = "오늘 22시 0분까지 보고서 제출했어?"
        for code in LANGUAGES:
            for native in (True, False):
                client = SimpleNamespace(send_event=AsyncMock())
                opener = ReminderOpener(client, code)
                generate = opener.generate_audio if native else opener.generate
                if not native and code in ("ko", "auto"):
                    self.assertEqual(await generate(task, fallback, timeout=.001), fallback)
                else:
                    with self.assertRaises(RuntimeError):
                        await generate(task, fallback, timeout=.001)
                response = client.send_event.await_args.args[0]["response"]
                rules, payload = response["instructions"].rsplit("\n", 1)
                self.assertEqual(rules.count("밤 열 시"), int(code in ("ko", "auto")))
                self.assertEqual(json.loads(payload)["task"]["due_time"], "22:00")
                self.assertEqual(json.loads(payload)["fallback"], fallback)
                self.assertEqual(response["output_modalities"], ["audio" if native else "text"])

    async def test_realtime_reader_waits_for_matching_ack(self):
        socket=Socket()
        client=RealtimeClient(replace(make_options("audio"),language="", tools=(TOOL,)))
        with patch("realtime_client.websockets.connect",new=AsyncMock(return_value=socket)):
            await client.connect()
        init=socket.events[0]["session"]
        self.assertNotIn("language",init["audio"]["input"]["transcription"])
        self.assertEqual(init["tools"][0]["name"],"set_response_language")
        async def handle(event):
            if event["type"]=="trigger":
                await client.update_instructions("ja-instructions")
                await client.create_response()
        pump=asyncio.create_task(client.receive_forever(handle))
        try:
            await socket.inbound.put(dict(type="trigger"))
            await until(lambda:len(socket.events)==2)
            for value in ("stale","ja-instructions"):
                await socket.inbound.put(dict(type="session.updated",session=dict(instructions=value)))
                await asyncio.sleep(.01)
                if value=="stale":
                    self.assertEqual(len(socket.events),2)
            await until(lambda:len(socket.events)==3)
            self.assertEqual(socket.events[-1]["type"],"response.create")
            self.assertEqual(set(socket.events[1]["session"]),{"type","instructions"})
            await socket.inbound.put(None)
            await asyncio.wait_for(pump,1)
        finally:
            pump.cancel()
            await asyncio.gather(pump,return_exceptions=True)
            await client.close()

    async def test_opener_never_falls_back_to_korean_in_foreign_mode(self):
        for code in LANGUAGES:
            c=SimpleNamespace(send_event=AsyncMock())
            opener=ReminderOpener(c,code)
            if code in ("ko","auto"):
                self.assertEqual(await opener.generate({},"기본",timeout=.001),"기본")
            else:
                with self.assertRaises(RuntimeError):
                    await opener.generate({},"기본",timeout=.001)
                self.assertIn(LANGUAGES[code],c.send_event.await_args.args[0]["response"]["instructions"])

    async def test_console_function_to_japanese_and_raw_history(self):
        client,audio = FakeClient(),FakeAudio()
        client.update_instructions=AsyncMock()
        control=asyncio.Queue()
        commands=[]
        class Voice:
            def with_response_language(self,code):
                commands.append(code)
                return self
            async def stream_pcm(self,text,**kw):
                commands.append(text)
                yield b"00"
        async def send(event,**data):
            await client.events.put(dict(type=event,**data))
            await asyncio.wait_for(client.events.join(),2)
        with patch("console_session.poll_console_command",return_value=None):
            task=asyncio.create_task(run_console_session(client,audio,60,False,tts_client=Voice(),
                                    language_session=self.session,session_control=control))
            try:
                await until(lambda:client.connect.await_count==1)
                user="다음부턴 일본어 대답해줄래?"
                await send("conversation.item.input_audio_transcription.completed",transcript=user)
                await send("response.created",response={"id":"tool"})
                fc=dict(type="function_call",call_id="id1",name=TOOL["name"],arguments=json.dumps(change()))
                await send("response.done",response=dict(id="tool",status="completed",output=[fc]))
                self.assertEqual(client.create_response.await_count,2)
                self.assertEqual(json.loads(client.send_event.await_args.args[0]["item"]["output"])["active_language"],"ja")
                await send("response.created",response=dict(id="answer"))
                await send("response.output_text.done",text="はい、3時です。")
                await send("response.done",response=dict(id="answer",status="completed",output=[]))
                await until(lambda:len(commands)==2)
                self.assertEqual(commands,["ja","はい、3時です。"])
                await control.put("sleep")
                result=await asyncio.wait_for(task,2)
                self.assertEqual([t["text"] for t in result[1]],[user,commands[1]])
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
