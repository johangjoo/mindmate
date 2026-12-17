"""Screen-recording view of the product. Only transient, local captions are added."""
from __future__ import annotations

import asyncio

from . import STATE
from .app import ProductWindow, TYPES, WEB, reply
from .rehearsal import Rehearsal

STUDIO_PORT = 18780
EMPTY_CAPTIONS = dict(studio_wake='', studio_match='', studio_user='', studio_assistant='')


def studio_page():
    # Keep one copy of the product controls, avatar markup and settings drawer.
    page = (WEB / 'index.html').read_text(encoding='utf-8')
    panels = (WEB / 'studio.html').read_text(encoding='utf-8')
    return (page.replace('<title>MindMate</title>', '<title>MindMate 촬영</title>')
            .replace('</head>', '<link rel="stylesheet" href="studio.css">\n'
                                '<script src="studio.js" defer></script>\n</head>')
            .replace('</body>', panels + '\n</body>')).encode()


class StudioWindow(ProductWindow):
    studio = True
    identity = b'mindmate-studio-1'

    def __init__(self, state_dir=STATE):
        self._partial_timer = None
        self._clock_timer = None
        self.rehearsal = None
        # The product window keeps its own save preference. Recording starts
        # read-only until this window's user explicitly turns saving on.
        super().__init__(state_dir / 'Studio')
        if not self.settings.path.is_file():
            self.update(memory_enabled=False)
        self.update(**EMPTY_CAPTIONS, **self.camera.studio_state(), studio_task='',
                    studio_due_date='', studio_due_time='', studio_evidence='', studio_intent='',
                    rehearsal_active=False, rehearsal_busy=False,
                    rehearsal_title='', rehearsal_due='', rehearsal_clock='', rehearsal_revision=0,
                    rehearsal_delivered=False, rehearsal_notice='')

    def _resource(self, connection, request, name):
        # ProductWindow has already checked Host, Sec-Fetch-Site and WS origin.
        if name == 'index.html':
            return reply(studio_page(), TYPES[name])
        if name in ('studio.css', 'studio.js'):
            mime = TYPES['style.css' if name == 'studio.css' else 'app.js']
            return reply((WEB / name).read_bytes(), mime)
        if (name == 'studio-preview.jpg' and self.state['camera_enabled'] and
                request.headers.get('Sec-Fetch-Site') == 'same-origin'):
            jpeg = self.camera.studio_preview()
            if jpeg:
                return reply(jpeg, 'image/jpeg')
        return super()._resource(connection, request, name)

    def update(self, **changes):
        if changes.get('wake_enabled') is False or changes.get('wake_status') == 'ready':
            changes.update(studio_wake='', studio_match='')
        if changes.get('mode') == 'connecting' and self.state.get('mode') == 'idle':
            changes.update(studio_user='', studio_assistant='')
            if not self.state.get('studio_match'):
                changes['studio_wake'] = ''
        if changes.get('auto_enabled') is False:
            changes.update(studio_task='', studio_due_date='', studio_due_time='')
        if 'studio_wake' in changes and self._partial_timer is not None:
            self._partial_timer.cancel()
            self._partial_timer = None
        super().update(**changes)

    def _expire_partial(self):
        self.update(studio_wake='')

    def studio_event(self, kind, text):
        """Receive recognizer/session callbacks on the bridge's event loop."""
        if not isinstance(text, str) or kind not in ('wake', 'wake_match', 'user', 'assistant'):
            return
        if kind == 'wake_match':
            self.update(studio_match=text, studio_wake=self.state.get('studio_wake') or text)
        elif kind == 'wake':
            self.update(studio_wake=text, studio_match='')
            # Unmatched ambient speech should not remain in subsequent takes.
            self._partial_timer = asyncio.get_running_loop().call_later(4, self._expire_partial)
        else:
            self.update(**{'studio_' + kind: text})

    def _show_time(self):
        if self._clock_timer:
            self._clock_timer.cancel()
            self._clock_timer = None
        if self.rehearsal:
            schedule = self.rehearsal.schedule
            self.update(rehearsal_clock=schedule.now().strftime('%H:%M'),
                        rehearsal_delivered=schedule.completed)
            self._clock_timer = asyncio.get_running_loop().call_later(1, self._show_time)

    def _can_rearm(self):
        return (self.engine and not self.engine.active and self.task and not self.task.done()
                and self.state['mode'] == 'idle' and not self.state.get('wake_testing')
                and self.state.get('memory_status') != 'saving'
                and self.state.get('scene_status') not in ('collecting', 'analyzing', 'draining'))

    async def _change_rehearsal(self, message):
        leaving = message['type'] == 'leave_rehearsal'
        if not self._can_rearm() or (leaving and not self.rehearsal):
            raise ValueError
        self.update(rehearsal_busy=True, rehearsal_notice='')
        try:
            staged = None
            if not leaving:
                # A schedule change must never enable account saving, including
                # when an older browser sends its obsolete memory_enabled field.
                staged = Rehearsal()
                staged.rearm(message.get('title', '보고서 제출'), message.get('due', '13:00'))
            if not self._can_rearm():
                raise ValueError
            await self.scene.stop()
            self.rehearsal = staged
            notice = '알림 시연 종료' if leaving else '시연 일정 등록 완료'
            row = self.rehearsal.schedule.row if self.rehearsal else {}
            self.update(**EMPTY_CAPTIONS, notice='', proactive_text='',
                        rehearsal_active=not leaving, rehearsal_notice=notice, rehearsal_delivered=False,
                        rehearsal_revision=self.state['rehearsal_revision']+1,
                        rehearsal_title=row.get('title',''), rehearsal_due=row.get('due_time',''),
                        rehearsal_clock='', scene_status='idle', scene_notice='', scene_observation='',
                        scene_judgement=None, studio_intent='', studio_evidence='')
            self._show_time()
        except (ValueError, TypeError, KeyError):
            self.update(rehearsal_notice='일정 제목과 마감 시각 확인 필요')
        except Exception:
            self.update(rehearsal_notice='시연 설정 실패 · 서버 연결 확인 필요')
        finally:
            self.update(rehearsal_busy=False)

    async def _pi_command(self, message):
        if self.state.get('rehearsal_busy'):
            raise ValueError
        cmd = message.get('type')
        if cmd in ('reset_rehearsal', 'leave_rehearsal'):
            async with self.session_lock:
                await self._change_rehearsal(message)
            return True
        if cmd == 'set_memory_enabled' and self.engine and self.engine.active:
            raise ValueError
        if self.rehearsal is not None and cmd == 'set_proactive_frequency':
            raise ValueError
        if message.get('type') == 'clear_captions':
            self.update(**EMPTY_CAPTIONS)
            return True
        return await super()._pi_command(message)

    async def close(self):
        if self._clock_timer:
            self._clock_timer.cancel()
        self.update(**EMPTY_CAPTIONS)
        await super().close()

    async def shutdown(self):
        try:
            await super().shutdown()
        finally:
            if self._clock_timer:
                self._clock_timer.cancel()
            self.rehearsal = None
