import io
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
from dotenv import dotenv_values
import importlib.util
spec=importlib.util.spec_from_file_location('public_migration',Path(__file__).resolve().parents[1]/'tools/use_public_inference.py')
migration=importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)
migrate=migration.migrate


class MigrationTests(unittest.TestCase):
    def test_only_endpoints_change_after_both_authenticated_checks(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'.env').write_text('MINDMATE_USER_ID=alice\nMINDMATE_API_KEY=secret\nMINDMATE_OUTPUT_MODE=cosyvoice_tts\nMINDMATE_TTS_SERVER_URL=http://localhost:18765\nCUSTOM=keep\n')
            calls=[]
            def open_request(request,timeout):
                calls.append(request)
                return io.BytesIO(b'{"status":"ready"}')
            with patch.object(migration,'build_opener') as build:
                build.return_value.open.side_effect=open_request
                migrate(root,'https://example.com')
            v=dotenv_values(root/'.env')
            self.assertEqual(v['CUSTOM'],'keep')
            self.assertEqual(v['MINDMATE_API_KEY'],'secret')
            self.assertEqual(v['MINDMATE_TTS_SERVER_URL'],'https://example.com/users/alice/inference/tts')
            self.assertEqual(v['MINDMATE_OUTPUT_MODE'],'cosyvoice_tts')
            self.assertEqual(len(calls),2)
            self.assertEqual(calls[0].get_header('X-api-key'),'secret')
            self.assertEqual(len(list((root/'backups').glob('*/.env'))),1)

    def test_failed_health_does_not_change_existing_configuration(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); original='MINDMATE_USER_ID=alice\nMINDMATE_API_KEY=secret\n'
            (root/'.env').write_text(original)
            with patch.object(migration,'build_opener') as build:
                build.return_value.open.return_value=io.BytesIO(b'{"status":"not_loaded"}')
                with self.assertRaises(RuntimeError):migrate(root,'https://example.com')
            self.assertEqual((root/'.env').read_text(),original)
            self.assertFalse((root/'backups').exists())


if __name__=='__main__':unittest.main()
