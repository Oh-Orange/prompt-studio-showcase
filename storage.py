"""Transactional, local-only storage for Prompt Studio."""
from __future__ import annotations

import copy
import datetime as dt
import json
import os
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from workspace_records import encode_records, decode_records, validate_sections
from asset_store import AssetStore, REF

FORMAT = 'prompt-studio-workspace'
DIMENSIONS = [
    ('productTypes', '产品分类', ['写作助手', '编程助手', '数据分析', '图像生成', '办公自动化', '其他']),
    ('audiences', '适用人群', ['通用', '个人', '专业用户']),
    ('directions', '产品方向', ['效率', '创作', '学习', '分析']),
    ('purposes', '提示词用途', ['内容整理', '文案写作', '代码辅助', '数据分析']),
    ('modules', '提示词模块', ['角色设定', '任务说明', '技能', '输出格式', '示例', '参考资料', '检查清单']),
    ('platforms', '适用平台', ['通用', '其他']),
    ('scenes', '适用场景', ['日常问答', '内容创作', '学习辅导', '产品问答']),
    ('tags', '自由标签', ['通用', '示例', '模板', '写作', '整理', '分析']),
]


def timestamp():
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')


def empty_workspace():
    return {
        'schema': 'prompt-studio-prototype/1', 'formatRevision': 2,
        'projects': [], 'library': [],
        'dimensions': [{'id': key, 'name': name, 'values': list(values)} for key, name, values in DIMENSIONS],
        'settings': {'theme': 'light', 'fontSize': 14, 'split': 50, 'autoBackup': True,
                     'backupKeep': 10, 'defaultView': 'split', 'navigationCollapsed': False},
        'assets': {}, 'variableDefs': {'today': '日期', 'place': '地点', 'notes': '备注'},
        'recoverySnapshots': [], 'backups': [], 'deletedProjects': [], 'deletedModules': [],
    }


def normalize_legacy(data):
    """Accept exported prototype data, without changing prompt expressions."""
    data = copy.deepcopy(data)
    defaults = empty_workspace()
    for key in ('dimensions', 'settings', 'assets', 'variableDefs', 'recoverySnapshots', 'backups'):
        data.setdefault(key, copy.deepcopy(defaults[key]))
    data['formatRevision'] = 2
    for key, value in defaults['settings'].items():
        data['settings'].setdefault(key, value)
    # The old toggle hid the wrong column; its meaning must not carry forward.
    data['settings'].pop('moduleSidebarCollapsed', None)
    for project in data.get('projects', []):
        project.setdefault('productTypes', [])
        project.setdefault('directions', [])
        project.setdefault('purpose', '内容整理')
        project.setdefault('photo', '')
        project.setdefault('customDimensions', {})
        project.setdefault('modules', list(dict.fromkeys(['角色设定', '任务说明', '技能'] + [e['module'] for e in project.get('entries', [])])))
        project.setdefault('moduleKinds', {m: 'skill' if m == '技能' else 'text' for m in project['modules']})
    for entry in data.get('library', []) + [e for p in data.get('projects', []) for e in p.get('entries', [])]:
        entry.setdefault('kind', 'skill' if entry.get('module') == '技能' else 'text')
        for key in ('productTypes', 'audiences', 'directions', 'scenes', 'tags', 'recoveries'):
            entry.setdefault(key, [])
        entry.setdefault('customDimensions', {})
        entry.setdefault('purpose', '内容整理')
        entry.setdefault('platform', '通用')
        entry.setdefault('admission', '')
    for snapshot in data.get('recoverySnapshots', []):
        snapshot['data'] = normalize_legacy(snapshot['data'])
    return data


