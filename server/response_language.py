"""Per-account reply language. Temporary language changes never call this API."""
import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool


Language = Literal['ko', 'ja', 'en', 'zh', 'auto']
MAX_BODY_BYTES = 1024
MAX_VERSION = 2**53 - 1  # Shared with JavaScript clients.
COLUMNS = 'response_language, response_language_version AS version'


class LanguageEdit(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    response_language: Language
    expected_version: int = Field(ge=0, le=MAX_VERSION)


class LanguageState(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    response_language: Language
    version: int = Field(ge=0, le=MAX_VERSION)


def _unique_fields(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError('duplicate field')
    return data


async def _read_edit(request: Request) -> LanguageEdit:
    # Like profile edits, authenticate before reading a bounded body. Never echo inputs.
    try:
        length = int(request.headers.get('content-length', '0'))
        if length < 0:
            raise ValueError()
        if length > MAX_BODY_BYTES:
            raise HTTPException(413, 'Language request too large')
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > MAX_BODY_BYTES:
                raise HTTPException(413, 'Language request too large')
            body.extend(chunk)
        return LanguageEdit.model_validate(json.loads(body, object_pairs_hook=_unique_fields))
    except (ValueError, TypeError, RecursionError):
        raise HTTPException(422, 'Invalid response language request') from None


def _save(get_conn, user_id, edit):
    # The version check and increment must be one statement across devices.
    with get_conn() as conn:
        row = conn.execute(f'''
            UPDATE users SET response_language=%s,
                response_language_version=response_language_version+1
            WHERE user_id=%s AND response_language_version=%s
                AND response_language_version < {MAX_VERSION}
            RETURNING {COLUMNS}
        ''', (edit.response_language, user_id, edit.expected_version)).fetchone()
        if row is None:
            if conn.execute('SELECT 1 FROM users WHERE user_id=%s', (user_id,)).fetchone() is None:
                raise HTTPException(404, 'User not found')
            raise HTTPException(409, 'Response language changed; reload')
        return LanguageState.model_validate(row)


def create_router(get_conn, authenticate):
    router = APIRouter(prefix='/users/{user_id}/response-language', tags=['users'],
                       dependencies=[Depends(authenticate)])

    @router.get('', response_model=LanguageState)
    def get_language(user_id: str, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        with get_conn() as conn:
            row = conn.execute(f'SELECT {COLUMNS} FROM users WHERE user_id=%s', (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, 'User not found')
        return LanguageState.model_validate(row)

    @router.put('', response_model=LanguageState, openapi_extra={
        'requestBody': {'required': True, 'content': {'application/json': {
            'schema': LanguageEdit.model_json_schema()}}}})
    async def set_language(user_id: str, request: Request, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        edit = await _read_edit(request)
        return await run_in_threadpool(_save, get_conn, user_id, edit)

    return router
