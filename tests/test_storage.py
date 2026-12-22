import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from storage import WorkspaceStore, empty_workspace, normalize_legacy, read_payload, validate_workspace, write_json, materialize_project_skills
from desktop import DesktopApi, build_html


def sample():
    data = empty_workspace()
    e = {'id': 'chat', 'name': '合成测试条目', 'module': '闲聊', 'kind': 'text',
         'body': '# 合成测试\n时间 ${today}\n<#if place??>\n${place}\n</#if>',
         'admission': '', 'tags': ['示例'], 'productTypes': [], 'audiences': [], 'directions': [],
         'scenes': [], 'customDimensions': {}, 'recoveries': [], 'versions': [],
         'purpose': '内容整理', 'platform': '通用'}
    e['versions'] = [{'number': 1, 'body': e['body'], 'admission': '', 'summary': '初始版本'}]
    data['projects'] = [{'id': 'product', 'name': '示例项目', 'desc': '', 'audience': '通用',
                         'tags': [], 'productTypes': ['示例类型'], 'directions': ['整理'],
                         'purpose': '内容整理', 'modules': ['人设', '闲聊', '技能'],
                         'moduleKinds': {'人设': 'text', '闲聊': 'text', '技能': 'skill'},
                         'customDimensions': {}, 'photo': '', 'entries': [e], 'skills': [],
                         'combos': [], 'usage': [], 'comboOrder': [], 'selectedVersions': {}, 'excluded': []}]
    return data


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = WorkspaceStore(self.root / 'data')

    def tearDown(self):
        self.store.close()
        self.temp.cleanup()

    def test_new_workspace_empty_and_six_categories(self):
        data = self.store.load()['data']
        self.assertEqual(data['projects'], [])
        self.assertEqual(len(data['dimensions'][0]['values']), 6)

    def test_restart_keeps_prompts_history_and_sidebar(self):
        data = sample()
        data['settings']['navigationCollapsed'] = True
        self.store.save(data, 0)
        other = WorkspaceStore(self.root / 'data')
        try:
            self.assertEqual(other.load()['data'], data)
            self.assertIn('${today}', other.load()['data']['projects'][0]['entries'][0]['body'])
        finally:
            other.close()

    def test_full_transfer_to_fresh_device(self):
        data = sample()
        from media import image_asset
        from PIL import Image
        import io
        picture = io.BytesIO()
        Image.new('RGB', (8, 8), 'teal').save(picture, format='PNG')
        data['assets']['photo'] = image_asset(picture.getvalue())['data']
        data['projects'][0]['photo'] = 'photo'
        data['dimensions'].append({'id': 'custom-series', 'name': '示例系列', 'values': ['A'], 'custom': True})
        data['projects'][0]['customDimensions'] = {'custom-series': ['A']}
        self.store.save(data, 0)
        package = self.root / 'transfer.json'
        write_json(package, {'format': 'prompt-studio-workspace', 'version': 2, 'data': data})
        transferred = read_payload(package)
        other = WorkspaceStore(self.root / 'new-device')
        try:
            other.save(transferred, 0, 'restore')
            self.assertEqual(other.load()['data'], data)
        finally:
            other.close()

    def test_invalid_save_does_not_replace_data(self):
        data = sample()
        data['projects'][0]['photo'] = 'missing'
        with self.assertRaises(ValueError):
            self.store.save(data, 0)
        self.assertEqual(self.store.load()['revision'], 0)

    def test_conflicting_revision_rejected(self):
        self.store.save(sample(), 0)
        with self.assertRaises(ValueError):
            self.store.save(empty_workspace(), 0)
        self.assertEqual(self.store.load()['data']['projects'][0]['name'], '示例项目')

    def test_daily_backup_before_first_edit_only(self):
        self.store.save(sample(), 0)
        self.store.save(sample(), 1)
        rows = self.store.backup_list()
        self.assertEqual(len(rows), 1)
        old = read_payload(self.store.backups / rows[0]['name'])
        self.assertEqual(old['projects'], [])

    def test_restore_keeps_disk_backup_of_previous_workspace(self):
        self.store.save(sample(), 0)
        self.store.save(empty_workspace(), 1, 'restore')
        rows = [r for r in self.store.backup_list() if '恢复前' in r['name']]
        self.assertEqual(read_payload(self.store.backups / rows[0]['name'])['projects'][0]['name'], '示例项目')

    def test_backup_write_failure_prevents_replacement(self):
        with patch('storage.write_json', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                self.store.save(sample(), 0)
        self.assertEqual(self.store.load()['revision'], 0)

    def test_backup_cleanup_failure_does_not_report_committed_save_as_failed(self):
        data = sample()
        data['settings']['backupKeep'] = 1
        self.store.save(data, 0)
        original_unlink = Path.unlink
        def fail_backup_cleanup(path, *args, **kwargs):
            if path.suffix == '.json':
                raise OSError('backup is in use')
            return original_unlink(path, *args, **kwargs)
        with patch.object(Path, 'unlink', autospec=True, side_effect=fail_backup_cleanup):
            result = self.store.save(data, 1, 'restore')
        self.assertEqual(result['revision'], 2)
        self.assertEqual(self.store.load()['data'], data)

    def test_version_two_transfer_missing_fields_is_rejected(self):
        data = sample()
        del data['variableDefs']
        package = self.root / 'broken-transfer.json'
        write_json(package, {'format': 'prompt-studio-workspace', 'version': 2, 'data': data})
        with self.assertRaises(ValueError):
            read_payload(package)
        self.assertEqual(self.store.load()['revision'], 0)

    def test_archived_combo_valid_and_missing_source_rejected(self):
        data = sample()
        e = data['projects'][0]['entries'].pop()
        item = {'id': e['id'], 'number': 1, 'body': e['body'], 'archived': True, 'sourceSnapshot': e}
        data['projects'][0]['combos'] = [{'id': 'combo', 'name': '旧组合', 'note': '保留历史', 'body': e['body'], 'items': [item]}]
        validate_workspace(data)
        del item['sourceSnapshot']
        with self.assertRaises(ValueError):
            validate_workspace(data)

    def test_120_long_entries_round_trip(self):
        data = sample()
        source = data['projects'][0]['entries'][0]
        entries = []
        for i in range(120):
            e = copy.deepcopy(source)
            e['id'] = f'entry-{i}'
            e['body'] += '\n' + '合成要点 ${notes!}\n' * 180
            entries.append(e)
        data['projects'][0]['entries'] = entries
        self.store.save(data, 0)
        self.assertEqual(self.store.load()['data'], data)

    def test_native_markdown_export_preserves_raw_variables(self):
        api = DesktopApi(self.store)
        target = self.root / 'export.md'
        api._choose = lambda *a, **k: target
        raw = sample()['projects'][0]['entries'][0]['body']
        self.assertTrue(api.export_file('export.md', raw)['ok'])
        self.assertEqual(target.read_text(encoding='utf-8'), raw)

    def test_native_gb18030_import(self):
        api = DesktopApi(self.store)
        target = self.root / '中文.txt'
        target.write_bytes('合成文本 ${place}'.encode('gb18030'))
        api._choose = lambda *a, **k: target
        self.assertFalse(api.import_prompt()['ok'])
        self.assertEqual(api.import_prompt('gb18030')['text'], '合成文本 ${place}')

    def test_legacy_wrong_sidebar_preference_ignored(self):
        data = sample()
        data['settings']['moduleSidebarCollapsed'] = True
        normalized = normalize_legacy(data)
        self.assertNotIn('moduleSidebarCollapsed', normalized['settings'])
        self.assertFalse(normalized['settings']['navigationCollapsed'])

    def test_desktop_bootstrap_has_no_browser_persistence(self):
        html = build_html(self.store.load())
        self.assertIn('let db=window.DESKTOP_BOOT.data;', html)
        self.assertIn('window.pywebview.api.save_workspace', html)
        self.assertNotIn('localStorage.getItem', html)

    def legacy_skills(self):
        data = sample()
        skill = copy.deepcopy(data['projects'][0]['entries'][0])
        skill.update(id='public-skill', name='要点整理', module='技能', kind='skill', admission='准入 V1')
        skill['versions'][0]['admission'] = '准入 V1'
        skill['versions'].append({'number': 2, 'body': '正文 V2', 'admission': '准入 V2', 'summary': '第二版'})
        data['library'] = [skill]
        project = data['projects'][0]
        project['skills'] = [{'id': skill['id'], 'version': 1}]
        project['comboOrder'] = [skill['id']]
        project['selectedVersions'] = {skill['id']: 2}
        project['combos'] = [{'id': 'old', 'name': '旧组合', 'note': '旧记录',
                              'body': '准入 V2\n正文 V2',
                              'items': [{'id': skill['id'], 'number': 2, 'body': '准入 V2\n正文 V2'}]}]
        return data

    def test_existing_skill_references_migrate_without_losing_combo_history(self):
        data = self.legacy_skills()
        migrated = materialize_project_skills(data)
        project = migrated['projects'][0]
        entry = project['entries'][-1]
        self.assertEqual(project['skills'], [])
        self.assertEqual(entry['admission'], '准入 V1')
        self.assertEqual(len(entry['versions']), 2)
        self.assertEqual(project['selectedVersions'][entry['id']], 2)
        self.assertEqual(project['comboOrder'], [entry['id']])
        self.assertTrue(project['combos'][0]['items'][0]['archived'])
        self.assertEqual(materialize_project_skills(migrated), migrated)
        migrated['library'] = []
        validate_workspace(migrated)
        self.assertEqual(project['combos'][0]['body'], data['projects'][0]['combos'][0]['body'])

    def test_old_database_and_backup_upgrade_on_read(self):
        data = self.legacy_skills()
        with self.store.connection:
            self.store.connection.execute('UPDATE workspace SET body=? WHERE id=1', (json.dumps(data),))
        loaded = self.store.load()['data']
        self.assertFalse(loaded['projects'][0]['skills'])
        self.assertEqual(loaded['projects'][0]['entries'][-1]['sourceInfo']['version'], 1)
        package = self.root / 'old.json'
        write_json(package, {'format': 'prompt-studio-workspace', 'version': 2, 'data': data})
        restored = read_payload(package)
        self.assertEqual(restored['projects'][0]['entries'][-1]['body'], data['library'][0]['versions'][0]['body'])
        self.assertEqual(self.store.load()['revision'], 0)

    def test_project_copies_survive_public_edit_delete_and_restart(self):
        data = materialize_project_skills(self.legacy_skills())
        entry = data['projects'][0]['entries'][-1]
        original_body = entry['body']
        data['library'][0]['body'] = '公共修改'
        data['library'] = []
        entry['admission'] = '项目自己修改准入'
        self.store.save(data, 0)
        other = WorkspaceStore(self.root / 'data')
        try:
            loaded = other.load()['data']
            self.assertEqual(loaded['projects'][0]['entries'][-1]['body'], original_body)
            self.assertEqual(loaded['projects'][0]['entries'][-1]['admission'], '项目自己修改准入')
            self.assertEqual(loaded['projects'][0]['combos'][0]['body'], '准入 V2\n正文 V2')
        finally:
            other.close()

    def test_invalid_old_reference_is_rejected_before_migration(self):
        data = self.legacy_skills()
        data['projects'][0]['skills'][0]['version'] = 999
        package = self.root / 'bad-old.json'
        write_json(package, {'format': 'prompt-studio-workspace', 'version': 2, 'data': data})
        with self.assertRaises(ValueError):
            read_payload(package)


if __name__ == '__main__':
    unittest.main()
