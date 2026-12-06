"""직접 알림 뒤 후속 대화. 기존 LaptopVoice 연결/PCM 큐/ACK를 재사용한다."""

from collections import OrderedDict
from datetime import timedelta
from uuid import uuid4

from .clock import utc
from .models import DecisionAction, DeliveryStatus


class CompanionDialogue:
    def __init__(self, voice) -> None:
        self.voice = voice
        self.origin: str | None = None
        self.until = None
        self.turns = OrderedDict()
        self.seen = OrderedDict()
        self.history: list[dict] = []
        self.transcripts: dict[str, str] = {}
        self.pending: tuple[str, str] | None = None

    @property
    def agent(self):
        return self.voice.runtime.agent

    def clear(self) -> None:
        self.origin = None
        self.until = None
        self.pending = None
        self.history.clear()
        self.turns.clear()
        self.transcripts.clear()

    def delivered(self, output_id: str) -> None:
        record = self.agent.logger.get(output_id)
        if record['delivery_status'] != 'DELIVERED':
            self.transcripts.pop(output_id, None)
            return
        if record['output_kind'] == 'DIRECT':
            self.clear()
            self.origin = output_id
            content = record['candidate']['intervention_content']
        elif record['output_kind'] == 'DIALOGUE' and record.get('dialogue_origin') == self.origin:
            content = self.transcripts.pop(output_id, '')
        else:
            return
        if content:
            self.history.append(dict(type='message', role='assistant', content=[dict(type='output_text', text=content[:2000])]))
        self.history = self.history[-8:]
        self.until = utc(self.agent.clock.now()) + timedelta(seconds=60)

    def event(self, event: dict) -> None:
        """VAD 시작을 실제 재생 이후의 대화 창에 결합한다. 늦은/중복 전사는 답하지 않는다."""
        kind, item = event.get('type'), event.get('item_id')
        now = utc(self.agent.clock.now())
        if kind == 'response.output_audio_transcript.done':
            output_id = self.voice.runtime.output_for_response(event.get('response_id'))
            if output_id:
                self.transcripts[output_id] = str(event.get('transcript', ''))[:2000]
                if len(self.transcripts) > 8:
                    self.transcripts.pop(next(iter(self.transcripts)))
        if not self.origin or not self.until or now > self.until:
            return
        if kind == 'input_audio_buffer.speech_started' and item and self.voice.audio_ready():
            self.turns[item] = now
            # 응답 창 안에서 시작한 발화는 전사가 늦어져도 최대 30초 기다린다.
            self.until = max(self.until, now + timedelta(seconds=30))
            if len(self.turns) > 16:
                self.turns.popitem(last=False)
        elif kind == 'conversation.item.input_audio_transcription.completed' and item in self.turns:
            started = self.turns.pop(item)
            text = event.get('transcript')
            if item in self.seen or (now-started).total_seconds() > 30 or not isinstance(text, str) or not text.strip():
                return
            self.seen[item] = True
            if len(self.seen) > 64:
                self.seen.popitem(last=False)
            with self.agent.store.transaction():
                record = self.agent.logger.get(self.origin)
                record['user_response_at'] = now.isoformat()
                self.agent.logger._update(record)
            # 사용자가 말한 '아니요'를 허락 상태로 만들지 않는다. 명시적 대화 중단만 처리한다.
            if text.strip().rstrip('.!?') in ('그만', '그만 말해', '지금 말하지 마', '나중에', '지금은 바빠'):
                with self.agent.store.transaction():
                    record = self.agent.logger.get(self.origin)
                    record['direct_declined_until'] = (now + timedelta(seconds=self.agent.settings.decline_retry_seconds)).isoformat()
                    self.agent.logger._update(record)
                self.clear()
                return
            self.pending = (item, text.strip()[:2000])
            self.until = now + timedelta(seconds=30)

    def poll(self) -> None:
        if not self.pending:
            return
        now = utc(self.agent.clock.now())
        if not self.until or now > self.until:
            self.pending = None
            return
        service = self.voice.live_service
        with service.dialogue_lock:
            if not self.pending or not self.voice.is_ready() or self.voice.speech_active() or service.dialogue_block_reason():
                return
            item, text = self.pending
            self.pending = None
            output_id = uuid4().hex
            with self.agent._lock, self.agent.store.transaction():
                features = self.agent.extractor.extract(self.agent.context)
                prediction = self.agent.predictor.predict(features)
                record = self.agent._record(output_id, features, prediction, DecisionAction.INTERVENE, None,
                                            '사용자 음성 응답에 대한 일반 대화')
                record.update(output_kind='DIALOGUE', dialogue_origin=self.origin, user_turn_id=item)
                self.agent.logger._insert(record)
            self.history.append(dict(type='message', role='user', content=[dict(type='input_text', text=text)]))
            self.history = self.history[-8:]
            try:
                self.voice.send_event(dict(type='response.create', event_id=output_id, response=dict(
                    conversation='none', input=list(self.history), output_modalities=['audio'], tools=[], tool_choice='none',
                    metadata=dict(proactive_output_id=output_id, proactive_kind='DIALOGUE'),
                    instructions='사용자의 말에 한국어로 짧고 자연스럽게 답하세요. 제공된 대화 외의 일정·기억·행동을 지어내지 마세요. '
                    '외부 작업을 실행하거나 완료했다고 주장하지 마세요. 실행 요청은 본 앱의 확인 절차가 필요하다고 안내하세요.')))
                self.agent.logger.finish_delivery(output_id, DeliveryStatus.ACCEPTED, at=now)
            except Exception:
                self.agent.confirm_delivery(output_id, delivered=False)

    def valid(self, record: dict) -> bool:
        now = utc(self.agent.clock.now())
        return bool(self.origin and record.get('dialogue_origin') == self.origin and self.until and now <= self.until)

    def prepare(self, output_id: str) -> bool:
        with self.agent.store.transaction():
            record = self.agent.logger.get(output_id)
            if record['delivery_status'] not in ('SENDING', 'ACCEPTED') or record.get('playback_started_at'):
                return False
            now = utc(self.agent.clock.now())
            allowed = (self.valid(record)
                       and not self.voice.live_service.dialogue_block_reason())
            record.update(pre_playback_at=now.isoformat(), pre_playback_allowed=bool(allowed))
            if allowed:
                record['playback_started_at'] = now.isoformat()
            self.agent.logger._update(record)
            if not allowed:
                self.agent.confirm_delivery(output_id, delivered=False)
            return bool(allowed)
