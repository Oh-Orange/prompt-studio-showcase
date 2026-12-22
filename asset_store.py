"""Immutable binary images, lazy previews, and verified portable packages."""
from __future__ import annotations
import base64
import copy
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
import zipfile

from media import DATA_PATTERN, image_from_data, image_asset

REF = re.compile(r'ps-asset:([a-f0-9]{64}\.(png|jpg|webp|gif))\Z')
MIMES = {'png': 'png', 'jpg': 'jpeg', 'webp': 'webp', 'gif': 'gif'}


class AssetStore:
    def __init__(self, directory):
        self.directory = Path(directory) / 'assets'
        self.directory.mkdir(parents=True, exist_ok=True)
        self.thumbnails = self.directory / 'thumbnails'
        self.thumbnails.mkdir(exist_ok=True)

    def put(self, value):
        if REF.fullmatch(value or ''):
            self.path(value)
            return value
        image = image_from_data(value)
        raw = base64.b64decode(DATA_PATTERN.fullmatch(image['data'])[2], validate=True)
        name = image['key'][3:]
        target = self.directory / name
        if not target.exists():
            temporary = target.with_name(target.name + '.' + uuid.uuid4().hex + '.tmp')
            try:
                with temporary.open('wb') as stream:
                    stream.write(raw); stream.flush(); os.fsync(stream.fileno())
                os.replace(temporary, target)
            finally:
                temporary.unlink(missing_ok=True)
        return 'ps-asset:' + name

    def path(self, reference):
        match = REF.fullmatch(reference or '')
        if not match:
            raise ValueError('图片引用格式无效')
        path = self.directory / match[1]
        if not path.is_file():
            raise ValueError('本地图片资源缺失：' + match[1])
        return path

    def read_data(self, reference, thumbnail=False):
        path = self.path(reference)
        if thumbnail:
            thumb = self.thumbnails / (path.stem + '.png')
            if not thumb.exists():
                from PIL import Image, ImageOps
                temporary = thumb.with_name(thumb.name + '.' + uuid.uuid4().hex + '.tmp')
                try:
                    with Image.open(path) as original:
                        image = ImageOps.exif_transpose(original).convert('RGBA')
                        image.thumbnail((192, 192), Image.Resampling.LANCZOS)
                        image.save(temporary, format='PNG')
                    os.replace(temporary, thumb)
                finally:
                    temporary.unlink(missing_ok=True)
            path = thumb
        mime = MIMES.get(path.suffix[1:], 'png')
        return 'data:image/' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode('ascii')

    def externalize(self, data):
        # Only assets dictionaries are copied; prompt text/history is immutable here.
        def walk(value):
            if isinstance(value, dict):
                result = {}
                for key, item in value.items():
                    result[key] = {k: self.put(v) for k, v in item.items()} if key == 'assets' and isinstance(item, dict) else walk(item)
                return result
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value
        return walk(data)

    def hydrate(self, data):
        def walk(value):
            if isinstance(value, dict):
                return {k: {name: self.read_data(ref) if REF.fullmatch(ref or '') else ref for name, ref in v.items()}
                        if k == 'assets' and isinstance(v, dict) else walk(v) for k, v in value.items()}
            if isinstance(value, list):
                return [walk(v) for v in value]
            return value
        return walk(data)

    def references(self, data):
        result = set()
        def walk(value):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key == 'assets' and isinstance(item, dict):
                        for ref in item.values():
                            self.path(ref); result.add(ref)
                    else:
                        walk(item)
            elif isinstance(value, list):
                for item in value: walk(item)
        walk(data)
        return sorted(result)

    def write_package(self, path, data, progress=lambda *a: None, cancelled=lambda: False, skills=None):
        path = Path(path)
        from storage import FORMAT, validate_workspace, timestamp
        validate_workspace(data, allow_asset_refs=True)
        references = self.references(data)
        files = {}
        for i, ref in enumerate(references):
            if cancelled(): raise InterruptedError('已取消导出')
            image = self.path(ref)
            digest = hashlib.sha256()
            with image.open('rb') as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b''):
                    digest.update(block)
            if digest.hexdigest() != image.stem:
                raise ValueError('图片资源校验失败：' + image.name)
            files[image.name] = {'sha256': digest.hexdigest(), 'bytes': image.stat().st_size}
            progress('校验图片', i + 1, max(1, len(references)))
        payload = {'format': FORMAT, 'version': 3, 'exportedAt': timestamp(), 'data': data, 'files': files}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
        try:
            with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=5) as bundle:
                progress('打包文字与历史', 0, 1)
                with bundle.open('workspace.json', 'w') as output:
                    for text in json.JSONEncoder(ensure_ascii=False, allow_nan=False, separators=(',', ':')).iterencode(payload):
                        if cancelled(): raise InterruptedError('已取消导出')
                        output.write(text.encode('utf-8'))
                for i, ref in enumerate(references):
                    if cancelled(): raise InterruptedError('已取消导出')
                    image = self.path(ref)
                    bundle.write(image, 'assets/' + image.name, compress_type=zipfile.ZIP_STORED)
                    progress('打包图片', i + 1, max(1, len(references)))
                if skills is not None:
                    skills.write_package_members(bundle, progress)
            if cancelled(): raise InterruptedError('已取消导出')
            with temporary.open('rb+') as stream: os.fsync(stream.fileno())
            os.replace(temporary, path)
            progress('完成', 1, 1)
        finally:
            temporary.unlink(missing_ok=True)

    def read_package(self, path, progress=lambda *a: None, cancelled=lambda: False, skills=None):
        from storage import FORMAT, validate_workspace
        staged = []
        # Never extract archive member paths. Validate names, hashes and sizes first.
        with zipfile.ZipFile(path) as bundle:
            if cancelled(): raise InterruptedError('已取消导入')
            progress('读取文字与历史', 0, 1)
            infos = bundle.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)) or 'workspace.json' not in names:
                raise ValueError('迁移包清单重复或缺失')
            if bundle.getinfo('workspace.json').file_size > 512 * 1024**2:
                raise ValueError('迁移包文字数据过大')
            payload = json.loads(bundle.read('workspace.json'))
            if payload.get('format') != FORMAT or payload.get('version') != 3 or not isinstance(payload.get('files'), dict):
                raise ValueError('不支持此迁移包版本')
            data = payload.get('data')
            validate_workspace(data, allow_asset_refs=True)
            manifest = payload['files']
            skill_names = {name for name in names if name.startswith('skills/')}
            if set(names) - skill_names != {'workspace.json', *('assets/' + name for name in manifest)}:
                raise ValueError('迁移包文件清单不一致')
            if skill_names and skills is None:
                raise ValueError('迁移包包含 Skills，但当前程序不支持')
            refs = set()
            def collect(value):
                if isinstance(value, dict):
                    for k, v in value.items():
                        if k == 'assets':
                            for ref in v.values():
                                m = REF.fullmatch(ref or '')
                                if not m: raise ValueError('迁移包图片引用无效')
                                refs.add(m[1])
                        else: collect(v)
                elif isinstance(value, list):
                    for v in value: collect(v)
            collect(data)
            if refs != set(manifest): raise ValueError('迁移包图片资源缺失或多余')
            with tempfile.TemporaryDirectory(prefix='import-', dir=self.directory) as temporary:
                for i, (name, meta) in enumerate(manifest.items()):
                    if cancelled(): raise InterruptedError('已取消导入')
                    if not REF.fullmatch('ps-asset:' + name) or not isinstance(meta, dict):
                        raise ValueError('迁移包图片名称无效')
                    info = bundle.getinfo('assets/' + name)
                    if info.file_size > 16 * 1024**2 or info.file_size != meta.get('bytes'):
                        raise ValueError('迁移包图片大小不一致')
                    target = Path(temporary) / name
                    digest = hashlib.sha256()
                    with bundle.open(info) as source, target.open('wb') as output:
                        for block in iter(lambda: source.read(1024**2), b''):
                            if cancelled(): raise InterruptedError('已取消导入')
                            output.write(block); digest.update(block)
                    if digest.hexdigest() != meta.get('sha256') or digest.hexdigest() != target.stem:
                        raise ValueError('迁移包图片校验失败')
                    image = image_asset(target.read_bytes())
                    if image['key'][3:] != name: raise ValueError('迁移包图片类型不一致')
                    staged.append(target)
                    progress('校验图片', i + 1, max(1, len(manifest)))
                if cancelled(): raise InterruptedError('已取消导入')
                for target in staged:
                    destination = self.directory / target.name
                    # The staged file was fully verified; also repair a corrupt local copy.
                    if not destination.exists() or hashlib.sha256(destination.read_bytes()).hexdigest() != destination.stem:
                        os.replace(target, destination)
                        (self.thumbnails / (destination.stem + '.png')).unlink(missing_ok=True)
            if skill_names:
                skills.read_package_members(bundle, progress, cancelled)
        self.references(data)
        return data
