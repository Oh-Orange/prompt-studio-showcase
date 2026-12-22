import io
import json
import stat
import tempfile
import unittest
import zipfile
from pathlib import Path

from skill_store import SkillStore, folder_name, parse_frontmatter, split_member


SKILL = """---
name: pdf-tools
description: >-
  Extract text and tables from PDF files.
  Use when the user attaches a PDF.
license: MIT
allowed-tools: Read Bash
---

# PDF tools

Step one.
"""


def build_zip(path, members):
    with zipfile.ZipFile(path, 'w') as archive:
        for name, value in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = 0o600 << 16
            archive.writestr(info, value)
    return path


class ParseTests(unittest.TestCase):
    def test_frontmatter_fields_and_body_are_read(self):
        fields, body = parse_frontmatter(SKILL)
        self.assertEqual(fields['name'], 'pdf-tools')
        self.assertEqual(fields['license'], 'MIT')
        self.assertIn('Extract text and tables', fields['description'])
        self.assertIn('Use when the user attaches a PDF.', fields['description'])
        self.assertNotIn('description:', body)
        self.assertTrue(body.startswith('\n# PDF tools'))

    def test_quoted_scalar_and_missing_frontmatter(self):
        fields, body = parse_frontmatter('---\nname: "quoted"\ndescription: \'one line\'\n---\nbody')
        self.assertEqual(fields['name'], 'quoted')
        self.assertEqual(fields['description'], 'one line')
        self.assertEqual(body, 'body')
        self.assertEqual(parse_frontmatter('# plain'), ({}, '# plain'))

    def test_block_scalar_markers_are_not_treated_as_text(self):
        fields, _ = parse_frontmatter('---\nname: a\ndescription: |\n  first\n  second\n---\n')
        self.assertEqual(fields['description'], 'first\nsecond')

    def test_member_paths_reject_escapes_and_absolute_paths(self):
        self.assertEqual(split_member('./a/SKILL.md'), 'a/SKILL.md')
        self.assertEqual(split_member('a\\SKILL.md'), 'a/SKILL.md')
        self.assertIsNone(split_member('a/'))
        for bad in ('../evil.md', '/etc/passwd', 'C:/windows/x.md', 'a//b.md'):
            with self.assertRaises(ValueError):
                split_member(bad)

    def test_folder_names_are_safe(self):
        self.assertEqual(folder_name('a/b:c'), 'a-b-c')
        self.assertEqual(folder_name('   '), 'skill')


class ImportTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.store = SkillStore(self.root)

    def tearDown(self):
        self.folder.cleanup()

    def test_zip_with_single_wrapper_folder_is_unwrapped(self):
        path = build_zip(self.root / 'in.zip', {
            'repo-main/SKILL.md': SKILL,
            'repo-main/scripts/run.py': 'print("x")\n',
        })
        token, candidates = self.store.analyze(path)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0]['name'], 'pdf-tools')
        self.assertTrue(candidates[0]['hasScripts'])
        created = self.store.commit(token, [{'key': candidates[0]['key']}])
        self.assertEqual(len(created), 1)
        self.assertEqual({f['path'] for f in created[0]['files']}, {'SKILL.md', 'scripts/run.py'})

    def test_multiple_skills_in_one_archive(self):
        path = build_zip(self.root / 'in.zip', {
            'skills/one/SKILL.md': '---\nname: one\ndescription: first\n---\nA',
            'skills/two/SKILL.md': '---\nname: two\ndescription: second\n---\nB',
        })
        token, candidates = self.store.analyze(path)
        self.assertEqual([c['name'] for c in candidates], ['one', 'two'])
        created = self.store.commit(token, [{'key': c['key']} for c in candidates])
        self.assertEqual(len(created), 2)
        self.assertEqual(self.store.list()[0]['description'] in ('first', 'second'), True)

    def test_loose_markdown_is_imported_and_flagged(self):
        path = self.root / 'notes.md'
        path.write_text('# no frontmatter\n', encoding='utf-8')
        token, candidates = self.store.analyze(path)
        self.assertTrue(any('缺少' in n for n in candidates[0]['notes']))
        created = self.store.commit(token, [{'key': candidates[0]['key'], 'name': '随手笔记', 'tags': ['收集']}])
        self.assertEqual(created[0]['name'], '随手笔记')
        self.assertEqual(created[0]['tags'], ['收集'])

    def test_folder_import_keeps_nested_files(self):
        source = self.root / 'local-skill'
        (source / 'references').mkdir(parents=True)
        (source / 'SKILL.md').write_text(SKILL, encoding='utf-8')
        (source / 'references' / 'a.md').write_text('ref', encoding='utf-8')
        token, candidates = self.store.analyze(source)
        self.assertEqual(candidates[0]['fileCount'], 2)
        self.store.commit(token, [{'key': candidates[0]['key']}])

    def test_zip_slip_is_rejected_before_anything_is_stored(self):
        path = build_zip(self.root / 'bad.zip', {'../escape.md': 'x', 'SKILL.md': SKILL})
        with self.assertRaises(ValueError):
            self.store.analyze(path)
        self.assertEqual(self.store.list(), [])
        self.assertFalse((self.root.parent / 'escape.md').exists())

    def test_symlink_member_is_rejected(self):
        path = self.root / 'link.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            info = zipfile.ZipInfo('link')
            info.external_attr = (stat.S_IFLNK | 0o777) << 16
            archive.writestr(info, '/etc/passwd')
            archive.writestr('SKILL.md', SKILL)
        with self.assertRaises(ValueError):
            self.store.analyze(path)

    def test_duplicate_member_is_rejected(self):
        path = self.root / 'dup.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            archive.writestr('SKILL.md', SKILL)
            archive.writestr('SKILL.md', SKILL)
        with self.assertRaises(ValueError):
            self.store.analyze(path)

    def test_cancel_leaves_no_index_entries(self):
        path = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(path)
        self.store.cancel(token)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(list(self.store.staging.iterdir()), [])

    def test_oversized_member_is_rejected(self):
        path = self.root / 'big.zip'
        with zipfile.ZipFile(path, 'w') as archive:
            info = zipfile.ZipInfo('SKILL.md')
            info.file_size = 40 * 1024 ** 2
            archive.writestr('SKILL.md', 'x' * 1024)
            archive.infolist()[-1].file_size = 40 * 1024 ** 2
        with self.assertRaises(ValueError):
            self.store.analyze(path)


class RoundTripTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.store = SkillStore(self.root)
        self.members = {
            'SKILL.md': SKILL,
            'references/guide.md': '# Guide\r\nwith CRLF\r\n',
            'scripts/tool.py': 'print("hi")\n',
            'assets/logo.bin': bytes(range(256)) * 4,
        }

    def tearDown(self):
        self.folder.cleanup()

    def test_export_reproduces_every_byte(self):
        source = build_zip(self.root / 'in.zip', {'my-skill/' + k: v for k, v in self.members.items()})
        token, candidates = self.store.analyze(source)
        created = self.store.commit(token, [{'key': candidates[0]['key']}])
        target = self.root / 'out.zip'
        self.store.export([created[0]['id']], target)
        with zipfile.ZipFile(target) as archive:
            exported = {name.split('/', 1)[1]: archive.read(name) for name in archive.namelist()}
        expected = {k: (v.encode('utf-8') if isinstance(v, str) else v) for k, v in self.members.items()}
        self.assertEqual(exported, expected)
        self.assertEqual(archive_bytes(target), read_members(target))

    def test_batch_export_puts_packages_under_skills(self):
        one = build_zip(self.root / 'one.zip', {'SKILL.md': '---\nname: alpha\ndescription: a\n---\nA'})
        two = build_zip(self.root / 'two.zip', {'SKILL.md': '---\nname: beta\ndescription: b\n---\nB'})
        ids = []
        for path in (one, two):
            token, candidates = self.store.analyze(path)
            ids.extend(item['id'] for item in self.store.commit(token, [{'key': candidates[0]['key']}]))
        target = self.root / 'both.zip'
        self.store.export(ids, target)
        with zipfile.ZipFile(target) as archive:
            names = archive.namelist()
        self.assertEqual(sorted(names), ['skills/alpha/SKILL.md', 'skills/beta/SKILL.md'])

    def test_edit_keeps_previous_blob_and_updates_fields(self):
        source = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(source)
        created = self.store.commit(token, [{'key': candidates[0]['key']}])[0]
        old = self.store.get(created['id'])['files'][0]['sha256']
        updated = self.store.save_text(created['id'], 'SKILL.md',
                                       SKILL.replace('Step one.', 'Step two.'))
        new = self.store.get(created['id'])['files'][0]['sha256']
        self.assertNotEqual(old, new)
        self.assertTrue((self.store.files / old).exists())
        self.assertIn('Step two.', self.store.read_text(created['id'])['text'])
        history = self.store.get(created['id'])['history']
        self.assertEqual(history[-1]['sha256'], old)
        self.assertEqual(updated['name'], 'pdf-tools')

    def test_delete_removes_unreferenced_blobs(self):
        source = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(source)
        created = self.store.commit(token, [{'key': candidates[0]['key']}])[0]
        self.assertTrue(list(self.store.files.iterdir()))
        self.store.delete(created['id'])
        self.assertEqual(list(self.store.files.iterdir()), [])
        self.assertEqual(self.store.list(), [])

    def test_migration_package_round_trip(self):
        source = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL, 'a.md': 'x'})
        token, candidates = self.store.analyze(source)
        self.store.commit(token, [{'key': candidates[0]['key']}])
        package = self.root / 'migration.zip'
        with zipfile.ZipFile(package, 'w') as archive:
            self.store.write_package_members(archive)
        other = SkillStore(self.root / 'second')
        with zipfile.ZipFile(package) as archive:
            count = other.read_package_members(archive)
        self.assertEqual(count, 1)
        self.assertEqual(other.list()[0]['name'], 'pdf-tools')
        self.assertEqual(other.read_text(other.list()[0]['id'])['text'], SKILL.lstrip('\ufeff'))

    def test_tampered_migration_package_is_rejected(self):
        source = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(source)
        self.store.commit(token, [{'key': candidates[0]['key']}])
        package = self.root / 'migration.zip'
        with zipfile.ZipFile(package, 'w') as archive:
            self.store.write_package_members(archive)
        data = json.loads(read_members(package)['skills/index.json'])
        sha = data['skills'][0]['files'][0]['sha256']
        with zipfile.ZipFile(package, 'w') as archive:
            archive.writestr('skills/index.json', json.dumps(data))
            archive.writestr('skills/files/' + sha, 'tampered')
        other = SkillStore(self.root / 'third')
        with zipfile.ZipFile(package) as archive:
            with self.assertRaises(ValueError):
                other.read_package_members(archive)
        self.assertEqual(other.list(), [])

    def test_text_reader_reports_binary(self):
        source = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL, 'img.png': b'\x89PNG\r\n\x1a\n'})
        token, candidates = self.store.analyze(source)
        created = self.store.commit(token, [{'key': candidates[0]['key']}])[0]
        self.assertTrue(self.store.read_text(created['id'], 'img.png')['binary'])
        with self.assertRaises(ValueError):
            self.store.save_text(created['id'], 'img.png', 'x')


