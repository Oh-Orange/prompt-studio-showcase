import copy
import json
import unittest
import base64
import zlib
from unittest.mock import Mock

from desktop import DesktopApi, build_html
from test_storage import sample


class StartupTests(unittest.TestCase):
    def test_shell_size_does_not_grow_with_workspace(self):
        data = sample()
        marker = 'PRIVATE_WORKSPACE_CONTENT_' + '合成测试' * 400000
        data['projects'][0]['entries'][0]['body'] = marker
        initial = {'revision': 1, 'directory': 'test', 'data': data}
        html = build_html(initial)
        self.assertEqual(html, build_html())
        self.assertNotIn('PRIVATE_WORKSPACE_CONTENT_', html)
        self.assertLess(len(html.encode('utf-16-le')), 2 * 1024 * 1024)

    def test_chunk_transfer_preserves_full_workspace_and_non_ascii_variables(self):
        data = sample()
        data['projects'][0]['entries'][0]['body'] += '\n${字段!}\n<#if place??>' * 2500
        data['recoverySnapshots'] = [{'id': 'snapshot', 'label': '恢复点', 'time': '2026-11-12', 'data': copy.deepcopy(data)}]
        initial = {'revision': 228, 'directory': 'test', 'data': data}
        store = Mock()
        store.load.return_value = initial
        api = DesktopApi(store)
        meta = api.begin_bootstrap()
        chunks = [api.read_bootstrap_chunk(i) for i in range(meta['chunks'])]
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c.encode('utf-8')) <= 32768 for c in chunks))
        encoded = ''.join(chunks)
        if meta['compressed']: encoded=zlib.decompress(base64.b64decode(encoded)).decode('utf-8')
        self.assertEqual(json.loads(encoded), initial)
        self.assertTrue(api.ui_ready()['ok'])
        self.assertIsNone(api._bootstrap)

    def test_invalid_transfer_indices_are_rejected(self):
        store = Mock()
        store.load.return_value = {'revision': 0, 'data': sample()}
        api = DesktopApi(store)
        api.begin_bootstrap()
        for index in (-1, True, '1', 9999):
            with self.assertRaises(ValueError):
                api.read_bootstrap_chunk(index)

    def test_large_text_uses_compressed_bounded_transfer(self):
        data=sample()
        data['projects'][0]['entries'][0]['body'] += '中文变量 ${today}\n' * 50000
        store=Mock(); initial={'revision':1,'directory':'test','data':data};store.load.return_value=initial
        api=DesktopApi(store);meta=api.begin_bootstrap()
        self.assertTrue(meta['compressed'])
        encoded=''.join(api.read_bootstrap_chunk(i) for i in range(meta['chunks']))
        self.assertEqual(json.loads(zlib.decompress(base64.b64decode(encoded))), initial)
        self.assertLess(len(encoded),len(json.dumps(initial))//10)


if __name__ == '__main__':
    unittest.main()
