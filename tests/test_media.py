import base64
import copy
import io
from pathlib import Path
import tempfile
import unittest
import zipfile

from PIL import Image
from desktop import DesktopApi
from media import image_asset, import_markdown_images, write_markdown_bundle
from storage import WorkspaceStore, validate_workspace, read_payload, write_json
from test_storage import sample


class MediaTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = WorkspaceStore(self.root / 'data')
        out = io.BytesIO()
        Image.new('RGB', (160, 90), '#7c87d9').save(out, 'PNG')
        self.raw = out.getvalue()
        self.asset = image_asset(self.raw)

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_duplicate_image_has_same_immutable_key(self):
        self.assertEqual(image_asset(self.raw), self.asset)
        with self.assertRaises(Exception):
            image_asset(b'not an image')

    def test_import_relative_images_spaces_reference_and_code_preservation(self):
        (self.root / '参考 图.png').write_bytes(self.raw)
        text = '# 正文\n![参考](<参考 图.png>)\n![再次][photo]\n[photo]: <参考 图.png>\n```md\n![示例](不存在.png)\n```\n`![示例](不存在.png)`\n${today}'
        actual, assets, missing = import_markdown_images(text, self.root)
        self.assertEqual(len(assets), 1)
        self.assertEqual(missing, [])
        self.assertEqual(actual.count(self.asset['reference']), 2)
        self.assertIn('![示例](不存在.png)', actual)
        self.assertIn('${today}', actual)
        (self.root / '参考 图.png').unlink()
        self.assertEqual(base64.b64decode(assets[self.asset['key']].split(',')[1]), self.raw)

    def test_missing_local_images_reported_without_rewriting(self):
        text = '![缺失](missing.png)\n![网络](https://example.com/photo.png)'
        actual, assets, missing = import_markdown_images(text, self.root)
        self.assertEqual(actual, text)
        self.assertEqual(missing, ['missing.png'])

    def test_native_markdown_import_collects_images_before_source_is_removed(self):
        api = DesktopApi(self.store)
        (self.root / '参考.png').write_bytes(self.raw)
        prompt = self.root / '输入.md'
        prompt.write_text('# 内容\n![图片](参考.png)\n${notes!}', encoding='utf-8')
        api._choose = lambda *args, **kwargs: prompt
        result = api.import_prompt()
        self.assertTrue(result['ok'])
        self.assertIn(self.asset['reference'], result['text'])
        self.assertIn('${notes!}', result['text'])
        self.assertEqual(result['assets'], {self.asset['key']: self.asset['data']})
        self.assertEqual(result['missingImages'], [])

    def test_reference_style_export_and_fenced_examples(self):
        text = '![图][picture]\n[picture]: ' + self.asset['reference'] + '\n```markdown\n![](' + self.asset['reference'] + ')\n```'
        path = self.root / 'reference.zip'
        write_markdown_bundle(path, [('prompt.md', text)], {self.asset['key']: self.asset['data']})
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(archive.read(self.asset['reference']), self.raw)
            self.assertEqual(archive.read('prompt.md').decode('utf-8'), text)

    def test_portable_bundle_includes_only_referenced_images_and_preserves_mermaid(self):
        text = '![参考](' + self.asset['reference'] + ')\n```mermaid\nflowchart TD\nA-->B\n```\n${place}'
        path = self.root / 'bundle.zip'
        write_markdown_bundle(path, [('prompt.md', text)], {self.asset['key']: self.asset['data'], 'unused': 'data:image/png;base64,aA=='})
        with zipfile.ZipFile(path) as archive:
            self.assertEqual(set(archive.namelist()), {'prompt.md', self.asset['reference']})
            self.assertEqual(archive.read('prompt.md').decode(), text)
            self.assertEqual(archive.read(self.asset['reference']), self.raw)

    def test_bundle_failure_does_not_replace_existing_file(self):
        path = self.root / 'bundle.zip'
        path.write_bytes(b'previous export')
        with self.assertRaises(ValueError):
            write_markdown_bundle(path, [('prompt.md', '![](' + self.asset['reference'] + ')')], {})
        self.assertEqual(path.read_bytes(), b'previous export')

    def test_full_backup_retains_historical_images_after_draft_replacement(self):
        data = sample()
        entry = data['projects'][0]['entries'][0]
        entry['versions'][0]['body'] += '\n![旧图片](' + self.asset['reference'] + ')'
        data['assets'][self.asset['key']] = self.asset['data']
        entry['body'] = '# 新草稿，无图片'
        self.store.save(data, 0)
        backup = self.root / 'transfer.json'
        write_json(backup, {'format': 'prompt-studio-workspace', 'version': 2, 'data': data})
        restored = read_payload(backup)
        with WorkspaceStoreForTest(self.root / 'new-device') as other:
            other.save(restored, 0, 'restore')
            self.assertEqual(other.load()['data'], data)
        del data['assets'][self.asset['key']]
        with self.assertRaises(ValueError):
            validate_workspace(data)

    def test_svg_and_png_export_roundtrip(self):
        api = DesktopApi(self.store)
        api._choose = lambda save=False, filename='', file_types=(): self.root / filename
        self.assertTrue(api.export_preview_image('图.png', self.asset['data'])['ok'])
        self.assertEqual((self.root / '图.png').read_bytes(), self.raw)
        svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><text x="10" y="30">中文</text></svg>'
        self.assertTrue(api.export_preview_image('图.svg', svg)['ok'])
        self.assertEqual((self.root / '图.svg').read_text(encoding='utf-8'), svg)
        self.assertFalse(api.export_preview_image('图.svg', '<svg><script>bad()</script></svg>')['ok'])


class WorkspaceStoreForTest:
    def __init__(self, path):
        self.store = WorkspaceStore(path)
    def __enter__(self):
        return self.store
    def __exit__(self, *args):
        self.store.close()
