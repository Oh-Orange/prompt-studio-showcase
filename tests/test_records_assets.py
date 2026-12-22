import copy
from contextlib import closing
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
import zipfile
from unittest.mock import patch
from PIL import Image

from asset_store import AssetStore
from media import image_asset
from storage import WorkspaceStore, read_payload, validate_workspace
from workspace_records import encode_records, decode_records
from test_storage import sample


class RecordsAssetsTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.store = WorkspaceStore(self.root / 'old')
        raw = io.BytesIO()
        Image.new('RGB', (1200, 800), 'teal').save(raw, 'PNG')
        self.raw = raw.getvalue()
        self.image = image_asset(self.raw)
        self.data = sample()
        self.data['assets'][self.image['key']] = self.image['data']
        self.data['projects'][0]['photo'] = self.image['key']
        self.data['projects'][0]['entries'][0]['versions'][0]['body'] += '\n![原图](' + self.image['reference'] + ')'

    def tearDown(self):
        self.store.close()
        self.tmp.cleanup()

    def test_legacy_sqlite_migration_keeps_original_and_all_image_bytes(self):
        legacy = json.dumps(self.data, ensure_ascii=False)
        with self.store.connection:
            self.store.connection.execute('UPDATE workspace SET revision=7,body=?', (legacy,))
        loaded = self.store.load(hydrate=False)
        self.assertEqual(loaded['revision'], 7)
        self.assertTrue(loaded['data']['assets'][self.image['key']].startswith('ps-asset:'))
        self.assertEqual(self.store.load()['data'], self.data)
        with closing(sqlite3.connect(self.store.directory / 'migration-before-v1.1.0.sqlite3')) as original:
            self.assertEqual(original.execute('SELECT body FROM workspace').fetchone()[0], legacy)
        ref = loaded['data']['assets'][self.image['key']]
        self.store.assets.read_data(ref, True)
        self.assertEqual(self.store.assets.path(ref).read_bytes(), self.raw)

    def test_failed_migration_leaves_legacy_body_readable(self):
        legacy = json.dumps(self.data)
        with self.store.connection:
            self.store.connection.execute('UPDATE workspace SET revision=4,body=?', (legacy,))
        with patch.object(self.store.assets, 'put', side_effect=OSError('disk full')):
            with self.assertRaises(OSError): self.store.load()
        self.assertEqual(self.store.connection.execute('SELECT body FROM workspace').fetchone()[0], legacy)
        self.assertFalse(self.store.connection.execute("SELECT 1 FROM metadata WHERE key='recordFormat'").fetchone())
        self.assertEqual(self.store.load()['data'], self.data)

    def test_one_draft_change_writes_one_record_without_rewriting_history(self):
        self.store.save(self.data, 0)
        before = dict(self.store.connection.execute('SELECT key,body FROM records'))
        data = self.store.load(hydrate=False)['data']
        data['projects'][0]['entries'][0]['body'] += '\n修改理由'
        result = self.store.save(data, 1)
        after = dict(self.store.connection.execute('SELECT key,body FROM records'))
        self.assertEqual(result['recordsWritten'], 1)
        self.assertEqual([k for k in before if before[k] != after[k]], ['["projects","product","entries","chat"]'])
        self.assertNotIn('data:image/', ''.join(after.values()))
        self.assertNotIn('data:image/', next(self.store.backups.glob('*.json')).read_text(encoding='utf-8'))
        self.assertEqual(self.store.load()['data']['projects'][0]['entries'][0]['versions'], self.data['projects'][0]['entries'][0]['versions'])

    def test_patch_failure_and_revision_conflict_do_not_drop_changes(self):
        self.store.save(self.data, 0)
        baseline = encode_records(self.store.load(hydrate=False)['data'])
        changed = self.store.load(hydrate=False)['data']
        changed['projects'][0]['entries'][0]['body'] += '\n待保存'
        encoded = encode_records(changed)
        delta = {'__recordPatch': 3, 'changed': {k:v for k,v in encoded.items() if v != baseline.get(k)}, 'deleted': []}
        with self.assertRaises(ValueError): self.store.save(delta, 0)
        self.assertNotIn('待保存', self.store.load()['data']['projects'][0]['entries'][0]['body'])
        result = self.store.save(delta, 1)
        self.assertEqual(result['recordsWritten'], 1)
        self.assertIn('待保存', self.store.load()['data']['projects'][0]['entries'][0]['body'])

    def test_records_preserve_arbitrary_parts_nested_snapshots_and_order(self):
        e = self.data['projects'][0]['entries'][0]
        e['parts'] = [{'id':'b', 'name':'正文片段', 'text':'${today}'}, {'id':'a','name':'自定义尾部','text':'{{name}}'}]
        e['separator'] = '\n---\n'; e['body'] = e['separator'].join(p['text'] for p in e['parts'])
        e['versions'].append({'number':2,'body':e['body'],'admission':'','summary':'拆分','parts':copy.deepcopy(e['parts']),'separator':e['separator']})
        self.data['recoverySnapshots'] = [{'id':'recover','label':'删除前','data':copy.deepcopy(self.data)}]
        validate_workspace(self.data)
        self.assertEqual(decode_records(encode_records(self.data)), self.data)
        e['body'] = '错误拼接'
        with self.assertRaises(ValueError): validate_workspace(self.data)

    def export(self):
        self.store.save(self.data, 0)
        path = self.root / 'transfer.zip'
        self.store.assets.write_package(path, self.store.load(hydrate=False)['data'])
        return path

    def test_zip_restores_fresh_device_and_historical_image_independently(self):
        path = self.export()
        other = WorkspaceStore(self.root / 'new')
        try:
            data = other.assets.read_package(path)
            other.save(data, 0, 'restore')
            self.assertEqual(other.load()['data'], self.data)
            self.assertEqual(read_payload(path), self.data)
            self.assertEqual(len(list(other.assets.directory.glob('*.png'))), 1)
        finally: other.close()

    def rewrite_zip(self, original, change):
        with zipfile.ZipFile(original) as z:
            members = {n:z.read(n) for n in z.namelist()}
        change(members)
        bad = self.root / 'bad.zip'
        with zipfile.ZipFile(bad, 'w') as z:
            for n, raw in members.items(): z.writestr(n,raw)
        return bad

    def test_zip_corrupt_image_missing_resource_and_extra_path_rejected(self):
        path = self.export(); target = AssetStore(self.root / 'new')
        image_name = 'assets/' + self.image['key'][3:]
        for change in [lambda m: m.__setitem__(image_name, m[image_name][:-1]+b'0'),
                       lambda m: m.pop(image_name), lambda m: m.__setitem__('../escaped', b'x')]:
            bad = self.rewrite_zip(path, change)
            with self.assertRaises(ValueError): target.read_package(bad)
            self.assertFalse(list(target.directory.glob('*.png')))
        self.assertFalse((self.root / 'escaped').exists())

    def test_cancelled_export_keeps_existing_file_and_cancelled_import_keeps_workspace(self):
        self.store.save(self.data, 0)
        data = self.store.load(hydrate=False)['data']; path = self.root / 'transfer.zip'
        path.write_bytes(b'original export')
        state = {'cancel':False}
        def progress(stage, done, total):
            if stage == '打包图片': state['cancel'] = True
        with self.assertRaises(InterruptedError):
            self.store.assets.write_package(path, data, progress, lambda:state['cancel'])
        self.assertEqual(path.read_bytes(), b'original export')
        self.assertFalse(list(self.root.glob('*.tmp')))
        self.store.assets.write_package(path, data)
        target = AssetStore(self.root / 'new')
        with self.assertRaises(InterruptedError): target.read_package(path, cancelled=lambda:True)
        self.assertFalse(list(target.directory.glob('*.png')))

    def test_verified_import_repairs_corrupt_existing_asset(self):
        path = self.export(); target = AssetStore(self.root / 'new')
        local = target.directory / self.image['key'][3:]; local.write_bytes(b'corrupt')
        restored = target.read_package(path)
        self.assertEqual(local.read_bytes(), self.raw)
        self.assertEqual(target.hydrate(restored), self.data)
