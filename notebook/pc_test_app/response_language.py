"""Account preference and one conversation's acknowledged language are distinct."""
import asyncio
import json
from urllib.parse import quote, urlsplit

import httpx


LANGUAGES = ('ko', 'ja', 'en', 'zh', 'auto')
SCOPES = ('persistent', 'session', 'next_session')


class LanguageError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def valid_preference(language, version):
    return (type(language) is str and language in LANGUAGES
            and type(version) is int and 0 <= version <= 2**53 - 1)


def _unique(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError
    return data


def parse_update(raw):
    try:
        data = json.loads(raw, object_pairs_hook=_unique)
        if (type(data) is dict and set(data) == {'response_language', 'expected_version'}
                and valid_preference(data['response_language'], data['expected_version'])):
            return data['response_language'], data['expected_version']
    except (ValueError, RecursionError):
        pass
    raise LanguageError('invalid')


class LanguageClient:
    def __init__(self, config, *, transport=None):
        base = config.memory_server_url.rstrip('/')
        parsed = urlsplit(base)
        uid = config.memory_user_id
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or '?' in base or '#' in base or '\\' in base
                or any(ord(c) <= 32 for c in base) or not config.memory_api_key
                or type(uid) is not str or uid in ('', '.', '..')):
            raise ValueError('invalid_language_config')
        self._url = base + '/users/' + quote(uid, safe='') + '/response-language'
        self._key = config.memory_api_key
        self._transport = transport

    async def read(self):
        return await self._request('GET')

    async def write(self, language, version):
        if not valid_preference(language, version):
            raise LanguageError('invalid')
        return await self._request('PUT', dict(response_language=language, expected_version=version))

    async def _request(self, method, body=None):
        try:
            async with asyncio.timeout(5), httpx.AsyncClient(
                transport=self._transport, follow_redirects=False, timeout=4
            ) as client:
                async with client.stream(method, self._url, json=body, headers={
                    'X-API-Key': self._key, 'Accept': 'application/json', 'Cache-Control': 'no-cache'
                }) as response:
                    if method == 'PUT' and response.status_code == 409:
                        raise LanguageError('conflict')
                    if response.status_code != 200:
                        raise LanguageError('unavailable')
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 4096:
                            raise ValueError
            data = json.loads(raw, object_pairs_hook=_unique)
            if type(data) is not dict or set(data) != {'response_language', 'version'}:
                raise ValueError
            language, version = data['response_language'], data['version']
            if not valid_preference(language, version):
                raise ValueError
            if body and (language != body['response_language'] or version <= body['expected_version']):
                raise ValueError
            return language, version
        except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
            raise LanguageError('unavailable') from None


class ConversationLanguage:
    def __init__(self, account, mode):
        self.account = account
        self.mode = mode
        self.language = self.desired = account.language if account.available else 'ko'
        self.changed = asyncio.Event()
        self.override = False
        self.deferred_version = None
        self.uncertain_next = None

    def select(self, code):
        if self.desired != code:
            self.desired = code
            self.changed.set()

    def confirm(self, code):
        # An update may have arrived while the previous acknowledgement was in flight.
        if code not in LANGUAGES or self.account.current is not self:
            return
        self.language = code
        if self.desired != code:
            self.changed.set()

    async def request(self, language, scope):
        if type(language) is not str or language not in LANGUAGES or type(scope) is not str or scope not in SCOPES:
            return dict(ok=False, error='invalid')
        result = dict(scope=scope, language=language)
        if self.account.current is not self or self.mode != 'realtime':
            return dict(result, ok=False, error='ended')
        if scope == 'session':
            self.override = True
            self.select(language)
        else:
            try:
                await self.account.save(language, self.account.version, session=self, scope=scope)
            except LanguageError as exc:
                return dict(result, ok=False, error=exc.code)
        return dict(result, ok=True)


class LanguageSettings:
    def __init__(self, client=None):
        self.client = client
        self.language = 'ko'
        self.version = 0
        self.available = self.saving = False
        self.error = ''
        self.current = None
        self._loaded = False
        self._lock = asyncio.Lock()

    def snapshot(self):
        active = self.current
        return dict(language=self.language, version=self.version, available=self.available,
                    saving=self.saving, error=self.error, current=active.language if active else None,
                    desired=active.desired if active else None,
                    pending=bool(active and active.language != active.desired))

    async def begin(self, mode):
        await self.refresh()
        self.current = ConversationLanguage(self, mode)
        return self.current

    def end(self):
        self.current = None

    async def poll(self, visible, interval=5):
        await self.refresh()
        while True:
            await asyncio.sleep(interval)
            if visible() or self.current:
                await self.refresh()

    async def refresh(self):
        async with self._lock:
            await self._read()

    async def _read(self):
        try:
            if not self.client:
                raise LanguageError('unavailable')
            code, version = await self.client.read()
            if self._loaded and (version < self.version or
                                 version == self.version and code != self.language):
                raise LanguageError('unavailable')
        except LanguageError:
            self.available = False
            self.error = 'unavailable'
            return
        changed = not self._loaded or version > self.version or not self.available
        self._loaded = self.available = True
        self.language, self.version, self.error = code, version, ''
        active = self.current
        if active and active.uncertain_next and version >= active.uncertain_next[0]:
            # A lost PUT acknowledgement is not a reservation of the next
            # version. Another device may have committed a different language.
            if active.uncertain_next == (version, code):
                active.deferred_version = version
            active.uncertain_next = None
        if (changed and active and active.mode == 'realtime' and not active.override
                and active.deferred_version != version):
            active.select(code)

    async def save(self, language, version, *, session=None, scope='persistent'):
        if not valid_preference(language, version):
            raise LanguageError('invalid')
        async with self._lock:
            if session and session is not self.current:
                raise LanguageError('ended')
            if not self.available or not self.client:
                raise LanguageError('unavailable')
            if self.version != version:
                self.error = 'conflict'
                raise LanguageError(self.error)
            self.saving = True
            try:
                code, new_version = await self.client.write(language, version)
            except LanguageError as exc:
                # A timeout may mean the write succeeded. Never repeat the PUT.
                if (scope == 'next_session' and session is not None and session is self.current
                        and exc.code != 'conflict'):
                    session.uncertain_next = (version + 1, language)
                await self._read()
                self.error = 'conflict' if exc.code == 'conflict' else 'failed'
                raise LanguageError(self.error) from None
            finally:
                self.saving = False
            self.language, self.version, self.error = code, new_version, ''
            active = self.current
            if active and active.mode == 'realtime':
                active.uncertain_next = None
                if scope == 'next_session' and active is session:
                    # Polling this same revision must not affect this conversation.
                    active.deferred_version = new_version
                else:
                    active.deferred_version = None
                    active.override = False
                    active.select(code)
            if session and session is not self.current:
                raise LanguageError('ended')
