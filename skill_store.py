"""Local skill packages: byte-faithful import, inspection and export.

Every file is stored once, addressed by its SHA256. Parsed frontmatter is only
used for display and search; exports always rebuild the package from the stored
bytes so a round trip cannot rewrite the author's YAML.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import uuid
import zipfile
from pathlib import Path

FORMAT = 'prompt-studio-skills'
VERSION = 2
MAX_FILE_BYTES = 32 * 1024 ** 2
MAX_PACKAGE_BYTES = 200 * 1024 ** 2
MAX_FILES = 2000
MAX_TEXT_PREVIEW = 2 * 1024 ** 2
SKILL_NAMES = ('skill.md',)
SCRIPT_SUFFIXES = {'.py', '.sh', '.bash', '.zsh', '.ps1', '.bat', '.cmd', '.js', '.mjs',
                   '.cjs', '.ts', '.rb', '.pl', '.php', '.exe', '.dll', '.so', '.jar', '.vbs'}
SHA = re.compile(r'[a-f0-9]{64}\Z')
SKILL_DIMENSIONS = [
    ('categories', '类别', ['文档处理', '写作', '开发', '设计', '数据', '办公', '其他']),
    ('tools', '适用工具', ['通用', 'Claude Code', 'Codex', '其他']),
    ('languages', '语言', ['中文', '英文', '多语言']),
]


def default_dimensions():
    return [{'id': key, 'name': name, 'values': list(values)} for key, name, values in SKILL_DIMENSIONS]


def digest_file(path):
    value = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 ** 2), b''):
            value.update(block)
    return value.hexdigest()


def _scalars(raw):
    """Read the top-level scalar keys of a small YAML frontmatter block."""
    result, lines, index = {}, raw.splitlines(), 0
    while index < len(lines):
        line = lines[index]
        match = re.match(r'^([A-Za-z0-9_.-]+)\s*:\s*(.*)$', line)
        index += 1
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value in ('|', '>', '|-', '>-', '|+', '>+'):
            folded = value.startswith('>')
            chunk = []
            while index < len(lines):
                following = lines[index]
                if following.strip() and not following[:1].isspace():
                    break
                chunk.append(following.strip() if folded else following)
                index += 1
            while chunk and not chunk[-1].strip():
                chunk.pop()
            body = chunk[0].lstrip() if chunk else ''
            rest = [item.lstrip() for item in chunk[1:]]
            result[key] = body + (' ' if folded else '\n') + (' '.join(rest) if folded else '\n'.join(rest)) if rest else body
        else:
            if len(value) >= 2 and value[0] == value[-1] and value[0] in '"\'':
                value = value[1:-1]
            result[key] = value
    return result


def parse_frontmatter(text):
    """Return (fields, body) without altering the original text."""
    text = text.lstrip('\ufeff')
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].strip() != '---':
        return {}, text
    end = next((i for i in range(1, len(lines)) if lines[i].strip() in ('---', '...')), None)
    if end is None:
        return {}, text
    raw = ''.join(lines[1:end])
    return _scalars(raw), ''.join(lines[end + 1:])


def split_member(name):
    """Normalise an archive member and refuse anything that can escape the root."""
    value = name.replace('\\', '/').strip()
    while value.startswith('./'):
        value = value[2:]
    if not value or value.endswith('/'):
        return None
    if value.startswith('/') or re.match(r'^[A-Za-z]:', value):
        raise ValueError('压缩包包含绝对路径：' + name)
    parts = value.split('/')
    if any(part in ('..', '.', '') for part in parts):
        raise ValueError('压缩包包含不安全路径：' + name)
    return '/'.join(parts)


def is_text(path):
    if Path(path).suffix.lower() in {'.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.pdf',
                                     '.zip', '.gz', '.exe', '.dll', '.so', '.woff', '.woff2', '.ttf'}:
        return False
    try:
        with Path(path).open('rb') as stream:
            block = stream.read(4096)
    except OSError:
        return False
    if b'\x00' in block:
        return False
    try:
        block.decode('utf-8')
    except UnicodeDecodeError:
        return False
    return True


def folder_name(value, fallback='skill'):
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '-', str(value or '').strip())
    cleaned = re.sub(r'\s+', '-', cleaned).strip('.-')
    return cleaned[:64] or fallback


class SkillStore:
    """One index file plus content-addressed blobs beside the prompt database."""

    def __init__(self, directory):
        self.directory = Path(directory) / 'skills'
        self.files = self.directory / 'files'
        self.files.mkdir(parents=True, exist_ok=True)
        self.index_path = self.directory / 'index.json'
        self.staging = self.directory / 'staging'
        self.staging.mkdir(exist_ok=True)
        self.pending = {}
        self._index = None

    # ---- index -----------------------------------------------------------
    def _load(self):
        if self._index is not None:
            return self._index
        if not self.index_path.exists():
            self._index = {'format': FORMAT, 'version': VERSION, 'skills': [], 'dimensions': default_dimensions()}
        else:
            data = json.loads(self.index_path.read_text(encoding='utf-8'))
            if data.get('format') != FORMAT or not isinstance(data.get('skills'), list):
                raise ValueError('Skills 索引格式不受支持')
            self._index = self._migrate(data)
        return self._index

    def _migrate(self, data):
        """Version 1 has no taxonomy; add the default axes without touching files."""
        version = data.get('version')
        if version not in (1, VERSION):
            raise ValueError('Skills 索引版本不受支持')
        if version == VERSION:
            if not isinstance(data.get('dimensions'), list):
                data['dimensions'] = default_dimensions()
        else:
            data['dimensions'] = default_dimensions()
            for skill in data['skills']:
                skill.setdefault('categories', {})
            data['version'] = VERSION
            self._write(data)
        for skill in data['skills']:
            skill.setdefault('categories', {})
            skill.setdefault('tags', [])
        return data

    def _write(self, data):
        temporary = self.index_path.with_name(self.index_path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with temporary.open('w', encoding='utf-8', newline='\n') as stream:
                json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.index_path)
        finally:
            temporary.unlink(missing_ok=True)
        self._index = data

    def list(self):
        skills = self._load()['skills']
        return sorted((self._public(item) for item in skills), key=lambda item: (item['name'].lower(), item['id']))

    def dimensions(self):
        return copy.deepcopy(self._load()['dimensions'])

    def update_dimensions(self, dimensions):
        if not isinstance(dimensions, list) or not 1 <= len(dimensions) <= 12:
            raise ValueError('分类维度数量无效')
        cleaned, ids = [], set()
        for item in dimensions:
            if not isinstance(item, dict):
                raise ValueError('分类维度格式无效')
            key = item.get('id')
            name = (item.get('name') or '').strip() if isinstance(item.get('name'), str) else ''
            values = item.get('values')
            if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,23}', key) or key in ids:
                raise ValueError('分类维度编号无效或重复')
            if not name or len(name) > 12:
                raise ValueError('分类维度名称需为 1 至 12 个字符')
            if not isinstance(values, list) or len(values) > 40:
                raise ValueError('分类值数量无效')
            seen = []
            for value in values:
                if not isinstance(value, str):
                    raise ValueError('分类值格式无效')
                value = value.strip()
                if not value or len(value) > 20:
                    raise ValueError('分类值需为 1 至 20 个字符')
                if value not in seen:
                    seen.append(value)
            if not seen:
                raise ValueError('每个分类维度至少保留一个值')
            ids.add(key)
            cleaned.append({'id': key, 'name': name, 'values': seen})
        data = self._load()
        allowed = {d['id']: set(d['values']) for d in cleaned}
        for skill in data['skills']:
            categories = skill.get('categories') if isinstance(skill.get('categories'), dict) else {}
            skill['categories'] = {key: [v for v in values if v in allowed[key]]
                                   for key, values in categories.items()
                                   if key in allowed and isinstance(values, list)}
        data['dimensions'] = cleaned
        self._write(data)
        return self.dimensions()

    def _public(self, item):
        value = {key: item.get(key) for key in ('id', 'name', 'description', 'folder', 'tags', 'source',
                                                'license', 'importedAt', 'updatedAt', 'hasScripts', 'notes')}
        value['categories'] = {k: list(v) for k, v in (item.get('categories') or {}).items() if v}
        value['files'] = [{'path': f['path'], 'bytes': f['bytes'], 'text': f.get('text', False)}
                          for f in item.get('files', [])]
        value['fileCount'] = len(value['files'])
        value['bytes'] = sum(f['bytes'] for f in value['files'])
        return value

    def get(self, skill_id):
        for item in self._load()['skills']:
            if item['id'] == skill_id:
                return item
        raise ValueError('没有找到这个 skill 包')

    # ---- import ----------------------------------------------------------
    def analyze(self, path):
        """Stage a zip/folder/loose markdown file and describe the skills in it."""
        path = Path(path)
        token = uuid.uuid4().hex
        stage = self.staging / token
        stage.mkdir(parents=True)
        try:
            if path.is_dir():
                roots = self._stage_folder(path, stage)
            elif path.suffix.lower() == '.zip':
                roots = self._stage_zip(path, stage)
            elif path.suffix.lower() in ('.md', '.markdown', '.txt'):
                roots = self._stage_markdown(path, stage)
            else:
                raise ValueError('请选择 .zip 压缩包、Markdown 文件或 skill 文件夹')
            candidates = [self._describe(stage, root, index) for index, root in enumerate(roots)]
            if not candidates:
                raise ValueError('没有在压缩包中找到 SKILL.md')
            self.pending[token] = {'stage': stage, 'candidates': candidates}
            return token, [self._candidate_view(item) for item in candidates]
        except Exception:
            shutil.rmtree(stage, ignore_errors=True)
            raise

    def _candidate_view(self, item):
        return {key: item[key] for key in ('key', 'name', 'description', 'folder', 'fileCount', 'bytes',
                                           'hasScripts', 'loose', 'license', 'notes', 'skillFile')} | {
            'preview': item['preview']}

    def _stage_folder(self, path, stage):
        total, count = 0, 0
        for source in sorted(path.rglob('*')):
            if not source.is_file() or source.is_symlink():
                continue
            relative = source.relative_to(path).as_posix()
            size = source.stat().st_size
            total, count = total + size, count + 1
            if size > MAX_FILE_BYTES or total > MAX_PACKAGE_BYTES or count > MAX_FILES:
                raise ValueError('skill 文件夹过大，请精简后再导入')
            target = stage / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        return self._roots(stage)

    def _stage_zip(self, path, stage):
        total, count, seen = 0, 0, set()
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise ValueError('压缩包已损坏')
            for info in archive.infolist():
                if (info.external_attr >> 16) & 0o170000 == 0o120000:
                    raise ValueError('压缩包包含符号链接，已拒绝导入')
                relative = split_member(info.filename)
                if relative is None:
                    continue
                if relative in seen:
                    raise ValueError('压缩包包含重复文件：' + relative)
                seen.add(relative)
                total, count = total + info.file_size, count + 1
                if info.file_size > MAX_FILE_BYTES or total > MAX_PACKAGE_BYTES or count > MAX_FILES:
                    raise ValueError('skill 包过大，请精简后再导入')
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open('wb') as output:
                    shutil.copyfileobj(source, output, 1024 ** 2)
        self._strip_single_root(stage)
        return self._roots(stage)

    def _stage_markdown(self, path, stage):
        text = path.read_text(encoding='utf-8-sig', errors='replace')
        if len(text.encode('utf-8')) > MAX_FILE_BYTES:
            raise ValueError('Markdown 文件过大')
        (stage / 'SKILL.md').write_text(text, encoding='utf-8', newline='')
        return ['']

    def _strip_single_root(self, stage):
        entries = list(stage.iterdir())
        if len(entries) != 1 or not entries[0].is_dir():
            return
        alone = entries[0]
        if any(child.name.lower() == 'skill.md' for child in alone.iterdir()):
            for child in list(alone.iterdir()):
                shutil.move(str(child), str(stage / child.name))
            alone.rmdir()

    def _roots(self, stage):
        roots = []
        for path in sorted(stage.rglob('*')):
            if path.is_file() and path.name.lower() in SKILL_NAMES:
                roots.append(path.parent.relative_to(stage).as_posix())
        # Keep only the outermost copy when parents are nested.
        unique = []
        for root in roots:
            if root not in unique:
                unique.append(root)
        return unique

    def _describe(self, stage, root, index):
        base = stage if root in ('', '.') else stage / root
        skill_file = next((p for p in sorted(base.iterdir()) if p.is_file() and p.name.lower() in SKILL_NAMES), None)
        if skill_file is None:
            raise ValueError('skill 目录缺少 SKILL.md')
        raw = skill_file.read_bytes()
        text = raw.decode('utf-8-sig', errors='replace')
        fields, _ = parse_frontmatter(text)
        name = (fields.get('name') or '').strip() or (Path(root).name if root else skill_file.parent.name)
        if not name or name in ('.', ''):
            name = '未命名 skill'
        files, notes = [], []
        for path in sorted(base.rglob('*')):
            if not path.is_file():
                continue
            relative = path.relative_to(base).as_posix()
            files.append({'path': relative, 'sha256': digest_file(path), 'bytes': path.stat().st_size,
                          'text': is_text(path)})
        has_scripts = any(Path(f['path']).suffix.lower() in SCRIPT_SUFFIXES for f in files)
        if has_scripts:
            notes.append('包含可执行脚本文件；客户端只存档和导出，不会运行')
        if not fields.get('name') or not fields.get('description'):
            notes.append('SKILL.md 缺少 name 或 description，部分工具可能不会识别')
        preview = text[:MAX_TEXT_PREVIEW]
        # A package whose SKILL.md sits at the archive root has no folder to
        # inherit, so its own frontmatter name becomes the export directory.
        folder = Path(root).name if root not in ('', '.') else name
        return {'key': f'c{index}', 'name': name.strip(), 'description': (fields.get('description') or '').strip(),
                'folder': folder_name(folder), 'fileCount': len(files),
                'bytes': sum(f['bytes'] for f in files), 'hasScripts': has_scripts, 'loose': root == '',
                'license': (fields.get('license') or '').strip(), 'notes': notes, 'files': files,
                'skillFile': 'SKILL.md' if skill_file.name != 'SKILL.md' else skill_file.name,
                'preview': preview, '_raw': raw, '_root': root}

    def commit(self, token, selections):
        """Store the chosen candidates and return the created records."""
        pending = self.pending.pop(token, None)
        if not pending:
            raise ValueError('导入已过期，请重新选择文件')
        stage = pending['stage']
        created = []
        try:
            data = self._load()
            for choice in selections or []:
                candidate = next((c for c in pending['candidates'] if c['key'] == choice.get('key')), None)
                if candidate is None:
                    continue
                base = stage if candidate['_root'] in ('', '.') else stage / candidate['_root']
                name = (choice.get('name') or candidate['name']).strip() or candidate['name']
                description = choice.get('description', candidate['description'])
                folder = folder_name(choice.get('folder') or candidate['folder'] or name)
                for item in candidate['files']:
                    self._put(base / item['path'], item['sha256'])
                record = {
                    'id': uuid.uuid4().hex, 'name': name, 'description': (description or '').strip(),
                    'folder': folder, 'skillFile': candidate['skillFile'],
                    'files': [dict(f) for f in candidate['files']],
                    'tags': [t for t in (choice.get('tags') or []) if isinstance(t, str) and t.strip()][:12],
                    'categories': self._clean_categories(choice.get('categories')),
                    'source': (choice.get('source') or '').strip()[:300],
                    'license': candidate['license'], 'hasScripts': candidate['hasScripts'],
                    'notes': candidate['notes'], 'importedAt': _now(), 'updatedAt': _now(),
                    'history': [], 'origin': candidate['_root'] or '.',
                }
                data['skills'].append(record)
                created.append(self._public(record))
            self._write(data)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
        return created

    def cancel(self, token):
        pending = self.pending.pop(token, None)
        if pending:
            shutil.rmtree(pending['stage'], ignore_errors=True)

    def _put(self, path, sha):
        target = self.files / sha
        if target.exists():
            return target
        temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            shutil.copyfile(path, temporary)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target

    # ---- read / edit -----------------------------------------------------
    def blob(self, sha):
        if not SHA.match(sha or ''):
            raise ValueError('文件引用无效')
        path = self.files / sha
        if not path.is_file():
            raise ValueError('本地文件缺失，请重新导入这个 skill')
        return path

    def read_text(self, skill_id, relative=None):
        item = self.get(skill_id)
        relative = relative or item['skillFile']
        entry = next((f for f in item['files'] if f['path'] == relative), None)
        if entry is None:
            raise ValueError('这个 skill 中没有该文件')
        if not entry.get('text'):
            return {'ok': True, 'binary': True, 'bytes': entry['bytes'], 'path': relative}
        path = self.blob(entry['sha256'])
        if entry['bytes'] > MAX_TEXT_PREVIEW:
            return {'ok': True, 'binary': False, 'truncated': True, 'path': relative,
                    'text': path.read_text(encoding='utf-8', errors='replace')[:MAX_TEXT_PREVIEW]}
        return {'ok': True, 'binary': False, 'path': relative, 'text': path.read_text(encoding='utf-8', errors='replace')}

    def update(self, skill_id, values):
        data = self._load()
        item = self.get(skill_id)
        for key in ('name', 'description', 'source', 'license'):
            if key in values and isinstance(values[key], str):
                item[key] = values[key].strip()[:2000]
        if isinstance(values.get('tags'), list):
            item['tags'] = [t.strip() for t in values['tags'] if isinstance(t, str) and t.strip()][:12]
        if isinstance(values.get('categories'), dict):
            item['categories'] = self._clean_categories(values['categories'])
        if isinstance(values.get('folder'), str) and values['folder'].strip():
            item['folder'] = folder_name(values['folder'])
        item['updatedAt'] = _now()
        self._write(data)
        return self._public(item)

    def _clean_categories(self, value):
        """Keep only values that exist in the current axes."""
        if not isinstance(value, dict):
            return {}
        axes = {d['id']: set(d['values']) for d in self._load()['dimensions']}
        result = {}
        for key, values in value.items():
            if key not in axes or not isinstance(values, list):
                continue
            kept = [v for v in values if isinstance(v, str) and v in axes[key]]
            if kept:
                result[key] = kept[:8]
        return result

    def save_text(self, skill_id, relative, text):
        """Write edited bytes as a new blob, keeping the previous one as history."""
        if not isinstance(text, str) or len(text.encode('utf-8')) > MAX_TEXT_PREVIEW:
            raise ValueError('编辑内容过大')
        data = self._load()
        item = self.get(skill_id)
        entry = next((f for f in item['files'] if f['path'] == relative), None)
        if entry is None or not entry.get('text'):
            raise ValueError('只能编辑文本文件')
        raw = text.encode('utf-8')
        sha = hashlib.sha256(raw).hexdigest()
        target = self.files / sha
        if not target.exists():
            temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                temporary.write_bytes(raw)
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        item.setdefault('history', []).append({'path': relative, 'sha256': entry['sha256'],
                                                'bytes': entry['bytes'], 'replacedAt': _now()})
        item['history'] = item['history'][-20:]
        entry['sha256'], entry['bytes'] = sha, len(raw)
        if relative == item['skillFile']:
            fields, _ = parse_frontmatter(text)
            if fields.get('name'):
                item['name'] = fields['name'].strip()
            if fields.get('description'):
                item['description'] = fields['description'].strip()
            item['notes'] = [n for n in item.get('notes', []) if '缺少' not in n]
        item['updatedAt'] = _now()
        self._write(data)
        return self._public(item)

    def delete(self, skill_id):
        data = self._load()
        item = self.get(skill_id)
        data['skills'] = [s for s in data['skills'] if s['id'] != skill_id]
        self._write(data)
        live = {f['sha256'] for s in data['skills'] for f in s['files']}
        for path in self.files.iterdir():
            if path.is_file() and path.name not in live:
                path.unlink(missing_ok=True)
        return {'ok': True, 'name': item['name']}

    # ---- export ----------------------------------------------------------
    def export(self, skill_ids, path, progress=lambda *a: None):
        data = self._load()
        chosen = [self.get(sid) for sid in skill_ids] or []
        if not chosen:
            raise ValueError('请选择要导出的 skill')
        used = set()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        prefix = '' if len(chosen) == 1 else 'skills'
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                for item in chosen:
                    folder = item['folder']
                    base = folder if len(chosen) == 1 else f"{prefix}/{folder}"
                    while base.lower() in used:
                        base += '-2'
                    used.add(base.lower())
                    for index, entry in enumerate(item['files']):
                        name = f"{base}/{entry['path']}"
                        archive.write(self.blob(entry['sha256']), name,
                                      compress_type=zipfile.ZIP_STORED if not entry.get('text') else zipfile.ZIP_DEFLATED)
                        progress('打包 skill', index + 1, len(item['files']))
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
        with zipfile.ZipFile(path) as archive:
            if archive.testzip() is not None:
                raise ValueError('导出的压缩包校验失败')
        return {'path': str(path), 'skills': len(chosen), 'bytes': path.stat().st_size}

    # ---- portable migration ---------------------------------------------
    def write_package_members(self, bundle, progress=lambda *a: None):
        data = self._load()
        if not data['skills']:
            return 0
        bundle.writestr('skills/index.json', json.dumps(data, ensure_ascii=False, separators=(',', ':')))
        live = sorted({f['sha256'] for s in data['skills'] for f in s['files']})
        for index, sha in enumerate(live):
            bundle.write(self.blob(sha), 'skills/files/' + sha, compress_type=zipfile.ZIP_STORED)
            progress('打包 skill 文件', index + 1, len(live))
        return len(live)

    def read_package_members(self, bundle, progress=lambda *a: None, cancelled=lambda: False):
        names = [n for n in bundle.namelist() if n.startswith('skills/')]
        if not names:
            return 0
        if 'skills/index.json' not in names:
            raise ValueError('迁移包缺少 Skills 索引')
        payload = json.loads(bundle.read('skills/index.json'))
        if payload.get('format') != FORMAT or payload.get('version') != VERSION or not isinstance(payload.get('skills'), list):
            raise ValueError('迁移包 Skills 索引无效')
        expected = {'skills/index.json'}
        staged = []
        for skill in payload['skills']:
            for entry in skill.get('files', []):
                sha = entry.get('sha256')
                if not SHA.match(sha or ''):
                    raise ValueError('迁移包 skill 文件引用无效')
                name = 'skills/files/' + sha
                expected.add(name)
                if any(item[0] == sha for item in staged):
                    continue
                info = bundle.getinfo(name)
                if info.file_size > MAX_FILE_BYTES:
                    raise ValueError('迁移包 skill 文件过大')
                target = self.files / (sha + '.import')
                value = hashlib.sha256()
                with bundle.open(info) as source, target.open('wb') as output:
                    for block in iter(lambda: source.read(1024 ** 2), b''):
                        if cancelled():
                            raise InterruptedError('已取消导入')
                        output.write(block)
                        value.update(block)
                if value.hexdigest() != sha:
                    target.unlink(missing_ok=True)
                    raise ValueError('迁移包 skill 文件校验失败')
                staged.append((sha, target))
        if set(names) != expected:
            raise ValueError('迁移包 skill 文件清单不一致')
        for index, (sha, target) in enumerate(staged):
            os.replace(target, self.files / sha)
            progress('恢复 skill 文件', index + 1, len(staged))
        for skill in payload['skills']:
            skill['history'] = skill.get('history', [])
        self._write(payload)
        live = {f['sha256'] for s in payload['skills'] for f in s['files']}
        for path in self.files.iterdir():
            if path.is_file() and path.name not in live:
                path.unlink(missing_ok=True)
        return len(payload['skills'])


def _now():
    import datetime as dt
    return dt.datetime.now().astimezone().isoformat(timespec='seconds')