def materialize_project_skills(data):
    """Upgrade pinned public skills into project entries without losing history."""
    data = copy.deepcopy(data)
    library = {e['id']: e for e in data['library']}
    for project in data['projects']:
        for ref in project['skills']:
            source = library[ref['id']]
            version = next(v for v in source['versions'] if v['number'] == ref['version'])
            module = next((m for m in project['modules'] if project['moduleKinds'][m] == 'skill'), None)
            if module is None:
                module = '技能'
                while module in project['modules']:
                    module += ' '
                project['modules'].append(module)
                project['moduleKinds'][module] = 'skill'
            entry_id = 'project-skill-' + project['id'] + '-' + source['id']
            if not any(e['id'] == entry_id for e in project['entries']):
                entry = copy.deepcopy(source)
                entry.update(copy.deepcopy(version.get('metadata', {})))
                entry.update(id=entry_id, module=module, kind='skill',
                             body=version['body'], admission=version['admission'],
                             tags=copy.deepcopy(version.get('tags', source['tags'])),
                             recoveries=[], source=source['name'] + ' · V' + str(ref['version']),
                             sourceInfo={'libraryId': source['id'], 'name': source['name'],
                                         'version': ref['version'], 'copiedAt': timestamp()})
                entry.pop('parts', None)
                entry.pop('separator', None)
                if 'parts' in version:
                    entry['parts'] = copy.deepcopy(version['parts'])
                    entry['separator'] = version.get('separator', '\n\n')
                project['entries'].append(entry)
            project['comboOrder'] = [entry_id if x == ref['id'] else x for x in project['comboOrder']]
            project['excluded'] = [entry_id if x == ref['id'] else x for x in project['excluded']]
            project['selectedVersions'][entry_id] = project['selectedVersions'].pop(ref['id'], ref['version'])
        project['skills'] = []
        for combo in project['combos']:
            for item in combo['items']:
                if item.get('archived') or any(e['id'] == item['id'] for e in project['entries']):
                    continue
                if item['id'] in library:
                    item['archived'] = True
                    item['sourceSnapshot'] = copy.deepcopy(library[item['id']])
    for snapshot in data['recoverySnapshots']:
        snapshot['data'] = materialize_project_skills(snapshot['data'])
    return data


