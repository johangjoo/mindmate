"""Opt-in Web Push for durable task notices; no task text leaves this service.

The dispatch receipt is committed before network I/O. Uncertain outcomes are
terminal, so restart/timeout cannot accidentally repeat a push. Provider
acceptance is not evidence that a phone displayed or a person read it.
"""
from __future__ import annotations

import base64
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import http.client
import importlib.util
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictStr


MAX_ACTIVE_SUBSCRIPTIONS = 20
MAX_BATCH = 20
CONNECT_TIMEOUT = 3
READ_TIMEOUT = 5
NETWORK_BUDGET = 8
_DNS_SLOTS = threading.BoundedSemaphore(2)
_EXACT_HOSTS = {'fcm.googleapis.com', 'updates.push.services.mozilla.com'}
_PROVIDER_SUFFIXES = ('.push.apple.com', '.notify.windows.com')
_B64 = re.compile(r'^[A-Za-z0-9_-]+={0,2}$')
_NOTICE_ID = re.compile(r'^[a-f0-9]{32}$')


class PushConfigurationError(ValueError):
    pass


class PushExpired(ValueError):
    pass


@dataclass(frozen=True)
class PushSettings:
    private_key: object
    public_key: str
    subject: str


def _enabled():
    return os.environ.get('MINDMATE_WEB_PUSH_ENABLED', '').strip().lower() in {'1', 'true', 'yes'}


def load_settings():
    """Read an externally provisioned PEM; never generate or print private keys."""
    if not _enabled():
        raise PushConfigurationError('disabled')
    if not importlib.util.find_spec('pywebpush') or not importlib.util.find_spec('py_vapid'):
        raise PushConfigurationError('dependency_missing')
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    filename = os.environ.get('MINDMATE_WEB_PUSH_VAPID_PRIVATE_KEY_FILE', '').strip()
    if not filename:
        raise PushConfigurationError('key_missing')
    subject = os.environ.get('MINDMATE_WEB_PUSH_VAPID_SUBJECT', '').strip()
    if (len(subject) > 300 or any(ord(c) < 33 for c in subject)
            or not (re.fullmatch(r'mailto:[^@\s]+@[^@\s]+\.[^@\s]+', subject)
                    or re.fullmatch(r'https://[A-Za-z0-9.-]+(?:/[^\s]*)?', subject))):
        raise PushConfigurationError('subject_invalid')
    try:
        path = Path(filename)
        if not path.is_absolute() or not 1 <= path.stat().st_size <= 16384:
            raise ValueError('Invalid private key file')
        key = serialization.load_pem_private_key(path.read_bytes(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ValueError('VAPID requires a P-256 key')
        public = key.public_key().public_bytes(serialization.Encoding.X962,
                                              serialization.PublicFormat.UncompressedPoint)
    except (OSError, ValueError, TypeError):
        raise PushConfigurationError('key_invalid') from None
    return PushSettings(key, base64.urlsafe_b64encode(public).rstrip(b'=').decode('ascii'), subject)


def schema_ready(conn):
    row = conn.execute("""SELECT to_regclass('web_push_subscriptions') IS NOT NULL
        AND to_regclass('web_push_attempts') IS NOT NULL
        AND to_regclass('task_mobile_notices') IS NOT NULL AS ready""").fetchone()
    if not row or not row['ready']:
        return False
    conn.execute('''SELECT subscription_id,user_id,endpoint,endpoint_hash,p256dh,auth,active,revision,
        created_at,updated_at,released_at,deactivated_at FROM web_push_subscriptions LIMIT 0''')
    conn.execute('SELECT notice_id,subscription_id,state,claimed_at,finished_at,http_status FROM web_push_attempts LIMIT 0')
    conn.execute('''SELECT notice_id,user_id,task_id,task_version,created_at,available_at,send_before_at,
        expires_at,seen_at,dismissed_at FROM task_mobile_notices LIMIT 0''')
    return True


def _bound_queries(conn):
    conn.execute("SET LOCAL statement_timeout='5000ms'")
    conn.execute("SET LOCAL lock_timeout='1500ms'")


def preflight(get_conn):
    """Safe local diagnostics, without endpoint/key-path/owner disclosure or I/O."""
    state = dict(enabled=False, reason='disabled', public_key=None, schema_ready=False,
                 key_ready=False, active_subscriptions=0)
    try:
        settings = load_settings()
        state.update(key_ready=True)
    except PushConfigurationError as exc:
        state['reason'] = str(exc)
        settings = None
    try:
        with get_conn() as conn:
            _bound_queries(conn)
            state['schema_ready'] = schema_ready(conn)
            if state['schema_ready']:
                state['active_subscriptions'] = conn.execute('''SELECT COUNT(*) AS total
                    FROM web_push_subscriptions WHERE active AND released_at IS NULL''').fetchone()['total']
    except Exception:
        # Diagnostics deliberately do not print database/endpoint/key contents.
        state['reason'] = 'database_unavailable'
        return state
    if settings and state['schema_ready']:
        state.update(enabled=True, reason='ready', public_key=settings.public_key)
    elif settings:
        state['reason'] = 'schema_missing'
    return state


def validate_endpoint(endpoint):
    if (not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 2048
            or any(ord(c) <= 32 or ord(c) >= 127 for c in endpoint) or '\\' in endpoint):
        raise ValueError('Invalid push endpoint')
    try:
        parsed = urlsplit(endpoint)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError('Invalid push endpoint') from None
    if (parsed.scheme != 'https' or not host or parsed.username is not None or parsed.password is not None
            or parsed.fragment or port not in (None, 443) or not parsed.path or parsed.path == '/'):
        raise ValueError('Invalid push endpoint')
    host = host.lower()
    if not re.fullmatch(r'[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?', host):
        raise ValueError('Unsupported push provider')
    if host not in _EXACT_HOSTS and not any(host.endswith(suffix) and len(host) > len(suffix)
                                           for suffix in _PROVIDER_SUFFIXES):
        raise ValueError('Unsupported push provider')
    return urlunsplit(('https', host, parsed.path, parsed.query, ''))


def _decode_key(value, length):
    if not isinstance(value, str) or not _B64.fullmatch(value):
        raise ValueError('Invalid push encryption key')
    try:
        raw = base64.b64decode(value + '=' * (-len(value) % 4), altchars=b'-_', validate=True)
    except (ValueError, TypeError):
        raise ValueError('Invalid push encryption key') from None
    if len(raw) != length or base64.urlsafe_b64encode(raw).decode().rstrip('=') != value.rstrip('='):
        raise ValueError('Invalid push encryption key')
    return raw


def validate_subscription(endpoint, keys):
    endpoint = validate_endpoint(endpoint)
    if not isinstance(keys, dict) or set(keys) != {'p256dh', 'auth'}:
        raise ValueError('Invalid push encryption keys')
    from cryptography.hazmat.primitives.asymmetric import ec
    public, auth = _decode_key(keys['p256dh'], 65), _decode_key(keys['auth'], 16)
    if public[0] != 4:
        raise ValueError('Invalid push public key')
    try:
        ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), public)
    except ValueError:
        raise ValueError('Invalid push public key') from None
    return dict(endpoint=endpoint, p256dh=base64.urlsafe_b64encode(public).rstrip(b'=').decode(),
                auth=base64.urlsafe_b64encode(auth).rstrip(b'=').decode())


