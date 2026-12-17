"""Notebook-only voice choices, separate from account-wide mobile/Pi settings."""
from copy import deepcopy

from pc_test_app.conversation_voices import (ConversationVoices, REALTIME_BUILTIN_VOICES,
                                           LIVE_BUILTIN_VOICES, scope_fingerprint)
from pc_test_app.prompt_voices import (PromptVoiceClient, creation,
                                      request_id as canonical_request_id)
from pc_test_app.prompt_voice_journal import PromptVoiceJournal
from pc_test_app.voice_library import VoiceLibraryError, selection as validate_selection


class ConversationVoiceControl:
    @property
    def prompt_voice_busy(self):
        return (getattr(self, '_prompt_voice_operation', False)
                or any(row['status'] in ('creating', 'deleting')
                       for row in getattr(self, 'prompt_voice_records', {}).values()))

    @prompt_voice_busy.setter
    def prompt_voice_busy(self, value):
        self._prompt_voice_operation = bool(value)

    def init_conversation_voice_control(self):
        self.conversation_voice_preferences = None
        self.prompt_voice_client = None
        self.prompt_voice_busy = False
        self.prompt_voice_records = {}
        self.prompt_voice_journal = PromptVoiceJournal(scope='0' * 64)
        self._session_voice_profile = None

    def configure_conversation_voices(self, directory):
        c = self._config
        self.conversation_voice_preferences = ConversationVoices(
            directory / 'conversation-voices.json',
            scope=scope_fingerprint(c.memory_server_url, c.memory_user_id),
            realtime_output=self.output, realtime_voice=c.profile.voice,
            tts_model=self.voice_settings.model)
        self.prompt_voice_client = PromptVoiceClient(c)
        self.prompt_voice_journal = PromptVoiceJournal(directory / 'prompt-voice-requests.json',
            scope=scope_fingerprint(c.memory_server_url, c.memory_user_id))
        self.prompt_voice_records.update({r['request_id']: r for r in self.prompt_voice_journal.unresolved()})
        if self.prompt_voice_busy and self.voice_profile('live')['kind'] == 'prompt':
            # Restore the unfinished operation's view so its read-only poll is
            # reachable while model changes remain locked. Do not rewrite prefs.
            self.conversation_mode = 'live'
        self.sync_voice_aliases()

    def voice_profiles(self):
        # Project the active engine onto copies only. Preserve both native voices,
        # the prompt choice and the pinned recording/revision in the settings file.
        profiles = self._stored_voice_profiles()
        if self.fixed_tts_model:
            for row in profiles.values():
                row['tts_model'] = self.fixed_tts_model
                if row['selection'] is not None:
                    row['selection']['tts_model'] = self.fixed_tts_model
        return profiles

    def _stored_voice_profiles(self):
        if self.conversation_voice_preferences is not None:
            return self.conversation_voice_preferences.snapshot()
        # Tests and unconfigured apps retain the legacy in-memory defaults.
        voice = getattr(getattr(self._config, 'profile', None), 'voice', 'marin')
        selected = deepcopy(self.voice_selection)
        model = selected['tts_model'] if selected else self.voice_settings.model
        return dict(realtime=dict(kind='builtin' if self.output == 'realtime_audio' else 'cloned_tts',
                    builtin_voice=voice, tts_model=model, selection=selected),
                    live=dict(kind='builtin', builtin_voice=self.live_voice,
                              prompt_voice_id=None, tts_model=model, selection=deepcopy(selected)))

    def voice_profile(self, mode=None):
        return self.voice_profiles()[mode or self.conversation_mode]

    def session_voice_profile(self):
        return deepcopy(self._session_voice_profile or self.voice_profile(self._session_mode or self.conversation_mode))

    def ensure_voice_preferences(self):
        if self.conversation_voice_preferences is None:
            profiles = self.voice_profiles()
            current = profiles['realtime']
            store = ConversationVoices(scope='0' * 64,
                realtime_output='realtime_audio' if current['kind'] == 'builtin' else 'cosyvoice_tts',
                realtime_voice=current['builtin_voice'], tts_model=current['tts_model'])
            for mode, profile in profiles.items():
                store.save(mode, profile)
            self.conversation_voice_preferences = store
        return self.conversation_voice_preferences

    def sync_voice_aliases(self):
        profile = self.voice_profile()
        self.output = 'cosyvoice_tts' if profile['kind'] == 'cloned_tts' else 'realtime_audio'
        self.voice_selection = deepcopy(profile['selection'])
        self.live_voice = self.voice_profile('live')['builtin_voice']

    def voice_locked(self):
        return (self.active or self.stopping or self.manual_start_pending or self.voice_operation
                or self.prompt_voice_busy or self.ui.state['mode'] in ('connecting', 'closing', 'saving')
                or (self.check_task is not None and not self.check_task.done()))

    def voice_snapshot(self):
        prefs = self.conversation_voice_preferences
        return dict(conversation_voice_schema=1, conversation_voices=self.voice_profiles(),
                    realtime_builtin_voices=list(REALTIME_BUILTIN_VOICES),
                    live_builtin_voices=list(LIVE_BUILTIN_VOICES),
                    prompt_voice_busy=self.prompt_voice_busy,
                    prompt_voice_library_available=self.prompt_voice_client is not None,
                    conversation_voice_error=('save' if prefs and prefs.save_error
                                              else 'load' if prefs and prefs.load_error else ''))

    def save_voice_profile(self, mode, profile, *, pin_selection=False):
        self.ensure_voice_preferences().save(mode, profile, pin_selection=pin_selection)
        self.sync_voice_aliases()
        self.analysis.invalidate(reason='voice_settings_changed')

    async def conversation_voice_command(self, message):
        kind = message.get('type')
        if kind not in ('conversation_voice', 'builtin_voice', 'prompt_voice'):
            return False
        if not self.diagnostic or self.voice_locked():
            raise ValueError('대화와 음성 설정 처리가 끝난 뒤 선택해 주세요.')
        mode = message.get('mode', 'live' if kind == 'prompt_voice' else None)
        if mode not in ('realtime', 'live') or mode != self.conversation_mode:
            raise ValueError('현재 대화 모델에서 음성을 선택해 주세요.')
        profile = self.voice_profile(mode)
        if kind == 'conversation_voice':
            if set(message) != {'type', 'mode', 'kind'}:
                raise ValueError('지원하지 않는 음성 선택입니다.')
            profile['kind'] = message['kind']
        elif kind == 'builtin_voice':
            if set(message) != {'type', 'mode', 'voice'}:
                raise ValueError('지원하지 않는 음성 선택입니다.')
            profile['builtin_voice'] = message['voice']
        else:
            if set(message) != {'type', 'voice_id'}:
                raise ValueError('지원하지 않는 음성 선택입니다.')
            rows = await self.prompt_voice_request('list')
            chosen = next((r for r in rows['voices'] if r['voice_id'] == message['voice_id'] and r['status'] == 'ready'), None)
            if chosen is None:
                raise ValueError('생성이 완료된 본인 목소리를 선택해 주세요.')
            profile['prompt_voice_id'] = chosen['voice_id']
        self.save_voice_profile(mode, profile)
        self.record('음성', '현재 모델의 음성 선택 저장')
        return True

    async def prompt_voice_request(self, operation, *args):
        if self.prompt_voice_client is None:
            raise VoiceLibraryError('prompt_voice_config_error', 503)
        if operation not in ('list', 'create', 'get_request', 'delete'):
            raise VoiceLibraryError('invalid_prompt_voice_request', 400)
        if operation == 'create':
            identifier = None
            try:
                identifier = canonical_request_id(args[0].get('request_id'))
            except (AttributeError, VoiceLibraryError):
                pass
            try:
                args = (creation(args[0]),)
            except VoiceLibraryError as exc:
                if (identifier and identifier not in self.prompt_voice_records
                        and identifier not in self.prompt_voice_journal.rows):
                    # Only this fresh request's local validation is known to
                    # precede every provider call; no HTTP status inference.
                    exc.creation_outcome = 'not_submitted'
                    exc.request_id = identifier
                raise
        if operation == 'get_request':
            args = (canonical_request_id(args[0]),)
        if (self.active or self.stopping or self._prompt_voice_operation or self.voice_operation
                or self.ui.state['mode'] in ('connecting', 'closing', 'saving')):
            raise VoiceLibraryError('voice_busy', 409)
        if operation in ('create', 'delete') and self.voice_locked():
            raise VoiceLibraryError('voice_busy', 409)
        if operation in ('create', 'delete') and (self.conversation_mode != 'live'
                or self.voice_profile('live')['kind'] != 'prompt'):
            raise VoiceLibraryError('prompt_voice_mode_mismatch', 409)
        self.prompt_voice_busy = True
        try:
            first_create = (operation == 'create'
                and args[0]['request_id'] not in self.prompt_voice_records
                and args[0]['request_id'] not in self.prompt_voice_journal.rows)
            if operation == 'create':
                unresolved = self.prompt_voice_journal.before_create(args[0])
                self.prompt_voice_records[unresolved['request_id']] = unresolved
            try:
                result = await getattr(self.prompt_voice_client, operation)(*args)
            except VoiceLibraryError as exc:
                if first_create and getattr(exc, 'provider_not_dispatched', False):
                    identifier = args[0]['request_id']
                    self.prompt_voice_journal.reject_fresh(identifier)
                    self.prompt_voice_records.pop(identifier, None)
                    exc.creation_outcome, exc.request_id = 'not_submitted', identifier
                    raise
                unresolved = self.prompt_voice_journal.unresolved()
                if operation == 'list' and unresolved:
                    return dict(voices=[r for r in unresolved if r['voice_id'] is not None],
                                requests=[r for r in unresolved if r['voice_id'] is None],
                                limits={}, unavailable=True)
                if operation == 'get_request':
                    match = next((r for r in unresolved if r['request_id'] == args[0]), None)
                    if match:
                        return match
                raise
            rows = result['voices'] + result['requests'] if operation == 'list' else [result]
            self.prompt_voice_journal.acknowledge(rows)
            for row in rows:
                self.prompt_voice_records[row['request_id']] = deepcopy(row)
            if operation == 'list':
                # A deleted voice disappears from list before its request GET
                # confirms deletion. Keep pending IDs visible for that GET.
                listed = {r['request_id'] for r in rows}
                missing = [deepcopy(r) for r in self.prompt_voice_records.values()
                           if r['request_id'] not in listed and r['status'] in ('creating', 'deleting')]
                missing_ids = {r['request_id'] for r in missing}
                missing += [r for r in self.prompt_voice_journal.unresolved()
                            if r['request_id'] not in listed and r['request_id'] not in missing_ids]
                result = dict(result,
                    voices=result['voices'] + [r for r in missing if r['voice_id'] is not None],
                    requests=result['requests'] + [r for r in missing if r['voice_id'] is None])
            profile = self.voice_profile('live')
            if profile['prompt_voice_id'] and any(r['status'] == 'deleted'
                    and r['voice_id'] == profile['prompt_voice_id'] for r in self.prompt_voice_records.values()):
                profile['prompt_voice_id'] = None
                self.save_voice_profile('live', profile)
            return result
        finally:
            self.prompt_voice_busy = False

    async def select_clone_locally(self, selected, mode):
        selected = validate_selection(selected)
        if selected is not None:
            if self.fixed_tts_model:
                selected['tts_model'] = self.fixed_tts_model
            result = await self.voice_library.list()
            if not any(v['voice_id'] == selected['voice_id'] and v['status'] == 'ready'
                       and v['revision'] >= selected['revision'] for v in result['voices']):
                raise VoiceLibraryError('voice_selection_mismatch', 409)
        profile = self.voice_profile(mode)
        profile['selection'] = selected
        if selected:
            profile['tts_model'] = selected['tts_model']
        self.save_voice_profile(mode, profile, pin_selection=True)
        return {'selection': deepcopy(selected)}
