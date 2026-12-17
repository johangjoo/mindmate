"""Authenticated profile setup and edits; independent of memory extraction."""
import hashlib
import json
import re

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from starlette.concurrency import run_in_threadpool


PROFILE_FIELDS = ('user_name', 'robot_name', 'persona')
PROFILE_COLUMNS = 'user_id, user_name, robot_name, persona'
MAX_PROFILE_BODY_BYTES = 32 * 1024


class ProfileEdit(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, str_strip_whitespace=True)
    user_name: str = Field(min_length=1, max_length=80)
    robot_name: str = Field(min_length=1, max_length=80)
    persona: str = Field(min_length=1, max_length=2000)
    expected_version: str = Field(pattern=r'^[0-9a-fA-F]{64}$')

    @field_validator('expected_version', mode='before')
    @classmethod
    def exact_version(cls, value):
        if not isinstance(value, str) or not re.fullmatch(r'[0-9a-fA-F]{64}', value):
            raise ValueError('Invalid version')
        return value

    @field_validator('user_name', 'robot_name', 'persona')
    @classmethod
    def postgres_text(cls, value):
        if '\x00' in value:
            raise ValueError('Invalid text')
        value.encode('utf-8')
        return value


class ProfileResponse(BaseModel):
    user_id: str
    user_name: str | None
    robot_name: str | None
    persona: str | None
    profile_complete: bool
    version: str


def profile_snapshot(row):
    """Hash stored values, preserving legacy null/whitespace until an explicit edit."""
    fields = {name: row[name] for name in PROFILE_FIELDS}
    canonical = json.dumps(fields, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return {
        'user_id': row['user_id'],
        **fields,
        'profile_complete': all(isinstance(value, str) and bool(value.strip())
                                for value in fields.values()),
        'version': hashlib.sha256(canonical.encode('utf-8')).hexdigest(),
    }


async def read_edit(request):
    length = request.headers.get('content-length')
    if length is not None:
        try:
            count = int(length)
        except ValueError:
            raise HTTPException(422, 'Invalid profile request') from None
        if count < 0:
            raise HTTPException(422, 'Invalid profile request')
        if count > MAX_PROFILE_BODY_BYTES:
            raise HTTPException(413, 'Profile request too large')
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_PROFILE_BODY_BYTES:
            raise HTTPException(413, 'Profile request too large')
        body.extend(chunk)
    try:
        return ProfileEdit.model_validate(json.loads(body))
    except (ValueError, TypeError, ValidationError, RecursionError):
        # Do not return Pydantic's input/context fields or profile text in errors.
        raise HTTPException(422, 'Invalid profile request') from None


def create_router(get_conn, authenticate, *, on_rename=None):
    router = APIRouter(prefix='/users/{user_id}/profile', tags=['users'],
                       dependencies=[Depends(authenticate)])

    @router.get('', response_model=ProfileResponse)
    def get_profile(user_id: str, response: Response):
        response.headers['Cache-Control'] = 'private, no-store'
        with get_conn() as conn:
            row = conn.execute(f'SELECT {PROFILE_COLUMNS} FROM users WHERE user_id=%s',
                               (user_id,)).fetchone()
        if row is None:
            raise HTTPException(404, 'User not found')
        return profile_snapshot(row)

    def save_profile(user_id, value):
        with get_conn() as conn:
            row = conn.execute(f'SELECT {PROFILE_COLUMNS} FROM users WHERE user_id=%s FOR UPDATE',
                               (user_id,)).fetchone()
            if row is None:
                raise HTTPException(404, 'User not found')
            if profile_snapshot(row)['version'] != value.expected_version.lower():
                raise HTTPException(409, 'Profile changed; reload')
            updated = conn.execute(f'''UPDATE users SET user_name=%s, robot_name=%s, persona=%s
                WHERE user_id=%s RETURNING {PROFILE_COLUMNS}''',
                (value.user_name, value.robot_name, value.persona, user_id)).fetchone()
            return profile_snapshot(updated), row['robot_name'] != updated['robot_name']

    @router.patch('', response_model=ProfileResponse, openapi_extra={
        'requestBody': {'required': True, 'content': {'application/json': {
            'schema': ProfileEdit.model_json_schema()}}}})
    async def edit_profile(user_id: str, request: Request, response: Response, background: BackgroundTasks):
        response.headers['Cache-Control'] = 'private, no-store'
        value = await read_edit(request)
        result, renamed = await run_in_threadpool(save_profile, user_id, value)
        if renamed and on_rename:
            background.add_task(on_rename, user_id)
        return result

    return router