def endpoint_hash(endpoint):
    return sha256(endpoint.encode('ascii')).hexdigest()


class SubscriptionKeys(BaseModel):
    model_config = ConfigDict(extra='forbid')
    p256dh: StrictStr = Field(min_length=87, max_length=88)
    auth: StrictStr = Field(min_length=22, max_length=24)


class EndpointRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    endpoint: StrictStr = Field(min_length=1, max_length=2048)


class SubscriptionRequest(EndpointRequest):
    keys: SubscriptionKeys


def _endpoint_from_request(endpoint):
    try:
        return validate_endpoint(endpoint)
    except ValueError:
        raise HTTPException(422, 'Invalid or unsupported push subscription') from None


def create_router(get_conn, authenticate):
    router = APIRouter(prefix='/users/{user_id}', tags=['web-push'], dependencies=[Depends(authenticate)])

    @router.get('/push-config')
    def config(user_id: str):
        state = preflight(get_conn)
        return {key:state[key] for key in ('enabled', 'public_key')}

    @router.post('/push-subscriptions')
    def subscribe(user_id: str, value: SubscriptionRequest):
        if not preflight(get_conn)['enabled']:
            raise HTTPException(503, 'Web Push is not configured')
        try:
            subscription = validate_subscription(value.endpoint, value.keys.model_dump())
        except ValueError:
            raise HTTPException(422, 'Invalid or unsupported push subscription') from None
        digest = endpoint_hash(subscription['endpoint'])
        with get_conn() as conn:
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user_id,))
            # Serialize only this opaque endpoint across simultaneous users.
            conn.execute('SELECT pg_advisory_xact_lock(hashtextextended(%s,0))', ('webpush:' + digest,))
            row = conn.execute('''SELECT * FROM web_push_subscriptions
                WHERE endpoint_hash=%s AND released_at IS NULL FOR UPDATE''', (digest,)).fetchone()
            if row and row['user_id'] != user_id:
                raise HTTPException(409, 'Push subscription must be released before registering again')
            active = conn.execute('''SELECT COUNT(*) AS total FROM web_push_subscriptions
                WHERE user_id=%s AND active AND released_at IS NULL''', (user_id,)).fetchone()['total']
            if active >= MAX_ACTIVE_SUBSCRIPTIONS and not (row and row['active']):
                raise HTTPException(409, 'Push subscription limit reached')
            if row:
                if not row['active'] or any(row[key] != subscription[key] for key in ('p256dh','auth')):
                    conn.execute('''UPDATE web_push_subscriptions SET p256dh=%s,auth=%s,active=TRUE,
                        deactivated_at=NULL,revision=revision+1,updated_at=NOW() WHERE subscription_id=%s''',
                        (subscription['p256dh'], subscription['auth'], row['subscription_id']))
            else:
                conn.execute('''INSERT INTO web_push_subscriptions
                    (subscription_id,user_id,endpoint,endpoint_hash,p256dh,auth)
                    VALUES(%s,%s,%s,%s,%s,%s)''', (uuid4().hex,user_id,subscription['endpoint'],digest,
                                                subscription['p256dh'],subscription['auth']))
        return {'subscribed':True}

    @router.delete('/push-subscriptions')
    def unsubscribe(user_id: str, value: EndpointRequest):
        endpoint = _endpoint_from_request(value.endpoint)
        with get_conn() as conn:
            if not schema_ready(conn):
                return {'subscribed':False}
            conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE', (user_id,))
            conn.execute('''UPDATE web_push_subscriptions SET active=FALSE,released_at=NOW(),
                deactivated_at=COALESCE(deactivated_at,NOW()),updated_at=NOW(),revision=revision+1
                WHERE user_id=%s AND endpoint_hash=%s AND released_at IS NULL''',
                (user_id,endpoint_hash(endpoint)))
        return {'subscribed':False}

    @router.post('/push-subscription-status')
    def status(user_id: str, value: EndpointRequest):
        endpoint = _endpoint_from_request(value.endpoint)
        with get_conn() as conn:
            if not schema_ready(conn):
                return {'subscribed':False}
            row = conn.execute('''SELECT active FROM web_push_subscriptions
                WHERE user_id=%s AND endpoint_hash=%s AND released_at IS NULL''',
                (user_id,endpoint_hash(endpoint))).fetchone()
        return {'subscribed':bool(row and row['active'])}

    return router


