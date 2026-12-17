"""Web Push security/transport tests; encryption is real, all network I/O mocked."""
import base64
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from server import web_push as push


NOW = datetime(2026,12,3,1,tzinfo=timezone.utc)
ENDPOINT = 'https://fcm.googleapis.com/fcm/send/synthetic-test-token'


def keys():
    public = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962,serialization.PublicFormat.UncompressedPoint)
    return dict(p256dh=base64.urlsafe_b64encode(public).rstrip(b'=').decode(),
                auth=base64.urlsafe_b64encode(b'0123456789abcdef').rstrip(b'=').decode())


def settings():
    key = ec.generate_private_key(ec.SECP256R1())
    return push.PushSettings(key,'unused-test-public','mailto:testing@example.com')


def notice(**changes):
    return dict(notice_id='a'*32,send_before_at=NOW+timedelta(minutes=20))|changes


class PushSecurityTests(unittest.TestCase):
    def test_only_https_supported_provider_hosts_are_accepted(self):
        for endpoint in (ENDPOINT,'https://updates.push.services.mozilla.com/wpush/v2/test',
                         'https://web.push.apple.com/test','https://wns2-test.notify.windows.com/w/?token=test'):
            self.assertEqual(push.validate_endpoint(endpoint),endpoint)
        bad = ['http://fcm.googleapis.com/fcm/send/test','https://127.0.0.1/test','https://[::1]/test',
               'https://fcm.googleapis.com.evil.example/test','https://push.apple.com/test',
               'https://web.push.apple.com.evil.example/test','https://evil.example/test',
               'https://user@fcm.googleapis.com/test','https://fcm.googleapis.com:444/test',
               ENDPOINT+'#token',ENDPOINT+'\n','https://fcm.googleapis.com./test',
               'https://fcm.googleapis.com\\@evil.example/test','https://fcm.googleapis.com/']
        for endpoint in bad:
            with self.subTest(endpoint=endpoint),self.assertRaises(ValueError):
                push.validate_endpoint(endpoint)

    def test_keys_require_exact_lengths_and_a_real_p256_point(self):
        actual = keys()
        self.assertEqual(push.validate_subscription(ENDPOINT,actual)['auth'],actual['auth'])
        for changes in ({'auth':'YQ'}, {'auth':'x'*24}, {'p256dh':'x'*87},
                        {'p256dh':base64.urlsafe_b64encode(b'\x04'+b'\x00'*64).rstrip(b'=').decode()},
                        {'extra':'invalid'}):
            with self.subTest(changes=changes),self.assertRaises(ValueError):
                push.validate_subscription(ENDPOINT,actual|changes)

    def test_public_dns_is_required_for_every_returned_address(self):
        for address in ('127.0.0.1','10.0.0.1','169.254.169.254','::1','fc00::1','224.0.0.1'):
            entries=[(socket.AF_INET,socket.SOCK_STREAM,6,'',('8.8.8.8',443)),
                     (socket.AF_INET,socket.SOCK_STREAM,6,'',(address,443))]
            with self.subTest(address=address),patch('socket.getaddrinfo',return_value=entries),self.assertRaises(ValueError):
                push._public_addresses('fcm.googleapis.com')

    def test_private_key_is_external_p256_and_public_config_is_derived(self):
        with tempfile.TemporaryDirectory() as directory:
            pem=Path(directory)/'vapid-test.pem'
            key=ec.generate_private_key(ec.SECP256R1())
            pem.write_bytes(key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,
                                              serialization.NoEncryption()))
            env={'MINDMATE_WEB_PUSH_ENABLED':'true','MINDMATE_WEB_PUSH_VAPID_PRIVATE_KEY_FILE':str(pem),
                 'MINDMATE_WEB_PUSH_VAPID_SUBJECT':'mailto:test@example.com'}
            with patch.dict(os.environ,env):
                result=push.load_settings()
                self.assertEqual(len(push._decode_key(result.public_key,65)),65)
                self.assertEqual(result.private_key.private_numbers(),key.private_numbers())
                pem.write_text('not a private key',encoding='ascii')
                with self.assertRaisesRegex(push.PushConfigurationError,'key_invalid'):
                    push.load_settings()

    def test_disabled_or_invalid_subject_never_enables_push(self):
        with patch.dict(os.environ,{'MINDMATE_WEB_PUSH_ENABLED':'false'}),self.assertRaisesRegex(push.PushConfigurationError,'disabled'):
            push.load_settings()
        with patch.dict(os.environ,{'MINDMATE_WEB_PUSH_ENABLED':'true','MINDMATE_WEB_PUSH_VAPID_PRIVATE_KEY_FILE':'unused',
                                    'MINDMATE_WEB_PUSH_VAPID_SUBJECT':'javascript:bad'}),self.assertRaisesRegex(push.PushConfigurationError,'subject_invalid'):
            push.load_settings()

    def test_payload_has_no_task_or_user_details(self):
        payload=push.notification_payload('a'*32)
        self.assertEqual(payload,{'title':'MindMate 알림','body':'확인할 일정이 있습니다','notice_id':'a'*32})
        with self.assertRaises(ValueError):push.notification_payload('../users/private')

    def test_encrypts_and_sends_once_without_redirect_or_offline_queue(self):
        connection=Mock();connection.getresponse.return_value.status=302;connection.remaining.return_value=4
        sub={'endpoint':ENDPOINT}|keys()
        with patch.object(push,'_resolve_addresses',return_value=['8.8.8.8']) as resolver, \
             patch.object(push,'_PinnedHTTPSConnection',return_value=connection) as factory:
            status=push.send_notification(sub,notice(),settings(),clock=lambda:NOW)
        self.assertEqual(status,302)
        self.assertEqual(factory.call_args.args[:2],('fcm.googleapis.com','8.8.8.8'))
        resolver.assert_called_once_with('fcm.googleapis.com')
        connection.request.assert_called_once()
        request=connection.request.call_args
        self.assertEqual(request.args,('POST','/fcm/send/synthetic-test-token'))
        self.assertNotIn(b'MindMate',request.kwargs['body'])
        self.assertEqual(request.kwargs['headers']['TTL'],'0')
        self.assertEqual(request.kwargs['headers']['Content-Encoding'],'aes128gcm')
        self.assertIn('Authorization',request.kwargs['headers'])
        connection.close.assert_called_once()

    def test_expiry_after_tls_prevents_post(self):
        connection=Mock()
        clock=Mock(side_effect=[NOW,NOW,NOW+timedelta(minutes=30)])
        with patch.object(push,'_resolve_addresses',return_value=['8.8.8.8']), \
             patch.object(push,'_PinnedHTTPSConnection',return_value=connection), self.assertRaises(push.PushExpired):
            push.send_notification({'endpoint':ENDPOINT}|keys(),notice(),settings(),clock=clock)
        connection.request.assert_not_called();connection.close.assert_called_once()

    def test_transport_pins_ip_and_keeps_tls_original_hostname(self):
        import time
        conn=push._PinnedHTTPSConnection('fcm.googleapis.com','8.8.8.8',time.monotonic()+8)
        conn._context=Mock();raw=Mock()
        with patch('socket.create_connection',return_value=raw) as connect:
            conn.connect()
        self.assertEqual(connect.call_args.args[0],('8.8.8.8',443))
        conn._context.wrap_socket.assert_called_once_with(raw,server_hostname='fcm.googleapis.com')
        self.assertLessEqual(connect.call_args.kwargs['timeout'],3)


if __name__=='__main__':unittest.main()