def validate_workspace(data, depth=0, allow_asset_refs=False):
    """Validate at the disk boundary, including photos and pinned references."""
    def require(condition, message):
        if not condition:
            raise ValueError(message)

    def strings(value):
        return isinstance(value, list) and all(isinstance(x, str) for x in value)

    def unique(items):
        return len(set(items)) == len(items)

    def entry(e):
        require(isinstance(e, dict), '提示词格式无效')
        require(all(isinstance(e.get(k), str) for k in ('id', 'name', 'module', 'body', 'admission')), '提示词缺少名称或正文')
        require(isinstance(e.get('versions'), list) and isinstance(e.get('recoveries'), list), '提示词缺少版本历史')
        require(all(strings(e.get(k)) for k in ('tags', 'productTypes', 'audiences', 'directions', 'scenes')), '提示词分类格式无效')
        require(isinstance(e.get('customDimensions'), dict) and all(strings(v) for v in e['customDimensions'].values()), '自定义分类格式无效')
        for v in e['versions']:
            require(isinstance(v, dict) and type(v.get('number')) is int and v['number'] > 0, '版本编号无效')
            require(all(isinstance(v.get(k), str) for k in ('body', 'admission', 'summary')), '版本正文或修改说明缺失')
        require(unique([v['number'] for v in e['versions']]), '版本编号重复')
        validate_sections(e)
        for v in e['versions']:
            validate_sections(v)

    require(depth <= 8 and isinstance(data, dict), '工作区格式无效')
    require(data.get('schema') == 'prompt-studio-prototype/1', '不支持此数据包格式')
    require(all(isinstance(data.get(k), list) for k in ('projects', 'library', 'dimensions', 'recoverySnapshots')), '工作区清单缺失')
    dims = data['dimensions']
    require(all(isinstance(d, dict) and isinstance(d.get('id'), str) and isinstance(d.get('name'), str)
                and strings(d.get('values')) and unique(d['values']) for d in dims), '分类维度格式无效')
    require(unique([d['id'] for d in dims]), '分类维度编号重复')
    require(all(any(d['id'] == key for d in dims) for key, _, _ in DIMENSIONS), '基础分类维度缺失')
    settings = data.get('settings', {})
    require(isinstance(settings, dict) and settings.get('theme') in ('light', 'dark')
            and settings.get('defaultView') in ('split', 'source', 'preview'), '界面设置无效')
    require(type(settings.get('fontSize')) in (int, float) and 11 <= settings['fontSize'] <= 24, '字号设置无效')
    require(type(settings.get('split')) in (int, float) and 28 <= settings['split'] <= 72, '分屏设置无效')
    require(type(settings.get('backupKeep')) is int and 1 <= settings['backupKeep'] <= 30, '备份设置无效')
    require(isinstance(data.get('variableDefs'), dict) and all(isinstance(v, str) for v in data['variableDefs'].values()), '变量定义无效')
    assets = data.get('assets')
    require(isinstance(assets, dict), '图片资源缺失')
    require(all(isinstance(v, str) and (re.fullmatch(r'data:image/(?:png|jpeg|webp|gif);base64,[A-Za-z0-9+/=]+', v) or allow_asset_refs and REF.fullmatch(v))
                for v in assets.values()), '图片资源无效')
    from media import validate_image_references
    validate_image_references(data)
    for e in data['library']:
        entry(e)
    require(unique([e['id'] for e in data['library']]), '公共库编号重复')
    library = {e['id']: e for e in data['library']}
    for p in data['projects']:
        require(isinstance(p, dict) and all(isinstance(p.get(k), str) for k in ('id', 'name', 'desc', 'audience')), '项目资料无效')
        require(all(strings(p.get(k)) for k in ('modules', 'tags', 'productTypes', 'directions', 'comboOrder', 'excluded')), '项目模块或分类无效')
        require(unique(p['modules']) and isinstance(p.get('moduleKinds'), dict) and isinstance(p.get('selectedVersions'), dict), '模块配置无效')
        require(all(p['moduleKinds'].get(m) in ('text', 'skill') for m in p['modules']), '模块类型缺失')
        require(isinstance(p.get('customDimensions'), dict) and all(strings(v) for v in p['customDimensions'].values()), '项目自定义分类无效')
        require(all(isinstance(p.get(k), list) for k in ('entries', 'skills', 'combos', 'usage')), '项目内容清单缺失')
        require(not p.get('photo') or p['photo'] in assets, '产品照片缺失')
        for e in p['entries']:
            entry(e)
            require(e['module'] in p['modules'], '提示词关联了不存在的项目模块')
        require(unique([e['id'] for e in p['entries']]), '项目提示词编号重复')
        for ref in p['skills']:
            e = library.get(ref.get('id'))
            require(e and (e.get('kind') == 'skill' or e['module'] == '技能')
                    and any(v['number'] == ref.get('version') for v in e['versions']), '项目技能或选用版本缺失')
        require(unique([s['id'] for s in p['skills']]), '项目技能重复')
        sources = {**library, **{e['id']: e for e in p['entries']}}
        for combo in p['combos']:
            require(isinstance(combo, dict) and all(isinstance(combo.get(k), str) for k in ('id', 'name', 'note', 'body'))
                    and isinstance(combo.get('items'), list), '组合快照无效')
            for item in combo['items']:
                require(isinstance(item, dict) and isinstance(item.get('body'), str) and type(item.get('number')) is int, '组合条目无效')
                e = sources.get(item.get('id'))
                if item.get('archived'):
                    e = item.get('sourceSnapshot')
                    entry(e)
                    require(e['id'] == item.get('id'), '组合历史来源不一致')
                require(e and any(v['number'] == item['number'] for v in e['versions']), '组合使用的提示词版本缺失')
        require(all(u.get('comboId') in [c['id'] for c in p['combos']] for u in p['usage']), '使用记录关联组合缺失')
    require(unique([p['id'] for p in data['projects']]), '项目编号重复')
    for snapshot in data['recoverySnapshots']:
        require(isinstance(snapshot, dict) and isinstance(snapshot.get('id'), str) and isinstance(snapshot.get('label'), str), '恢复点无效')
        validate_workspace(snapshot.get('data'), depth + 1, allow_asset_refs)