def _public_addresses(host):
    addresses = []
    for entry in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        address = entry[4][0]
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            raise ValueError('Invalid push provider address') from None
        if not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise ValueError('Push provider resolved to a non-public address')
        if address not in addresses:
            addresses.append(address)
    if not addresses:
        raise ValueError('Push provider resolution failed')
    return addresses


def _resolve_addresses(host, timeout=2):
    # getaddrinfo has no portable per-call timeout. Bound waiting and the number
    # of outstanding OS resolvers without leaving non-daemon shutdown blockers.
    if not _DNS_SLOTS.acquire(blocking=False):
        raise TimeoutError('Push resolver busy')
    result = queue.Queue(maxsize=1)
    def resolve():
        try:
            result.put((True,_public_addresses(host)))
        except Exception:
            result.put((False,None))
        finally:
            _DNS_SLOTS.release()
    threading.Thread(target=resolve,daemon=True,name='web-push-dns').start()
    try:
        success,addresses = result.get(timeout=timeout)
    except queue.Empty:
        raise TimeoutError('Push resolution timed out') from None
    if not success:
        raise ValueError('Push provider resolution failed')
    return addresses


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connect only to the validated IP; TLS still authenticates original host."""
    def __init__(self, host, address, deadline):
        super().__init__(host, port=443, timeout=READ_TIMEOUT, context=ssl.create_default_context())
        self.address = address
        self.deadline = deadline

    def remaining(self, maximum=READ_TIMEOUT):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Push request budget exceeded')
        return min(remaining,maximum)

    def connect(self):
        raw = socket.create_connection((self.address, 443), timeout=self.remaining(CONNECT_TIMEOUT))
        try:
            raw.settimeout(self.remaining())
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
            self.sock.settimeout(self.remaining())
        except BaseException:
            raw.close()
            raise

    def abort(self):
        # Socket shutdown interrupts a slow/dripping response even when the
        # HTTP parser has made a file wrapper that also holds the socket open.
        sock = self.sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.close()


def notification_payload(notice_id):
    if not isinstance(notice_id, str) or not _NOTICE_ID.fullmatch(notice_id):
        raise ValueError('Invalid notice identifier')
    return {'title':'MindMate 알림', 'body':'확인할 일정이 있습니다', 'notice_id':notice_id}


def send_notification(subscription, notice, settings, *, clock=None):
    """One encrypted HTTP request; no redirects, proxies, retry, or response logs."""
    from py_vapid import Vapid
    from pywebpush import WebPusher
    clock = clock or (lambda:datetime.now(timezone.utc))
    deadline = time.monotonic() + NETWORK_BUDGET
    endpoint = validate_endpoint(subscription['endpoint'])
    parsed = urlsplit(endpoint)
    addresses = _resolve_addresses(parsed.hostname)
    if clock() >= notice['send_before_at']:
        raise PushExpired('Push window ended')
    payload = json.dumps(notification_payload(notice['notice_id']), ensure_ascii=False).encode('utf-8')
    information = {'endpoint':endpoint, 'keys':{k:subscription[k] for k in ('p256dh','auth')}}
    encrypted = WebPusher(information, verbose=False).encode(payload, content_encoding='aes128gcm')['body']
    now = clock()
    headers = Vapid(private_key=settings.private_key).sign({'aud':'https://' + parsed.hostname,
                'sub':settings.subject, 'exp':int(now.timestamp()) + 3600})
    headers.update({'Content-Encoding':'aes128gcm', 'Content-Type':'application/octet-stream',
                    'TTL':'0', 'Urgency':'high', 'Topic':notice['notice_id']})
    conn = _PinnedHTTPSConnection(parsed.hostname, addresses[0],deadline)
    timer = threading.Timer(max(0.001,deadline-time.monotonic()),conn.abort)
    timer.daemon = True
    timer.start()
    try:
        conn.connect()
        if clock() >= notice['send_before_at']:
            raise PushExpired('Push window ended')
        path = parsed.path + ('?' + parsed.query if parsed.query else '')
        conn.sock.settimeout(conn.remaining())
        conn.request('POST', path, body=encrypted, headers=headers)
        conn.sock.settimeout(conn.remaining())
        response = conn.getresponse()
        # The response body is unnecessary and can contain subscription tokens.
        return response.status
    finally:
        timer.cancel()
        conn.close()


def _finish(conn, notice_id, subscription_id, state, now, http_status=None):
    conn.execute('''UPDATE web_push_attempts SET state=%s,finished_at=%s,http_status=%s
        WHERE notice_id=%s AND subscription_id=%s''', (state,now,http_status,notice_id,subscription_id))


def run_push_once(get_conn, *, now=None, send_fn=None, max_batch=MAX_BATCH, max_attempts=2,
                  stop_event=None, after_cursor=None):
    """Claim and dispatch a bounded batch. A claimed/unknown attempt is never retried."""
    from server.task_notices import current_notice, robot_is_speaking
    stats = dict(considered=0, claimed=0, sent=0, unknown=0, failed=0, skipped=0, expired=0,next_cursor=None)
    if stop_event and stop_event.is_set():
        return stats
    if not preflight(get_conn)['enabled']:
        return stats
    settings = load_settings()
    clock = (lambda:now) if now is not None else (lambda:datetime.now(timezone.utc))
    max_batch = max(1, min(int(max_batch), 100))
    cursor_date,cursor_notice,cursor_subscription = after_cursor or (None,'','')
    with get_conn() as conn:
        _bound_queries(conn)
        candidates = conn.execute('''SELECT n.notice_id,n.user_id,n.send_before_at,s.subscription_id
            FROM task_mobile_notices n JOIN web_push_subscriptions s ON s.user_id=n.user_id
            JOIN future_tasks t ON t.task_id=n.task_id AND t.user_id=n.user_id
            WHERE s.active AND s.released_at IS NULL AND t.status='pending'
              AND n.available_at>=s.created_at AND n.available_at<=%s AND n.send_before_at>%s
              AND (%s::timestamptz IS NULL OR (n.send_before_at,n.notice_id,s.subscription_id)>(%s,%s,%s))
              AND NOT EXISTS(SELECT 1 FROM web_push_attempts a
                  JOIN task_mobile_notices prior ON prior.notice_id=a.notice_id
                  WHERE a.subscription_id=s.subscription_id AND prior.user_id=n.user_id
                    AND prior.task_id=n.task_id AND prior.due_date=n.due_date
                    AND prior.due_time IS NOT DISTINCT FROM n.due_time AND prior.timezone=n.timezone)
            ORDER BY n.send_before_at,n.notice_id,s.subscription_id LIMIT %s''',
            (clock(),clock(),cursor_date,cursor_date,cursor_notice,cursor_subscription,max_batch)).fetchall()
    for candidate in candidates:
        if stats['claimed'] >= max(0,int(max_attempts)) or (stop_event and stop_event.is_set()):
            break
        stats['considered'] += 1
        stats['next_cursor'] = (candidate['send_before_at'],candidate['notice_id'],candidate['subscription_id'])
        user_id, notice_id, subscription_id = (candidate[key] for key in ('user_id','notice_id','subscription_id'))
        with get_conn() as conn:
            _bound_queries(conn)
            if not conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,)).fetchone():
                continue
            sub = conn.execute('''SELECT * FROM web_push_subscriptions
                WHERE user_id=%s AND subscription_id=%s FOR UPDATE''',(user_id,subscription_id)).fetchone()
            notice = current_notice(conn,user_id,notice_id,now=clock(),for_send=True)
            if not sub or not sub['active'] or sub['released_at'] or not notice:
                continue
            # Recheck under the user lock. A title-only edit can create another
            # notice version for the same scheduled occurrence.
            claim = conn.execute('''INSERT INTO web_push_attempts(notice_id,subscription_id,state,claimed_at)
                SELECT %s,%s,'claimed',%s WHERE NOT EXISTS (
                    SELECT 1 FROM web_push_attempts a JOIN task_mobile_notices prior ON prior.notice_id=a.notice_id
                    WHERE a.subscription_id=%s AND prior.user_id=%s AND prior.task_id=%s
                      AND prior.due_date=%s AND prior.due_time IS NOT DISTINCT FROM %s AND prior.timezone=%s)
                ON CONFLICT DO NOTHING RETURNING notice_id''', (notice_id,subscription_id,clock(),subscription_id,
                    user_id,notice['task_id'],notice['due_date'],notice['due_time'],notice['timezone'])).fetchone()
            revision = sub['revision']
        if not claim:
            continue
        stats['claimed'] += 1
        # Separate committed receipt above prevents a crash after transmission
        # from causing a repeated send. Keep user/subscription lock through I/O
        # so a task edit, cancellation or logout cannot race the final check.
        with get_conn() as conn:
            _bound_queries(conn)
            owner = conn.execute('SELECT user_id FROM users WHERE user_id=%s FOR UPDATE',(user_id,)).fetchone()
            sub = conn.execute('''SELECT * FROM web_push_subscriptions
                WHERE user_id=%s AND subscription_id=%s FOR UPDATE''',(user_id,subscription_id)).fetchone()
            claimed_notice = notice
            notice = current_notice(conn,user_id,notice_id,now=clock(),for_send=True) if owner else None
            if (not sub or not sub['active'] or sub['released_at'] or sub['revision'] != revision or not notice
                    or (stop_event and stop_event.is_set())):
                if owner and not notice and robot_is_speaking(conn,user_id,claimed_notice,clock()):
                    # This transaction has not sent anything. Let the next tick
                    # recheck after an interruption or a lost playback receipt.
                    conn.execute("""DELETE FROM web_push_attempts WHERE notice_id=%s
                        AND subscription_id=%s AND state='claimed'""",(notice_id,subscription_id))
                else:
                    _finish(conn,notice_id,subscription_id,'skipped',clock())
                stats['skipped'] += 1
                continue
            status = None
            try:
                status = (send_fn or send_notification)(sub,notice,settings,clock=clock)
                if type(status) is not int:
                    raise ValueError('Invalid provider response')
                state = 'sent' if 200 <= status < 300 else 'failed'
                if status in (404,410):
                    state = 'expired'
                    conn.execute('''UPDATE web_push_subscriptions SET active=FALSE,deactivated_at=%s,
                        updated_at=%s,revision=revision+1 WHERE subscription_id=%s''',
                        (clock(),clock(),subscription_id))
            except PushExpired:
                state = 'skipped'
            except Exception:
                # Do not log exception messages: SDK/network errors may contain
                # endpoint tokens, encrypted payloads or VAPID headers.
                state = 'unknown'
            _finish(conn,notice_id,subscription_id,state,clock(),status)
            stats[state] += 1
    return stats
