"""Generate drafts, store presets and switch the authenticated user's active profile."""
import base64
from contextlib import contextmanager
import hashlib
import json
from threading import Lock
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, TypeAdapter, field_validator, model_validator
from starlette.concurrency import run_in_threadpool

from server.instruction_pdf import MAX_PAGES
from server.profile_api import PROFILE_COLUMNS, PROFILE_FIELDS, ProfileEdit, ProfileResponse, profile_snapshot


MAX_BODY_BYTES = 32 * 1024
MAX_PDF_BYTES = 6 * 1024 * 1024
MAX_UPLOAD_BYTES = 8 * 1024 * 1024 + 64 * 1024
MAX_PRESETS = 50  # One extra slot is reserved for backing up an unlisted profile.
PRIVATE = {'Cache-Control': 'private, no-store'}


class PDF(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str = Field(min_length=5, max_length=120)
    data: str = Field(min_length=1, max_length=8 * 1024 * 1024, repr=False)
    _size: int = PrivateAttr()
    _digest: str = PrivateAttr()

    @model_validator(mode='after')
    def check_pdf(self):
        self.name = self.name.strip()
        if not self.name[:-4].strip() or not self.name.lower().endswith('.pdf') or any(
            c in '/\\:' or ord(c) < 32 or ord(c) == 127 for c in self.name
        ):
            raise ValueError('Invalid PDF name')
        self.name.encode('utf-8')
        raw = base64.b64decode(self.data, validate=True)
        if not raw.startswith(b'%PDF-') or len(self.data) % 4:
            raise ValueError('Invalid PDF header')
        if base64.b64encode(base64.b64decode(self.data[-4:], validate=True)).decode() != self.data[-4:]:
            raise ValueError('Invalid PDF padding')
        self._size = len(raw)
        self._digest = hashlib.sha256(raw).hexdigest()
        return self


def _validate_upload(documents):
    if len({d.name for d in documents}) != len(documents):
        raise ValueError('Duplicate document name')
    if sum(d._size for d in documents) > MAX_PDF_BYTES:
        raise _error(413, 'PDF data too large')


class _Attachments(BaseModel):
    # Older clients omit both properties. An explicit null is not a valid pair.
    documents: list[PDF] | None = Field(default=None, min_length=1, max_length=3)
    use_memory: bool | None = None

    @model_validator(mode='after')
    def validate_documents(self):
        if self.model_fields_set.intersection({'documents', 'use_memory'}):
            if not self.documents or self.use_memory is None:
                raise ValueError('Missing document option')
            _validate_upload(self.documents)
        return self


class _Fields(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    robot_name: str = Field(min_length=1, max_length=80)
    user_name: str = Field(min_length=1, max_length=80)
    purpose: str = Field(min_length=1, max_length=500)
    additional: str = Field(max_length=1500)

    @field_validator('robot_name', 'user_name', 'purpose', 'additional', 'title', 'persona', check_fields=False)
    @classmethod
    def postgres_text(cls, value):
        if '\x00' in value:
            raise ValueError('Invalid text')
        value.encode('utf-8')
        return value


class Draft(_Fields, _Attachments):
    pass


class _PresetFields(_Fields):
    title: str = Field(min_length=1, max_length=60)
    purpose: str = Field(max_length=500)  # Manually authored instructions have no source draft.
    persona: str = Field(min_length=1, max_length=2000)


class Preset(_PresetFields, _Attachments):
    pass


_ID = r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'


class Edit(ProfileEdit):
    # Both IDs are required, even for an explicit removal. Omission must never
    # silently drop attached documents or create a second copy of a preset.
    source_id: str | None = Field(pattern=_ID)
    title: str = Field(min_length=1, max_length=60)
    document_source_id: str | None = Field(pattern=_ID)
    use_memory: bool
    documents: list[PDF] | None = Field(default=None, min_length=1, max_length=3)

    @model_validator(mode='after')
    def validate_edit(self):
        if '\x00' in self.title:
            raise ValueError('Invalid title')
        self.title.encode('utf-8')
        if 'documents' in self.model_fields_set:
            if not self.documents or self.document_source_id is not None:
                raise ValueError('Choose an existing set or an upload')
            _validate_upload(self.documents)
        elif self.document_source_id is None and self.use_memory:
            raise ValueError('Memory choice needs a document')
        return self


class Document(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    name: str
    pages: int = Field(ge=1, le=MAX_PAGES)


class Chunk(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    page: int = Field(ge=1)
    text: str = Field(min_length=1)
    embedding: list[float] = Field(min_length=1536, max_length=1536)


class IndexedDocument(Document):
    chunks: list[Chunk] = Field(min_length=1)

    @model_validator(mode='after')
    def source_pages(self):
        for chunk in self.chunks:
            if chunk.page > self.pages or not chunk.text.strip() or '\x00' in chunk.text:
                raise ValueError('Invalid indexed chunk')
            chunk.text.encode('utf-8')
        return self


_INDEX = TypeAdapter(list[IndexedDocument])


class Item(_PresetFields):
    model_config = ConfigDict(str_strip_whitespace=False)  # Preserve legacy profile text.
    id: str
    documents: list[Document] | None = None
    use_memory: bool | None = None


class Selection(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    expected_version: str = Field(pattern=r'^[0-9a-fA-F]{64}$')


class Generated(BaseModel):
    persona: str = Field(min_length=1, max_length=2000)


class Library(BaseModel):
    profile: ProfileResponse
    items: list[Item]


def _error(status, message):
    return HTTPException(status, message, headers=PRIVATE)


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('Duplicate field')
    return data


def _parse(model, body, length):
    oversized = max(length, len(body)) > MAX_BODY_BYTES
    try:
        data = json.loads(body, object_pairs_hook=_unique_fields)
    except (ValueError, TypeError, RecursionError):
        if oversized:
            raise _error(413, 'Instruction request too large') from None
        raise _error(422, 'Invalid instruction request') from None
    if oversized and not (isinstance(data, dict) and 'documents' in data):
        raise _error(413, 'Instruction request too large')
    return model.model_validate(data)


async def _read(request, model):
    # Read only after authentication. FastAPI's default validation errors echo inputs.
    limit = MAX_UPLOAD_BYTES if model in (Draft, Preset, Edit) else MAX_BODY_BYTES
    try:
        length = int(request.headers.get('content-length', '0'))
        if length < 0:
            raise ValueError()
        if length > limit:
            raise _error(413, 'Instruction request too large')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > limit:
                raise _error(413, 'Instruction request too large')
            body.extend(chunk)
        if len(body) > MAX_BODY_BYTES:
            return await run_in_threadpool(_parse, model, body, length)
        return _parse(model, body, length)
    except (ValueError, TypeError, RecursionError):
        raise _error(422, 'Invalid instruction request') from None


def _schema(model):
    schema = model.model_json_schema()
    if 'documents' in schema['properties']:
        # Inline the upload schema: nested $defs references are relative to OpenAPI root.
        schema['properties']['documents'] = {'type': 'array', 'minItems': 1, 'maxItems': 3,
                                               'items': schema.pop('$defs')['PDF']}
        schema['properties']['use_memory'] = {'type': 'boolean'}
        if model is Edit:
            schema['if'] = {'required': ['documents']}
            schema['then'] = {'properties': {'document_source_id': {'type': 'null'}}}
        else:
            schema['dependentRequired'] = {'documents': ['use_memory'], 'use_memory': ['documents']}
    return {'requestBody': {'required': True, 'content': {'application/json': {'schema': schema}}}}


def _profile(conn, user_id, *, writing=True):
    # Lock the same users row as PATCH /profile. This serializes quota checks,
    # backup + selection and deletion, including when the library is empty.
    lock = 'FOR UPDATE' if writing else 'FOR SHARE'
    row = conn.execute(f'SELECT {PROFILE_COLUMNS} FROM users WHERE user_id=%s {lock}',
                       (user_id,)).fetchone()
    if not row:
        raise _error(404, 'User not found')
    return profile_snapshot(row)


def _items(conn, user_id):
    items = conn.execute('''SELECT CAST(id AS TEXT) AS id, title, user_name, robot_name,
        purpose, additional, persona FROM instruction_presets
        WHERE user_id=%s ORDER BY created_at DESC, id DESC''', (user_id,)).fetchall()
    if items:
        by_id = {item['id']: item for item in items}
        rows = conn.execute('''SELECT CAST(d.preset_id AS TEXT) AS preset_id, d.name, d.pages, d.use_memory
            FROM instruction_documents d JOIN instruction_presets p ON p.id=d.preset_id
            WHERE p.user_id=%s ORDER BY d.preset_id, d.doc_index''', (user_id,)).fetchall()
        for row in rows:
            item = by_id[row['preset_id']]
            item.setdefault('documents', []).append({'name': row['name'], 'pages': row['pages']})
            item['use_memory'] = bool(row['use_memory'])
    return items


def active_documents(conn, user_id, profile=None):
    """Resolve live document scope. A stale caller snapshot must not select old files."""
    if profile is not None and profile.get('user_id', user_id) != user_id:
        return None
    rows = conn.execute('''SELECT CAST(p.id AS TEXT) AS preset_id, p.user_name, p.robot_name, p.persona,
        d.name, d.pages, d.use_memory
        FROM users u JOIN instruction_presets p ON p.user_id=u.user_id
            AND p.user_name=u.user_name AND p.robot_name=u.robot_name AND p.persona=u.persona
        JOIN instruction_documents d ON d.preset_id=p.id
        WHERE u.user_id=%s ORDER BY d.doc_index''', (user_id,)).fetchall()
    if not rows or (profile is not None and not all(profile.get(k) == rows[0][k] for k in PROFILE_FIELDS)):
        return None
    return {'preset_id': rows[0]['preset_id'], 'use_memory': bool(rows[0]['use_memory']),
            'documents': [{'name': row['name'], 'pages': row['pages']} for row in rows]}


def _same_profile(left, right):
    return all(left[key] == right[key] for key in PROFILE_FIELDS)


def _find(items, preset_id):
    for item in items:
        if item['id'] == preset_id:
            return item
    raise _error(404, 'Instruction not found')


def _insert(conn, user_id, values):
    item = {'id': str(uuid4()), **values}
    conn.execute('''INSERT INTO instruction_presets
        (id, user_id, title, user_name, robot_name, purpose, additional, persona)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s)''',
        (item['id'], user_id, item['title'], item['user_name'], item['robot_name'],
         item['purpose'], item['additional'], item['persona']))
    return item


def _store_documents(conn, item, sources, use_memory, indexed):
    item['documents'] = []
    item['use_memory'] = use_memory
    for i, doc in enumerate(indexed):
        conn.execute('''INSERT INTO instruction_documents
            (preset_id, doc_index, name, pages, source_sha256, use_memory)
            VALUES (%s,%s,%s,%s,%s,%s)''', (item['id'], i, doc.name, doc.pages, sources[i][1], use_memory))
        item['documents'].append({'name': doc.name, 'pages': doc.pages})
        for j, chunk in enumerate(doc.chunks):
            vector = json.dumps(chunk.embedding, separators=(',', ':'), allow_nan=False)
            conn.execute('''INSERT INTO instruction_document_chunks
                (preset_id, doc_index, chunk_index, page, text, embedding)
                VALUES (%s,%s,%s,%s,%s,%s)''', (item['id'], i, j, chunk.page, chunk.text, vector))


def _stored_sources(conn, item):
    if 'documents' not in item:
        return []
    rows = conn.execute('''SELECT name, source_sha256 FROM instruction_documents
        WHERE preset_id=%s ORDER BY doc_index''', (item['id'],)).fetchall()
    return [(row['name'], row['source_sha256']) for row in rows]


def _save(get_conn, user_id, value, sources, use_memory, indexed=None):
    # Preflight and final write use the same checks. No connection or user lock
    # is held while the external document indexer runs.
    with get_conn() as conn:
        profile = _profile(conn, user_id)
        items = _items(conn, user_id)
        for item in items:
            if _same_profile(item, value):
                if (all(item[k] == v for k, v in value.items()) and item.get('use_memory') == use_memory
                        and _stored_sources(conn, item) == sources):
                    return item  # A retry after the original response was lost.
                raise _error(409, 'Instruction already saved')
        if sources and _same_profile(profile, value):
            # Saving alone must never turn on document retrieval or change memory scope.
            raise _error(409, 'Instruction matches the active profile')
        if len(items) >= MAX_PRESETS:
            raise _error(429, 'Instruction library full')
        if sources and indexed is None:
            return None
        item = _insert(conn, user_id, value)
        if sources:
            _store_documents(conn, item, sources, use_memory, indexed)
        return item


def _activate(conn, user_id, profile, items, chosen):
    if (profile['profile_complete'] and not _same_profile(profile, chosen)
            and not any(_same_profile(profile, i) for i in items)):
        if len(items) >= MAX_PRESETS + 1:
            raise _error(429, 'Instruction library full')
        previous = {k: profile[k] for k in PROFILE_FIELDS}
        # Never truncate an existing profile or overwrite it if it cannot be restored.
        if any(len(previous[k]) > (2000 if k == 'persona' else 80) for k in PROFILE_FIELDS):
            raise _error(409, 'Previous profile exceeds instruction limits')
        _insert(conn, user_id, dict(previous, title='이전 지시사항', purpose='', additional=''))
    row = conn.execute(f'''UPDATE users SET user_name=%s, robot_name=%s, persona=%s
        WHERE user_id=%s RETURNING {PROFILE_COLUMNS}''',
        (chosen['user_name'], chosen['robot_name'], chosen['persona'], user_id)).fetchone()
    return {'profile': profile_snapshot(row), 'items': _items(conn, user_id)}, profile['robot_name'] != row['robot_name']


def _apply(get_conn, user_id, preset_id, selection):
    with get_conn() as conn:
        profile = _profile(conn, user_id)
        if profile['version'] != selection.expected_version.lower():
            raise _error(409, 'Profile changed; reload')
        items = _items(conn, user_id)
        chosen = _find(items, preset_id)
        if _same_profile(profile, chosen):
            return {'items': items, 'profile': profile}, False
        return _activate(conn, user_id, profile, items, chosen)


def _edit(get_conn, user_id, edit, indexed=None):
    # The same user lock and ownership checks run again after any new PDF upload.
    with get_conn() as conn:
        profile = _profile(conn, user_id)
        if profile['version'] != edit.expected_version.lower():
            raise _error(409, 'Profile changed; reload')
        items = _items(conn, user_id)
        source = _find(items, edit.source_id) if edit.source_id else None
        if source is None:
            if any(_same_profile(profile, i) for i in items):
                raise _error(409, 'Active instruction changed; reload')
            if len(items) >= MAX_PRESETS:
                raise _error(429, 'Instruction library full')
        if edit.document_source_id and not _find(items, edit.document_source_id).get('documents'):
            raise _error(409, 'Document source has no documents')

        value = edit.model_dump(include={*PROFILE_FIELDS, 'title'})
        if any(i is not source and _same_profile(i, value) for i in items):
            raise _error(409, 'Instruction already saved')
        if edit.documents and indexed is None:
            return None

        # Rotate the ID even for document-only edits. Old session scopes and
        # concurrent edits must not resolve a different PDF behind the old ID.
        value.update(purpose=source['purpose'] if source else '',
                     additional=source['additional'] if source else '')
        item = _insert(conn, user_id, value)
        if edit.document_source_id:
            conn.execute('''INSERT INTO instruction_documents
                (preset_id, doc_index, name, pages, source_sha256, use_memory)
                SELECT %s, doc_index, name, pages, source_sha256, %s
                FROM instruction_documents WHERE preset_id=%s''',
                (item['id'], edit.use_memory, edit.document_source_id))
            conn.execute('''INSERT INTO instruction_document_chunks
                (preset_id, doc_index, chunk_index, page, text, embedding)
                SELECT %s, doc_index, chunk_index, page, text, embedding
                FROM instruction_document_chunks WHERE preset_id=%s''',
                (item['id'], edit.document_source_id))
        elif edit.documents:
            sources = [(doc.name, doc._digest) for doc in edit.documents]
            _store_documents(conn, item, sources, edit.use_memory, indexed)
        if source:
            conn.execute('DELETE FROM instruction_presets WHERE user_id=%s AND id=%s',
                         (user_id, source['id']))
        return _activate(conn, user_id, profile, items, item)


def create_router(get_conn, authenticate, generate, index_documents=None, *, on_rename=None):
    pending: set[str] = set()
    pending_lock = Lock()

    @contextmanager
    def processing(user_id):
        with pending_lock:
            if user_id in pending:
                raise _error(429, 'Instruction processing already in progress')
            pending.add(user_id)
        try:
            yield
        finally:
            with pending_lock:
                pending.discard(user_id)

    def private(response: Response):
        response.headers.update(PRIVATE)

    async def index_upload(documents):
        if index_documents is None:
            raise _error(503, 'Document indexing unavailable')
        raw = await index_documents([doc.model_dump() for doc in documents])
        try:
            indexed = _INDEX.validate_python(raw, strict=True)
            if ([doc.name for doc in indexed] != [doc.name for doc in documents]
                    or sum(doc.pages for doc in indexed) > MAX_PAGES):
                raise ValueError('Mismatched document index')
            return indexed
        except ValueError:
            raise _error(502, 'Invalid document index') from None

    router = APIRouter(prefix='/users/{user_id}/instructions', tags=['users'],
                       dependencies=[Depends(authenticate), Depends(private)])

    @router.get('', response_model=Library, response_model_exclude_unset=True)
    def get_library(user_id: str):
        with get_conn() as conn:
            profile = _profile(conn, user_id, writing=False)
            return {'profile': profile, 'items': _items(conn, user_id)}

    @router.post('/generate', response_model=Generated, openapi_extra=_schema(Draft))
    async def generate_draft(user_id: str, request: Request):
        draft = await _read(request, Draft)
        # No DB transaction or stored profile text is passed to the generator.
        with processing(user_id):
            persona = await generate(**draft.model_dump(exclude_unset=True))
            if not isinstance(persona, str) or not 1 <= len(persona.strip()) <= 2000 or '\x00' in persona:
                raise _error(502, 'Invalid generated instruction')
            return {'persona': persona.strip()}

    @router.post('', response_model=Item, response_model_exclude_unset=True, openapi_extra=_schema(Preset))
    async def save_preset(user_id: str, request: Request):
        preset = await _read(request, Preset)
        value = preset.model_dump(exclude={'documents', 'use_memory'})
        if not preset.documents:
            return await run_in_threadpool(_save, get_conn, user_id, value, [], None)
        with processing(user_id):
            sources = [(doc.name, doc._digest) for doc in preset.documents]
            args = get_conn, user_id, value, sources, preset.use_memory
            existing = await run_in_threadpool(_save, *args)
            if existing is not None:
                return existing
            indexed = await index_upload(preset.documents)
            return await run_in_threadpool(_save, *args, indexed)

    @router.post('/edit', response_model=Library, response_model_exclude_unset=True,
                 openapi_extra=_schema(Edit))
    async def edit_preset(user_id: str, request: Request, background: BackgroundTasks):
        edit = await _read(request, Edit)
        with processing(user_id):
            saved = await run_in_threadpool(_edit, get_conn, user_id, edit)
            if saved is None:
                indexed = await index_upload(edit.documents)
                saved = await run_in_threadpool(_edit, get_conn, user_id, edit, indexed)
        result, renamed = saved
        if renamed and on_rename:
            background.add_task(on_rename, user_id)
        return result

    @router.post('/{preset_id}/apply', response_model=Library, response_model_exclude_unset=True,
                 openapi_extra=_schema(Selection))
    async def apply_preset(user_id: str, preset_id: str, request: Request, background: BackgroundTasks):
        selection = await _read(request, Selection)
        result, renamed = await run_in_threadpool(_apply, get_conn, user_id, preset_id, selection)
        if renamed and on_rename:
            background.add_task(on_rename, user_id)
        return result

    @router.delete('/{preset_id}', response_model=Library, response_model_exclude_unset=True)
    def delete_preset(user_id: str, preset_id: str):
        with get_conn() as conn:
            profile = _profile(conn, user_id)
            target = _find(_items(conn, user_id), preset_id)
            if _same_profile(profile, target):
                raise _error(409, 'Cannot delete active instruction')
            conn.execute('DELETE FROM instruction_presets WHERE user_id=%s AND id=%s',
                         (user_id, preset_id))
            return {'profile': profile, 'items': _items(conn, user_id)}

    return router
