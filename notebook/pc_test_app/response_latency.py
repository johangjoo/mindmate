"""Volatile, event-loop-owned speech-end to device-callback measurements."""
from collections import OrderedDict, deque
import math
import time
from uuid import uuid4


class ResponseLatency:
    def __init__(self, mode='', model='', *, clock=time.monotonic):
        self.mode, self.model, self.clock = mode, model, clock
        self.current = None
        self.history = deque(maxlen=5)
        self.items = OrderedDict()
        self.requests = OrderedDict()
        self.responses = OrderedDict()
        self.tags = OrderedDict()
        self.sequence = 0
        self.closed = False

    @staticmethod
    def _put(mapping, key, value):
        mapping[key] = value
        while len(mapping) > 64:
            mapping.popitem(last=False)

    def speech_started(self, item_id):
        if self.closed or not item_id or item_id in self.items:
            return
        self.invalidate('superseded')
        self.sequence += 1
        row = dict(turn=self.sequence, status='speaking', seconds=None,
                   mode=self.mode, model=self.model if self.mode == 'realtime_audio' else '',
                   ended_at=None, terminal=False)
        self._put(self.items, item_id, row)
        self.current = row

    def speech_stopped(self, item_id, *, at=None):
        if self.closed or not item_id:
            return
        if item_id not in self.items:
            self.speech_started(item_id)
        row = self.items.get(item_id)
        if row is self.current and row['status'] == 'speaking':
            row.update(ended_at=self.clock() if at is None else at, status='waiting')

    def transcript_turn(self, item_id):
        row = self.items.get(item_id)
        if row is self.current and row and row['status'] == 'speaking':
            row['status'] = 'unavailable'
        return row if row is self.current and row and row['status'] == 'waiting' else None

    def metadata(self, turn):
        token = uuid4().hex
        self._put(self.requests, token, turn)
        return {'mindmate_latency': token}

    def created(self, response_id, metadata):
        if not response_id or response_id in self.responses:
            return
        token = (metadata or {}).get('mindmate_latency')
        self._put(self.responses, response_id, self.requests.pop(token, None))

    def response_turn(self, response_id):
        return self.responses.get(response_id)

    def tag(self, response_id, mode, model):
        row = self.response_turn(response_id)
        if self.closed or row is not self.current or not row or row['status'] != 'waiting':
            return None
        row.update(mode=mode, model=model)
        for token, entry in self.tags.items():
            if entry[0] is row and entry[1:] == (mode, model):
                return token
        token = uuid4().hex
        self._put(self.tags, token, (row, mode, model))
        return token

    def played(self, token, at):
        entry = self.tags.get(token)
        if self.closed or entry is None:
            return
        row, mode, model = entry
        if (row is not self.current or row['status'] != 'waiting'
                or row['ended_at'] is None or not math.isfinite(at) or at < row['ended_at']):
            return
        row.update(status='measured', seconds=at-row['ended_at'], mode=mode, model=model)
        self.history.appendleft(self._public(row))

    def response_done(self, response_id, *, continuing=False, failed=False):
        row = self.response_turn(response_id)
        if row is self.current and row and row['status'] == 'waiting':
            if failed:
                self.invalidate('error')
            else:
                row['terminal'] = not continuing

    def fail_response(self, response_id):
        if self.response_turn(response_id) is self.current:
            self.invalidate('error')

    def request_failed(self, event_id):
        row = self.requests.pop(event_id, None)
        if row is not None and row is self.current:
            self.invalidate('error')

    def settle(self, *, busy):
        if self.current and self.current['terminal'] and not busy:
            self.invalidate('no_audio')

    def invalidate(self, status='cancelled'):
        if self.current and self.current['status'] in ('speaking', 'waiting'):
            self.current['status'] = status

    def close(self):
        self.invalidate('ended')
        self.closed = True
        self.requests.clear()
        self.responses.clear()
        self.tags.clear()

    @staticmethod
    def _public(row):
        return {k: row[k] for k in ('turn', 'status', 'seconds', 'mode', 'model')}

    def snapshot(self):
        row = self.current
        current = self._public(row) if row else None
        if current:
            current['waiting_s'] = (max(0, self.clock()-row['ended_at'])
                                    if row['status'] == 'waiting' else None)
        return dict(boundary='speech_stopped_received_to_output_callback',
                    current=current, recent=list(self.history))
