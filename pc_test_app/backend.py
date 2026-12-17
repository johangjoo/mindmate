"""PC-only test controller. Never opens hardware or paid services at app startup."""
from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
import queue
import os
import sys
import time
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / 'src') not in sys.path:
    sys.path.insert(0, str(ROOT / 'src'))

from ui_bridge import KioskBridge
from pc_test_app.scene_trial import SceneTrial
from pc_test_app.save_status import empty_status, memory_receipt, task_receipt, task_status_receipt


class SimulatedGesture:
    """The same timestamped STOP interface as GestureInput, without a camera."""
    def __init__(self):
        self.events = queue.Queue(maxsize=1)
        self.error = None

    def start(self):
        pass

    def close(self):
        self.clear()

    def clear(self):
        while not self.events.empty():
            self.events.get_nowait()

    def press(self):
        self.clear()
        self.events.put_nowait(time.monotonic())

    def display_state(self):
        return 'ready'

    def take_stop(self, *, not_before=0):
        try:
            at = self.events.get_nowait()
        except queue.Empty:
            return False
        return at >= not_before and 0 <= time.monotonic()-at <= .5


class LabBridge(KioskBridge):
    def __init__(self, desk):
        super().__init__('study')
        self.desk = desk
        self.state['mode'] = 'idle'

    def update(self, **changes):
        previous = self.state.get('mode')
        old_proactive = self.state.get('proactive')
        old_text = self.state.get('proactive_text')
        super().update(**changes)
        if changes.get('proactive') and changes['proactive'] != old_proactive:
            self.desk.record('알림',changes['proactive'])
        if changes.get('proactive_text') and changes['proactive_text'] != old_text:
            self.desk.serial += 1
            self.desk.transcripts.append(dict(id=self.desk.serial,role='assistant',
                text=changes['proactive_text'],interrupted=False))
            self.desk.record('알림','먼저 말 걸기 재생 완료 · 답변 듣기')
        current = self.state.get('mode')
        if current != previous:
            labels = {'idle':'대기', 'connecting':'연결 준비', 'listening':'듣는 중',
                      'thinking':'답변 준비', 'speaking':'말하는 중', 'saving':'대화 저장·처리', 'error':'오류'}
            self.desk.record('상태',labels.get(current,current))


