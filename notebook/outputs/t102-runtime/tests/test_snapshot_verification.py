"""Offline snapshot identity tests; no model imports or running services."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location(
    't102_local_server', ROOT/'outputs/t079/code/local_server.py')
local_server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(local_server)


class SnapshotVerificationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.kit = Path(self.temp.name)
        self.source = self.kit/'snapshot'
        self.package = self.source/'proactive'
        self.package.mkdir(parents=True)
        self.manifest = {}
        for name in local_server.SNAPSHOT_MODULES:
            self.add_module(name)
        # Unrelated kit metadata remains outside the import-source contract.
        self.manifest['fixtures/0.jpg'] = {'bytes': 1, 'sha256': 'a'*64}
        self.save_manifest()

    def add_module(self, name):
        data = ('# offline fixture '+name+'\n').encode('ascii')
        target = self.package/name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.manifest['snapshot/proactive/'+name] = {
            'bytes': len(data), 'sha256': hashlib.sha256(data).hexdigest()}

    def save_manifest(self):
        (self.kit/'manifest.json').write_text(json.dumps(self.manifest), 'utf-8')

    def assert_refused_before_import(self, error, message=None):
        with patch.object(local_server.importlib, 'import_module') as imported:
            if message is None:
                with self.assertRaises(error):
                    local_server.verified_snapshot(self.source)
            else:
                with self.assertRaisesRegex(error, message):
                    local_server.verified_snapshot(self.source)
            imported.assert_not_called()

    def test_exact_eight_modules_accepts_without_importing_model(self):
        self.assertEqual(len(local_server.SNAPSHOT_MODULES), 8)
        with patch.object(local_server.importlib, 'import_module') as imported:
            self.assertEqual(local_server.verify_snapshot_files(self.source), self.source.resolve())
            imported.assert_not_called()

    def test_real_runtime_manifest_and_bytes_match(self):
        source = ROOT/'outputs/t079/kit/snapshot'
        with patch.object(local_server.importlib, 'import_module') as imported:
            self.assertEqual(local_server.verify_snapshot_files(source), source.resolve())
            imported.assert_not_called()
        kit = source.parent
        manifest = json.loads((kit/'manifest.json').read_text('utf-8'))
        for name, record in manifest.items():
            with self.subTest(name=name):
                path = (kit/name).resolve()
                self.assertTrue(path.is_relative_to(kit))
                contents = path.read_bytes()
                self.assertEqual(len(contents), record['bytes'])
                self.assertEqual(hashlib.sha256(contents).hexdigest(), record['sha256'])
        # The HTTP replay report must identify the same sources as the launcher.
        index = json.loads((kit/'snapshot-manifest.json').read_text('utf-8'))
        self.assertEqual(len(index), len(local_server.SNAPSHOT_MODULES))
        self.assertEqual({row['path']: row['sha256'] for row in index}, {
            'proactive/'+name: manifest['snapshot/proactive/'+name]['sha256']
            for name in local_server.SNAPSHOT_MODULES
        })

    def test_missing_manifest_member_refused(self):
        self.manifest.pop('snapshot/proactive/ysi_score.py')
        self.save_manifest()
        self.assert_refused_before_import(ValueError, 'snapshot_member_set')

    def test_extra_manifest_module_refused(self):
        self.add_module('extra.py')
        self.save_manifest()
        self.assert_refused_before_import(ValueError, 'snapshot_member_set')

    def test_same_count_with_wrong_module_refused(self):
        self.manifest.pop('snapshot/proactive/ysi_score.py')
        self.add_module('replacement.py')
        self.save_manifest()
        self.assert_refused_before_import(ValueError, 'snapshot_member_set')

    def test_unmanifested_module_refused(self):
        (self.package/'extra.py').write_text('# extra', 'utf-8')
        self.assert_refused_before_import(ValueError, 'snapshot_member_set')

    def test_unmanifested_nested_module_refused(self):
        nested = self.package/'extra'
        nested.mkdir()
        (nested/'__init__.py').write_text('# extra', 'utf-8')
        self.assert_refused_before_import(ValueError, 'snapshot_member_set')

    def test_missing_file_refused(self):
        (self.package/'ysi_score.py').unlink()
        self.assert_refused_before_import(FileNotFoundError)

    def test_changed_bytes_refused(self):
        path = self.package/'ysi_score.py'
        data = path.read_bytes()
        path.write_bytes(b'!'+data[1:])
        self.assert_refused_before_import(ValueError, 'snapshot_hash_mismatch')

    def test_wrong_byte_length_refused(self):
        self.manifest['snapshot/proactive/ysi_score.py']['bytes'] += 1
        self.save_manifest()
        self.assert_refused_before_import(ValueError, 'snapshot_hash_mismatch')


if __name__ == '__main__':
    unittest.main()