def read_members(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def archive_bytes(path):
    with zipfile.ZipFile(path) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


class WorkspacePackageTests(unittest.TestCase):
    """Skill packages travel with the full workspace ZIP used for migration."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.base = Path(self.folder.name)
        from asset_store import AssetStore
        from storage import empty_workspace
        self.empty = empty_workspace
        self.source_assets = AssetStore(self.base / 'source')
        self.target_assets = AssetStore(self.base / 'target')
        self.source = SkillStore(self.base / 'source')
        self.target = SkillStore(self.base / 'target')

    def tearDown(self):
        self.folder.cleanup()

    def install(self, store):
        path = build_zip(self.base / 'in.zip', {'SKILL.md': SKILL, 'scripts/a.py': 'print(1)\n'})
        token, candidates = store.analyze(path)
        return store.commit(token, [{'key': candidates[0]['key']}])[0]

    def test_full_package_carries_skills_and_restores_them(self):
        self.install(self.source)
        package = self.base / 'workspace.zip'
        self.source_assets.write_package(package, self.empty(), skills=self.source)
        data = self.target_assets.read_package(package, skills=self.target)
        self.assertEqual(data['schema'], 'prompt-studio-prototype/1')
        restored = self.target.list()
        self.assertEqual(len(restored), 1)
        self.assertEqual(restored[0]['name'], 'pdf-tools')
        self.assertIn('Step one.', self.target.read_text(restored[0]['id'])['text'])
        self.assertEqual(self.target.read_text(restored[0]['id'], 'scripts/a.py')['text'], 'print(1)\n')

    def test_package_without_skills_keeps_old_behaviour(self):
        package = self.base / 'plain.zip'
        self.source_assets.write_package(package, self.empty(), skills=self.source)
        names = read_members(package)
        self.assertEqual(set(names), {'workspace.json'})

    def test_skill_members_require_a_skill_aware_reader(self):
        self.install(self.source)
        package = self.base / 'workspace.zip'
        self.source_assets.write_package(package, self.empty(), skills=self.source)
        with self.assertRaises(ValueError):
            self.target_assets.read_package(package)

    def test_restore_replaces_previous_skill_collection(self):
        old = self.install(self.source)
        package = self.base / 'workspace.zip'
        self.source_assets.write_package(package, self.empty(), skills=self.source)
        other = SkillStore(self.base / 'other')
        extra = build_zip(self.base / 'extra.zip', {'SKILL.md': '---\nname: keep\ndescription: x\n---\nK'})
        token, candidates = other.analyze(extra)
        other.commit(token, [{'key': candidates[0]['key']}])
        # Target already holds an unrelated skill; restore must make it match the package.
        local = build_zip(self.base / 'local.zip', {'SKILL.md': '---\nname: local\ndescription: y\n---\nL'})
        token, candidates = self.target.analyze(local)
        self.target.commit(token, [{'key': candidates[0]['key']}])
        self.target_assets.read_package(package, skills=self.target)
        names = [s['name'] for s in self.target.list()]
        self.assertEqual(names, ['pdf-tools'])
        record = self.target.get(self.target.list()[0]['id'])
        self.assertTrue(self.target.blob(record['files'][0]['sha256']).exists())
        self.assertTrue(old['id'])


class TaxonomyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.store = SkillStore(self.root)

    def tearDown(self):
        self.folder.cleanup()

    def test_default_axes_are_available(self):
        axes = self.store.dimensions()
        self.assertEqual([a['id'] for a in axes], ['categories', 'tools', 'languages'])
        self.assertIn('文档处理', axes[0]['values'])

    def test_dimension_edits_persist_and_deduplicate(self):
        axes = self.store.dimensions()
        axes[0]['values'] = ['文档处理', '写作', ' 写作 ', '演示']
        axes.append({'id': 'teams', 'name': '团队', 'values': ['个人', '团队']})
        saved = self.store.update_dimensions(axes)
        self.assertEqual(saved[0]['values'], ['文档处理', '写作', '演示'])
        self.assertEqual(saved[-1]['name'], '团队')
        reopened = SkillStore(self.root)
        self.assertEqual([a['id'] for a in reopened.dimensions()], ['categories', 'tools', 'languages', 'teams'])

    def test_dimension_validation_rejects_bad_input(self):
        good = self.store.dimensions()
        for bad in ([], good + [{'id': 'categories', 'name': '重复', 'values': ['x']}],
                    [{'id': 'bad id', 'name': '名', 'values': ['x']}],
                    [{'id': 'ok', 'name': '', 'values': ['x']}],
                    [{'id': 'ok', 'name': '名', 'values': []}],
                    [{'id': 'ok', 'name': '名', 'values': ['x', '']}]):
            with self.assertRaises(ValueError):
                self.store.update_dimensions(bad)

    def test_removing_an_axis_clears_only_that_assignment(self):
        path = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(path)
        created = self.store.commit(token, [{'key': candidates[0]['key'], 'categories': {
            'categories': ['文档处理'], 'tools': ['Claude Code']}}])[0]
        self.assertEqual(created['categories'], {'categories': ['文档处理'], 'tools': ['Claude Code']})
        axes = [a for a in self.store.dimensions() if a['id'] != 'tools']
        self.store.update_dimensions(axes)
        record = self.store.get(created['id'])
        self.assertEqual(record['categories'], {'categories': ['文档处理']})

    def test_removing_a_value_removes_it_from_records(self):
        path = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(path)
        created = self.store.commit(token, [{'key': candidates[0]['key'], 'categories': {
            'categories': ['文档处理', '写作']}}])[0]
        axes = self.store.dimensions()
        axes[0]['values'] = [v for v in axes[0]['values'] if v != '写作']
        self.store.update_dimensions(axes)
        self.assertEqual(self.store.get(created['id'])['categories'], {'categories': ['文档处理']})
        self.assertTrue(created['id'])

    def test_unknown_values_are_dropped_on_save(self):
        path = build_zip(self.root / 'in.zip', {'SKILL.md': SKILL})
        token, candidates = self.store.analyze(path)
        created = self.store.commit(token, [{'key': candidates[0]['key']}])[0]
        updated = self.store.update(created['id'], {'categories': {'categories': ['不存在'], 'tools': ['通用']}})
        self.assertEqual(updated['categories'], {'tools': ['通用']})

    def test_version_one_index_is_upgraded(self):
        legacy = {'format': 'prompt-studio-skills', 'version': 1, 'skills': [
            {'id': 'a', 'name': 'old', 'description': '', 'folder': 'old', 'skillFile': 'SKILL.md',
             'files': [], 'tags': [], 'source': '', 'license': '', 'hasScripts': False, 'notes': [],
             'importedAt': '', 'updatedAt': '', 'history': [], 'origin': '.'}]}
        (self.root / 'skills').mkdir(parents=True, exist_ok=True)
        (self.root / 'skills' / 'index.json').write_text(json.dumps(legacy), encoding='utf-8')
        store = SkillStore(self.root)
        self.assertEqual(len(store.dimensions()), 3)
        self.assertEqual(store.list()[0]['categories'], {})
        self.assertEqual(json.loads((self.root / 'skills' / 'index.json').read_text(encoding='utf-8'))['version'], 2)


if __name__ == '__main__':
    unittest.main()