class Desk:
    def __init__(self, *, session_runner=None):
        self.logs = deque(maxlen=100)
        self.transcripts = deque(maxlen=40)
        self.metrics = {}
        self.serial = 0
        self.ui = LabBridge(self)
        self.gesture = SimulatedGesture()
        self.camera_source = 'simulated'
        self.camera_index = 0
        self.camera_changing = False
        self.scene_trial = SceneTrial(self)
        self.present = False
        self.scene = 'rest'
        self.output = 'cosyvoice_tts'
        self.save_raw = False
        self._session_save_enabled = None
        self.conversation_save = empty_status()
        self.input_device = None
        self.output_device = None
        self.devices = []
        self.devices_loaded = False
        self.device_error = ''
        self.account_status = '확인 전'
        self.tts_status = '확인 전'
        self.config_ready = False
        self.config_error = ''
        self.session_task = None
        self.check_task = None
        self.control = asyncio.Queue(maxsize=1)
        self.stopping = False
        self.audio = None
        self._session_runner = session_runner
        self.stop_requested = None
        self.response_requested = None
        self.first_audio_seen = False
        self.session_started = None
        self._config = None
        self.languages = None
        self.viewers = 0
        self.reminders = None
        self.notification = None
        self.record('앱','PC 테스트 준비 · 센서 입력은 모의, 대화는 실제')

    def configure(self):
        try:
            from config import load_config, load_assistant_profile
            c = load_config()
            if not c.memory_user_id.strip():
                raise ValueError('account required')
            # This test app uses the account relay even on hosts whose console
            # still points directly to a local, non-personalized voice server.
            endpoint = (c.memory_server_url.rstrip('/') + '/users/' +
                        quote(c.memory_user_id, safe='') + '/inference/tts')
            self._config = replace(c, profile_name='pc', tts_server_url=endpoint, tts_model='qwen-1.7b',
                profile=load_assistant_profile(ROOT/'settings/assistant_profile.pc.json'))
            # With no explicit app override, follow the account's voice.
            self.output = c.output_mode if os.getenv('MINDMATE_OUTPUT_MODE', '').strip() else 'cosyvoice_tts'
            self.config_ready = bool(c.memory_api_key and c.memory_server_url)
            if not self.config_ready:
                self.config_error = '기존 계정의 서버 주소·키 설정을 확인해 주세요.'
        except Exception:
            self.config_ready = False
            self.config_error = '로컬 .env의 계정과 음성 설정을 확인해 주세요.'

    def start_reminders(self):
        if self.config_ready and self.reminders is None:
            from pc_test_app.reminders import configured
            from reply_language import LanguageSettings
            self.languages = LanguageSettings.configure(self._config, self.ui)
            self.reminders = configured(self)
            self.reminders.start()

    def start_session(self, notification=None):
        if self.camera_changing or self.active:
            raise ValueError('카메라 전환 또는 대화 종료를 기다려 주세요.')
        self.scene_trial.reset()
        self.notification = notification
        self.gesture.clear()
        if self.camera_source == 'real':
            self.gesture.set_hand_enabled(True)
        self.control = asyncio.Queue(maxsize=1)
        self.stopping = False
        self.metrics = {}
        self.transcripts.clear()
        self.session_started = time.monotonic()
        self._session_save_enabled = self.save_raw
        self.conversation_save = empty_status('waiting' if self.save_raw else 'off')
        self.ui.update(mode='connecting',notice='',proactive_text='')
        self.session_task = asyncio.create_task(self._session())
        self.session_task.add_done_callback(self._session_done)

    @property
    def active(self):
        return self.session_task is not None and not self.session_task.done()

    def record(self, kind, message):
        self.serial += 1
        self.logs.append(dict(id=self.serial,at=datetime.now(timezone.utc).isoformat(),kind=kind,message=message))

    def metric(self, name, started):
        self.metrics[name] = round((time.monotonic()-started)*1000)

    def snapshot(self):
        active = self.active
        available = self.present and self.scene == 'rest' and not active
        reason = ('대화 중 · 상황 판단 보류' if active else 'PIR 없음 · 보류' if not self.present
                  else '공부 중 · 보류' if self.scene == 'study' else '센서 조건 통과 · Task 연결 대기')
        return dict(type='state',account=getattr(self._config, 'memory_user_id', ''),config_ready=self.config_ready,
            config_error=self.config_error,mode=self.ui.state['mode'],active=active,stopping=self.stopping,
            camera_mode='hand' if active else 'scene',pir=self.present,scene=self.scene,
            camera_source=self.camera_source,camera_index=self.camera_index,
            scene_trial=self.scene_trial.snapshot(),
            camera_changing=self.camera_changing,camera_preview=self.preview_frame() is not None,
            camera_error='카메라 연결 또는 감지 환경 확인 필요' if self.camera_source=='real' and self.gesture.error else '',
            gesture_state=self.gesture.display_state() if self.camera_source=='real' and active else 'off',
            sensor_pass=available,decision=self.reminders.decision if self.reminders else reason,notice=self.ui.state['notice'],
            task_status='connected' if self.reminders else 'deferred',
            reminder_enabled=self.reminders.enabled if self.reminders else False,
            tasks=self.reminders.tasks if self.reminders else [],
            deliveries=self.reminders.deliveries if self.reminders else [],
            server_time=self.reminders.now().isoformat() if self.reminders and self.reminders.server_at else None,
            output=self.output,save_raw=self.save_raw,
            **{k:self.ui.state.get(k) for k in ("response_language","active_language","language_version","language_ready","language_notice")},
            conversation_save=dict(self.conversation_save),
            character=self.ui.character_id,input_device=self.input_device,output_device=self.output_device,
            devices=self.devices,device_error=self.device_error,devices_loaded=self.devices_loaded,
            account_status=self.account_status,tts_status=self.tts_status,
            checking=self.check_task is not None and not self.check_task.done(),
            metrics=dict(self.metrics),logs=list(self.logs),transcripts=list(self.transcripts),
            session_elapsed_s=round(time.monotonic()-self.session_started) if active and self.session_started else 0)

    async def command(self, message):
        if not isinstance(message,dict):
            raise ValueError('잘못된 명령이에요.')
        kind = message.get('type')
        if kind == 'set_response_language':
            if not self.languages:
                raise ValueError('언어 설정 연결 필요')
            await self.languages.save(message.get('language'), message.get('version'))
            return
        if kind == 'camera':
            await self.set_camera_source(message.get('source'), message.get('index',0))
        elif kind == 'scene_trial':
            self.scene_trial.start()
        elif kind == 'scene_cancel':
            self.scene_trial.reset()
        elif kind == 'pir' and type(message.get('present')) is bool:
            self.present = message['present']
            self.ui.update(pir='motion' if self.present else 'clear')
            self.record('PIR', '있음 (모의)' if self.present else '없음 (모의)')
        elif kind == 'scene' and message.get('scene') in ('rest','study'):
            if self.active:
                raise ValueError('대화 중에는 손바닥 모드예요. 대화를 종료하면 상황을 선택할 수 있어요.')
            self.scene = message['scene']
            self.record('상황','노는 중 (모의)' if self.scene == 'rest' else '공부 중 (모의)')
        elif kind == 'stop':
            if not self.active or self.stopping or self.ui.state['mode'] not in ('listening','thinking','speaking'):
                raise ValueError('대화가 연결된 뒤 사용할 수 있어요.')
            self.stop_requested = time.monotonic()
            self.gesture.press()
            self.record('STOP','손바닥 신호 전달 · 세션 유지')
            if self.ui.state['mode'] in ('thinking','speaking'):
                for turn in reversed(self.transcripts):
                    if turn['role']=='assistant':
                        turn['interrupted'] = True
                        break
        elif kind == 'start':
            if self.active:
                raise ValueError('이미 대화 중이에요.')
            if not self.config_ready and self._session_runner is None:
                raise ValueError(self.config_error or '설정을 확인해 주세요.')
            self.start_session()
        elif kind == 'reminders' and type(message.get('enabled')) is bool and self.reminders:
            self.reminders.enabled = message['enabled']
            self.record('알림','자동 알림 켜짐' if message['enabled'] else '자동 알림 꺼짐')
        elif kind == 'end':
            await self.end()
        elif kind == 'options':
            if self.active or (self.check_task and not self.check_task.done()):
                raise ValueError('대화와 연결 확인을 마친 뒤 설정을 바꿔 주세요.')
            output = message.get('output',self.output)
            char = message.get('character',self.ui.character_id)
            save = message.get('save_raw',self.save_raw)
            if output not in ('cosyvoice_tts','realtime_audio') or char not in ('study','cooking') or type(save) is not bool:
                raise ValueError('지원하지 않는 설정이에요.')
            selected = {}
            for field,channel in [('input_device','input'),('output_device','output')]:
                value = message.get(field,getattr(self,field))
                if value is not None and (type(value) is not int or not any(d['id']==value and d[channel] for d in self.devices)):
                    raise ValueError('장치 목록을 새로 확인해 주세요.')
                selected[field] = value
            self.output,self.save_raw = output,save
            self.input_device,self.output_device = selected['input_device'],selected['output_device']
            self.ui.activate_character(char)
            self.record('설정','출력·장치·캐릭터 설정 반영')
        elif kind == 'check':
            if self.active:
                raise ValueError('대화 종료 후 확인해 주세요.')
            if self.check_task is None or self.check_task.done():
                self.check_task = asyncio.create_task(self.check())
        elif kind == 'clear_logs':
            self.logs.clear()
        else:
            raise ValueError('지원하지 않는 명령이에요.')

    async def end(self):
        if not self.active or self.stopping:
            return
        self.stopping = True
        self.record('대화','대화 종료 요청')
        if self.ui.state['mode'] == 'connecting':
            self.session_task.cancel()
        elif self.ui.state['mode'] != 'saving':
            self.control.put_nowait('sleep')
            if self.audio is not None:
                self.audio.clear_output_audio()

    def _session_done(self, task):
        # Cancellation can happen before _session gets its first event-loop turn.
        if task is self.session_task:
            if self.camera_source == 'real':
                self.gesture.set_hand_enabled(False)
            self.stopping = False
            self.ui.update(mode='idle')

    async def check(self):
        self.device_error = ''
        try:
            import sounddevice as sd
            rows = await asyncio.to_thread(sd.query_devices)
            self.devices = [dict(id=i,name=r['name'],input=r['max_input_channels']>0,
                                 output=r['max_output_channels']>0) for i,r in enumerate(rows)
                            if r['max_input_channels'] or r['max_output_channels']]
            self.devices_loaded = True
        except Exception:
            self.device_error = '오디오 장치를 읽지 못했어요.'
        if self._config is None:
            return
        started = time.monotonic()
        self.account_status = '확인 중'
        try:
            self.account_status = '인증 확인' if await self.memory().verify() else '인증 실패'
        except Exception:
            self.account_status = '연결 실패'
        self.metric('account_ms',started)
        self.tts_status = '확인 중'
        try:
            await self._select_output()
        except Exception:
            self.tts_status = '연결 안 됨'
        self.record('연결',f'계정 {self.account_status} · 서버 TTS {self.tts_status}')

    def memory(self):
        from memory_server_client import MemoryServerClient
        c = self._config
        return MemoryServerClient(c.memory_server_url,c.memory_user_id,c.memory_api_key,
                                  self.ui.character_id,timeout_seconds=10)

    async def _select_output(self):
        if self.output == 'realtime_audio':
            self.tts_status = 'Realtime 기본 음성'
            return self._config.profile.voice, None
        from tts_client import CosyVoiceTTSClient
        client = CosyVoiceTTSClient.from_config(self._config, timeout_seconds=90)
        selected = await client.with_account_voice()
        if isinstance(selected, str):
            self.tts_status = 'Realtime · ' + selected
            return selected, None
        await selected.verify()
        self.tts_status = 'Qwen3-TTS 1.7B 준비됨'
        return self._config.profile.voice, ObservedTTS(selected, self)

    async def _session(self):
        from memory_server_client import MemoryContextUnavailable
        try:
            if self._session_runner:
                await self._session_runner(self)
            else:
                await self._real_session()
        except asyncio.CancelledError:
            self.record('대화','대화 연결/실행 취소')
            raise
        except MemoryContextUnavailable as exc:
            self.ui.update(notice=str(exc))
            self.record('오류', '기억 준비 실패 · 대화 시작 보류')
        except Exception as exc:
            self.ui.update(notice='대화를 연결하지 못했어요. 계정·음성 서버·오디오 장치를 확인해 주세요.')
            self.record('오류',f'대화 실패 ({type(exc).__name__})')
        finally:
            self.notification = None
            self.audio = None
            self.gesture.clear()
            if self.camera_source == 'real':
                self.gesture.set_hand_enabled(False)
            self.stopping = False
            self.stop_requested = None
            self._session_save_enabled = None
            self.ui.update(mode='idle')

    async def _real_session(self):
        from document_search import tools_for_scope, with_document_rules
        from realtime_client import RealtimeClientOptions
        from console_session import run_console_session
        from session_prompt import build_instructions
        from reply_language import TOOL as LANGUAGE_TOOL, instructions_for
        from spoken_response import add_spoken_tts_instructions
        from tools import TOOL_DEFINITIONS, set_memory_server_config, set_default_location
        c = self._config
        save_enabled = self.save_raw if self._session_save_enabled is None else self._session_save_enabled
        p = c.profile
        memory = self.memory()
        if not await memory.verify():
            self.account_status = '인증 실패'
            raise RuntimeError('account verification failed')
        self.account_status = '인증 확인'
        voice, tts = await self._select_output()
        started = time.monotonic()
        from memory_server_client import MemoryContextUnavailable
        try:
            context = await memory.get_memory_pack()
        except MemoryContextUnavailable:
            raise
        except Exception:
            context = None
            self.ui.update(notice='기억을 가져오지 못해 기본 대화로 시작해요.')
        self.metric('memory_ms',started)
        document_scope = ((context or {}).get("user") or {}).get("document_search")
        instructions,location = build_instructions(context,fallback_instructions=p.instructions)
        if tts:
            instructions = add_spoken_tts_instructions(instructions)
        instructions = with_document_rules(instructions, document_scope)
        session_tools = tools_for_scope(TOOL_DEFINITIONS, document_scope)
        languages = self.languages
        language_session = await languages.begin(instructions) if languages else None
        instructions = language_session.instructions if language_session else instructions_for(instructions,"ko")
        set_memory_server_config(base_url=c.memory_server_url,user_id=c.memory_user_id,
                                 api_key=c.memory_api_key,character_id=self.ui.character_id)
        if location:
            set_default_location(location)
        barge_in = (p.aec_enabled and p.barge_in_enabled) or (tts is not None and c.tts_barge_in_enabled)
        client = ObservedClient(RealtimeClientOptions(api_key=c.api_key,model=c.model,voice=voice,
            language="",transcription_prompt="",instructions=instructions,
            barge_in_enabled=bool(barge_in),vad_threshold=p.vad_threshold,
            vad_prefix_padding_ms=p.vad_prefix_padding_ms,vad_silence_duration_ms=p.vad_silence_duration_ms,
            transcribe_model=c.transcribe_model,reasoning_effort=c.reasoning_effort,
            tools=session_tools+((LANGUAGE_TOOL,) if language_session else ()),output_modality='text' if tts else 'audio'),self)
        audio = ObservedAudio(self,sample_rate=p.sample_rate,chunk_ms=p.chunk_ms,
            input_device=self.input_device if self.input_device is not None else p.input_device,
            output_device=self.output_device if self.output_device is not None else p.output_device)
        self.audio = audio
        reason,turns,char,_ = await run_console_session(client,audio,p.awake_idle_seconds,bool(barge_in),
            character_id=self.ui.character_id,memory_server_client=memory,tts_client=tts,
            tts_max_chars=c.tts_max_chars,ease_qwen_ending=tts is not None,ui=self.ui,gesture_input=self.gesture,
            shared_gesture=True,session_control=self.control,language_session=language_session,
            notification=self.notification,proactive=self.reminders,document_scope=document_scope)
        await self.save_conversation(memory,turns,enabled=save_enabled)
        if reason == 'switch' and char:
            self.ui.activate_character(char)
            self.ui.update(notice='캐릭터를 바꿨어요. 대화 시작을 눌러 이어가세요.')
        elif reason == 'error':
            self.record('연결','음성 연결이 종료됐어요.')

    async def save_conversation(self, memory, turns, *, enabled):
        """Upload once, then let the shared client process tasks and check P5."""
        from memory_server_client import MemoryProcessingError
        if not enabled:
            self.conversation_save = empty_status('off')
            return
        if not turns:
            self.conversation_save = empty_status()
            self.conversation_save.update(raw='empty',tasks='skipped',memory='skipped')
            return
        state = empty_status()
        state.update(raw='saving',tasks='processing',memory='processing')
        self.conversation_save = state
        self.ui.update(mode='saving')
        if self.camera_source == 'real':
            self.gesture.set_hand_enabled(False)
        try:
            try:
                result = await memory.save_session(turns,extract=True)
            except MemoryProcessingError as exc:
                # Raw ACK is durable even when the later extraction request fails.
                state.update(raw='saved',tasks='unknown',memory='unknown')
                task_receipt(state,exc.task_processing,exc.session_id)
                await self._confirm_task_receipt(memory,state,exc.session_id)
                if exc.status_code==409:
                    state['memory']='waiting'
                elif (exc.status_code==502 and state['tasks']=='done'
                      and isinstance(exc.task_processing,dict) and exc.task_processing.get('status')=='done'):
                    state['memory']='failed'
                state['message']=('일정 처리 완료 · 기억 정리 상태 확인 필요' if state['tasks']=='done'
                                  else '원문 저장 완료 · 일정 처리 상태 확인 필요')
                self.record('저장',state['message'])
                return
            except Exception:
                state.update(raw='failed',tasks='unknown',memory='unknown',
                             message='원문 저장 미확인 · 서버 연결 확인 필요')
                self.record('저장',state['message'])
                return
            if not isinstance(result,dict) or not isinstance(result.get('session_id'),str):
                state.update(raw='failed',tasks='unknown',memory='unknown',
                             message='원문 저장 응답 미확인')
                return
            state.update(raw='saved',tasks='unknown',memory='unknown')
            if not any(turn.get('role')=='user' and str(turn.get('text') or '').strip() for turn in turns):
                state.update(tasks='skipped',memory='skipped')
            else:
                session_id = result['session_id']
                processing = result.get('extract_result')
                task_receipt(state,processing.get('task_processing') if isinstance(processing,dict) else None,session_id)
                memory_receipt(state,processing,session_id)
                await self._confirm_task_receipt(memory,state,session_id)
            self.record('저장','대화 원문 저장 완료')
            if state['tasks']=='done':
                self.record('저장','이번 대화 일정 처리 완료')
            if state['memory']=='saved':
                self.record('저장','이번 대화 기억 정리 완료')
        except asyncio.CancelledError:
            state.update(raw='saved' if state['raw']=='saved' else 'unknown',
                         tasks='done' if state['tasks']=='done' else 'unknown',memory='unknown',
                         message='처리 응답 미확인 · 저장 상태 확인 필요')
            raise

    async def _confirm_task_receipt(self, memory, state, session_id):
        if state['tasks']=='done' or not isinstance(session_id,str) or not session_id:
            return
        # Exactly one read-only lookup; never retry a paid flush automatically.
        try:
            receipt = await memory.get_task_processing_status(session_id=session_id)
        except Exception:
            return
        task_status_receipt(state,receipt,session_id)

    async def close(self):
        await self.scene_trial.close()
        if self.reminders:
            await self.reminders.close()
        for task in (self.check_task,self.session_task):
            if task and not task.done():
                task.cancel()
        await asyncio.gather(*(t for t in (self.check_task,self.session_task) if t),return_exceptions=True)
        if self.languages:
            await self.languages.close()
        await self.close_camera()

    def preview_frame(self):
        if self.camera_source != 'real':
            return None
        frame = self.gesture.latest_frame()
        return frame if frame and 0 <= time.monotonic()-frame['captured_at'] <= 2 else None

    async def set_camera_source(self, source, index=0):
        if self.active or self.camera_changing or source not in ('real','simulated') or type(index) is not int or not 0 <= index <= 9:
            raise ValueError('대화 종료 후 카메라를 선택해 주세요.')
        self.scene_trial.reset()
        self.camera_changing = True
        try:
            if source == 'real':
                from pc_test_app.camera import DeskCamera
                python = Path(os.getenv('MINDMATE_GESTURE_PYTHON') or ROOT/'outputs/gesture-venv/Scripts/python.exe')
                model = Path(os.getenv('MINDMATE_GESTURE_MODEL') or ROOT/'gesture/models/hand_landmarker.task')
                if not python.is_file() or not model.is_file():
                    raise ValueError('카메라 감지 환경 설치 필요')
                camera = DeskCamera(python=str(python),camera='opencv',index=index,model=str(model))
                camera.share_frames = True
            else:
                camera = SimulatedGesture()
            await asyncio.to_thread(self.gesture.close)
            self.gesture = camera
            self.camera_source, self.camera_index = source, index
            if source == 'real':
                await asyncio.to_thread(camera.start)
            self.record('카메라','실제 카메라 켜짐 · 대화 중 손 감지' if source=='real' else '카메라 꺼짐 · 모의 STOP')
        finally:
            self.camera_changing = False

    async def close_camera(self):
        if self.camera_source == 'real':
            await self.set_camera_source('simulated')