def read_payload(path):
    path = Path(path)
    if path.suffix.lower() == '.zip':
        # Standalone compatibility reader; the desktop stages directly in its asset store.
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            assets = AssetStore(folder)
            return assets.hydrate(assets.read_package(path))
    candidate = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if isinstance(candidate, dict) and 'format' in candidate:
        if candidate.get('format') != FORMAT or candidate.get('version') not in (2, 3):
            raise ValueError('不支持此数据包版本')
        if candidate.get('version') == 3:
            data = candidate.get('data')
            validate_workspace(data, allow_asset_refs=True)
            assets = AssetStore(path.parent.parent if path.parent.name == 'backups' else path.parent)
            return assets.hydrate(data)
        candidate = candidate.get('data')
        data = candidate
    elif isinstance(candidate, dict) and candidate.get('formatRevision') == 2:
        data = candidate
    else:
        data = normalize_legacy(candidate)
    validate_workspace(data)
    data = materialize_project_skills(data)
    validate_workspace(data)
    return data


def write_json(path, data):
    """Atomic replacement; no half-written export on interruption."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with temp.open('w', encoding='utf-8', newline='\n') as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class WorkspaceStore:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / 'workspace.sqlite3'
        self.backups = self.directory / 'backups'
        self.backups.mkdir(exist_ok=True)
        self.assets = AssetStore(self.directory)
        self.lock = threading.RLock()
        self.connection = sqlite3.connect(self.path, check_same_thread=False)
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('PRAGMA synchronous=FULL')
        self.connection.execute('CREATE TABLE IF NOT EXISTS workspace (id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, body TEXT NOT NULL)')
        self.connection.execute('CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        self.connection.execute('CREATE TABLE IF NOT EXISTS records (key TEXT PRIMARY KEY, body TEXT NOT NULL)')
        if not self.connection.execute('SELECT 1 FROM workspace').fetchone():
            with self.connection:
                self.connection.execute('INSERT INTO workspace VALUES (1,0,?)', (json.dumps(empty_workspace(), ensure_ascii=False),))
        self._records = None
        self.last_save_stats = {}

    def _read(self):
        revision, body = self.connection.execute('SELECT revision,body FROM workspace WHERE id=1').fetchone()
        if self.connection.execute("SELECT 1 FROM metadata WHERE key='recordFormat' AND value='3'").fetchone():
            records = dict(self.connection.execute('SELECT key,body FROM records'))
            data = decode_records(records)
            validate_workspace(data, allow_asset_refs=True)
            self.assets.references(data)
            self._records = records
            return revision, data
        data = json.loads(body)
        validate_workspace(data)
        # Preserve the complete original SQLite snapshot before the first conversion.
        migration = self.directory / 'migration-before-v1.1.0.sqlite3'
        if revision and not migration.exists():
            temporary = migration.with_suffix('.tmp')
            try:
                from contextlib import closing
                with closing(sqlite3.connect(temporary)) as target:
                    self.connection.backup(target)
                os.replace(temporary, migration)
            finally:
                temporary.unlink(missing_ok=True)
        external = self.assets.externalize(materialize_project_skills(data))
        records = encode_records(external)
        with self.connection:
            self.connection.executemany('INSERT OR REPLACE INTO records VALUES (?,?)', records.items())
            self.connection.execute("INSERT OR REPLACE INTO metadata VALUES ('recordFormat','3')")
            self.connection.execute('UPDATE workspace SET body=? WHERE id=1', ('{"storageFormat":3}',))
        self._records = records
        return revision, external

    def load(self, hydrate=True):
        with self.lock:
            revision, data = self._read()
            return {'revision': revision, 'data': self.assets.hydrate(data) if hydrate else data, 'directory': str(self.directory)}

    def settings(self):
        with self.lock:
            record = self.connection.execute("SELECT body FROM records WHERE key='[]'").fetchone()
            if record:
                return json.loads(record[0])['settings']
            return json.loads(self.connection.execute('SELECT body FROM workspace WHERE id=1').fetchone()[0])['settings']

    def _backup(self, label, data):
        name = dt.datetime.now().strftime('%Y%m%d-%H%M%S-%f') + '-' + label + '.json'
        write_json(self.backups / name, {'format': FORMAT, 'version': 3, 'exportedAt': timestamp(), 'data': data})

    def save(self, data, expected_revision, reason='edit'):
        with self.lock:
            current = self.load(hydrate=False)
            if current['revision'] != expected_revision:
                raise ValueError('工作区已被其他窗口修改，请重新打开客户端再编辑')
            if isinstance(data, dict) and data.get('__recordPatch') == 3:
                require = lambda good: None if good else (_ for _ in ()).throw(ValueError('保存记录格式无效'))
                require(isinstance(data.get('changed'), dict) and isinstance(data.get('deleted'), list))
                records = dict(self._records)
                for key in data['deleted']:
                    require(isinstance(key, str)); records.pop(key, None)
                for key, value in data['changed'].items():
                    require(isinstance(key, str) and isinstance(value, str)); json.loads(value); records[key] = value
                candidate = decode_records(records)
            else:
                candidate = data
            validate_workspace(candidate, allow_asset_refs=True)
            candidate = self.assets.externalize(materialize_project_skills(candidate))
            validate_workspace(candidate, allow_asset_refs=True)
            self.assets.references(candidate)
            records = encode_records(candidate)
            changed = {k: v for k, v in records.items() if self._records.get(k) != v}
            deleted = set(self._records) - set(records)
            today = dt.date.today().isoformat()
            last = self.connection.execute("SELECT value FROM metadata WHERE key='backupDate'").fetchone()
            daily = candidate['settings'].get('autoBackup', True) and (not last or last[0] != today)
            if reason == 'restore' or daily:
                self._backup('恢复前' if reason == 'restore' else '每日编辑前', current['data'])
            with self.connection:
                updated = self.connection.execute('UPDATE workspace SET revision=revision+1 WHERE id=1 AND revision=?', (expected_revision,))
                if updated.rowcount != 1:
                    raise ValueError('保存版本冲突')
                if daily:
                    self.connection.execute("INSERT OR REPLACE INTO metadata VALUES ('backupDate',?)", (today,))
                self.connection.executemany('INSERT OR REPLACE INTO records VALUES (?,?)', changed.items())
                self.connection.executemany('DELETE FROM records WHERE key=?', ((k,) for k in deleted))
            self._records = records
            self.last_save_stats = {'recordsWritten': len(changed), 'recordsDeleted': len(deleted),
                                    'bytesWritten': sum(len(v.encode('utf-8')) for v in changed.values())}
            # Only our generated backups are pruned; user exports are elsewhere.
            files = sorted(self.backups.glob('*.json'))
            for path in files[:-candidate['settings']['backupKeep']]:
                try:
                    path.unlink()
                except OSError:
                    # The transaction already committed; cleanup failure cannot
                    # make the client retry with an obsolete revision.
                    pass
            return {'revision': expected_revision + 1, 'savedAt': timestamp(), **self.last_save_stats}

    def backup_list(self):
        with self.lock:
            return [{'name': p.name, 'size': p.stat().st_size} for p in sorted(self.backups.glob('*.json'), reverse=True)]

    def close(self):
        with self.lock:
            self.connection.close()