# Thin observers keep the project's actual audio, VAD, cancellation and TTS paths.
from realtime_client import RealtimeClient
from audio.sounddevice_io import SoundDeviceAudioIO


class ObservedClient(RealtimeClient):
    def __init__(self, options, desk):
        super().__init__(options)
        self.desk = desk
        self.cancelled = set()
        self.seen = set()
        self.reminder_responses = set()
        self.reminder_requests = set()

    async def connect(self):
        started = time.monotonic()
        async with asyncio.timeout(25):
            await super().connect()
        self.desk.metric('realtime_connect_ms',started)

    async def create_response(self, *args, **kwargs):
        self.desk.response_requested = time.monotonic()
        self.desk.first_audio_seen = False
        return await super().create_response(*args,**kwargs)

    async def send_event(self,event):
        response = event.get('response') or {}
        if (response.get('metadata') or {}).get('mindmate_reminder'):
            self.reminder_requests.add(event.get('event_id'))
            self.desk.response_requested = time.monotonic()
            self.desk.first_audio_seen = False
        if event.get('type') == 'response.cancel' and event.get('response_id'):
            self.cancelled.add(event['response_id'])
        return await super().send_event(event)

    async def receive_forever(self, handler):
        async def observed(event):
            await handler(event)
            response = event.get('response') or {}
            rid = event.get('response_id') or response.get('id')
            if (response.get('metadata') or {}).get('mindmate_reminder'):
                self.reminder_responses.add(rid)
            if rid in self.reminder_responses or (event.get('error') or {}).get('event_id') in self.reminder_requests:
                return  # Draft text is displayed only after actual playback completes.
            name = event.get('type')
            if name == 'session.updated':
                self.desk.record('Realtime','세션 설정 수신')
            if name == 'input_audio_buffer.speech_started':
                self.desk.record('VAD','사용자 발화 감지')
            field = 'transcript' if name in ('conversation.item.input_audio_transcription.completed',
                                             'response.output_audio_transcript.done') else 'text'
            if name in ('conversation.item.input_audio_transcription.completed',
                        'response.output_audio_transcript.done','response.output_text.done'):
                rid = event.get('response_id')
                identity = (name,event.get('item_id'),rid,event.get(field))
                if rid in self.cancelled or identity in self.seen:
                    return
                self.seen.add(identity)
                text = str(event.get(field,'')).strip()
                if text:
                    self.desk.serial += 1
                    self.desk.transcripts.append(dict(id=self.desk.serial,
                        role='user' if name.startswith('conversation.') else 'assistant',
                        text=text[:6000],interrupted=False))
            if name == 'error':
                self.desk.ui.update(notice='Realtime 오류가 발생했어요. 연결·모델 설정을 확인해 주세요.')
                self.desk.record('오류','Realtime 오류 응답')
        return await super().receive_forever(observed)


class ObservedAudio(SoundDeviceAudioIO):
    def __init__(self,desk,**kwargs):
        super().__init__(**kwargs)
        self.desk = desk

    async def start(self):
        await super().start()
        self.desk.ui.update(mode='listening')
        self.desk.metric('session_ready_ms',self.desk.session_started)
        self.desk.record('오디오','PC 마이크·스피커 연결')

    def queue_output_audio(self,data):
        result = super().queue_output_audio(data)
        if not self.desk.first_audio_seen and self.desk.response_requested:
            self.desk.first_audio_seen = True
            self.desk.metric('first_audio_queue_ms',self.desk.response_requested)
            self.desk.record('오디오','첫 음성 버퍼 전달')
        return result

    def clear_output_audio(self):
        super().clear_output_audio()
        if self.desk.stop_requested:
            self.desk.metric('stop_clear_ms',self.desk.stop_requested)
            self.desk.stop_requested = None
            self.desk.record('STOP','출력 버퍼 비움 · 듣기 전환')


class ObservedTTS:
    def with_response_language(self, code):
        return ObservedTTS(self.inner.with_response_language(code),self.desk)

    def __init__(self,inner,desk):
        self.inner,self.desk = inner,desk
        self.tts_model = inner.tts_model
        self.expected_sample_rate = inner.expected_sample_rate

    async def verify(self):
        return await self.inner.verify()

    async def stream_pcm(self,*args,**kwargs):
        started = time.monotonic()
        first = True
        async for chunk in self.inner.stream_pcm(*args,**kwargs):
            if first:
                self.desk.metric('tts_first_chunk_ms',started)
                first = False
            yield chunk
