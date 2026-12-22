"""Immutable local image copies and portable Markdown bundles."""
from __future__ import annotations

import base64
import hashlib
import io
import os
from pathlib import Path
import re
import uuid
from urllib.parse import unquote, urlsplit
import zipfile

MAX_IMAGE_BYTES = 16 * 1024 * 1024
ASSET_PATTERN = re.compile(r'(?<![\w/])assets/(ps-[a-f0-9]{64}\.(?:png|jpg|webp|gif))(?![\w.])')
DATA_PATTERN = re.compile(r'data:image/(png|jpeg|webp|gif);base64,([A-Za-z0-9+/=]+)\Z')


def image_asset(raw):
    from PIL import Image
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise ValueError('图片为空或超过 16 MB，请缩小后再插入')
    with Image.open(io.BytesIO(raw)) as image:
        formats = {'PNG': ('png', 'png'), 'JPEG': ('jpg', 'jpeg'), 'WEBP': ('webp', 'webp'), 'GIF': ('gif', 'gif')}
        if image.format not in formats:
            raise ValueError('请使用 PNG、JPG、WebP 或 GIF 图片')
        if image.width * image.height > 40_000_000:
            raise ValueError('图片分辨率过大，请缩小后再插入')
        extension, mime = formats[image.format]
        image.verify()
    key = 'ps-' + hashlib.sha256(raw).hexdigest() + '.' + extension
    return {'key': key, 'reference': 'assets/' + key,
            'data': 'data:image/' + mime + ';base64,' + base64.b64encode(raw).decode('ascii')}


def image_from_data(value):
    match = DATA_PATTERN.fullmatch(value) if isinstance(value, str) else None
    if not match or len(value) > MAX_IMAGE_BYTES * 4 // 3 + 100:
        raise ValueError('图片数据格式无效')
    return image_asset(base64.b64decode(match[2], validate=True))


def markdown_image_destinations(text):
    """Yield destinations, excluding fenced code and inline code examples."""
    fence = None
    offset = 0
    visible = []
    for line in text.splitlines(keepends=True):
        marker = re.match(r'^ {0,3}(`{3,}|~{3,})', line)
        if marker:
            if fence is None:
                fence = marker[1]
            elif marker[1][0] == fence[0] and len(marker[1]) >= len(fence):
                fence = None
            visible.append(' ' * len(line))
        elif fence or line.startswith(('    ', '\t')):
            visible.append(' ' * len(line))
        else:
            visible.append(re.sub(r'(`+).*?\1', lambda m: ' ' * len(m[0]), line))
        offset += len(line)
    visible = ''.join(visible)
    pattern = re.compile(r'!\[(?:\\.|[^\]\\])*\]\(\s*(?:<(?P<angle>[^>\n]+)>|(?P<plain>(?:\\.|[^\s()\\]|\([^()\n]*\))+))', re.M)
    for match in pattern.finditer(visible):
        group = 'angle' if match['angle'] is not None else 'plain'
        yield match.start(group), match.end(group), text[match.start(group):match.end(group)]
    # Reference-style images may share a normal link definition.
    used = set()
    for match in re.finditer(r'!\[([^\]\n]*)\](?:\[([^\]\n]*)\])?(?!\()', visible):
        used.add((match[2] or match[1]).strip().casefold())
    for match in re.finditer(r'^ {0,3}\[([^\]\n]+)\]:\s*(?:<([^>\n]+)>|(\S+))', visible, re.M):
        if match[1].strip().casefold() in used:
            group = 2 if match[2] is not None else 3
            yield match.start(group), match.end(group), text[match.start(group):match.end(group)]


def import_markdown_images(text, directory):
    assets, replacements, missing = {}, [], []
    for start, end, destination in markdown_image_destinations(text):
        value = unquote(re.sub(r'\\([ ()])', r'\1', destination))
        if urlsplit(value).scheme or value.startswith('//'):
            continue
        try:
            path = (Path(directory) / value.replace('/', os.sep)).resolve()
            asset = image_asset(path.read_bytes())
            assets[asset['key']] = asset['data']
            replacements.append((start, end, asset['reference']))
        except (OSError, ValueError, SyntaxError):
            missing.append(destination)
    for start, end, value in sorted(replacements, reverse=True):
        text = text[:start] + value + text[end:]
    return text, assets, list(dict.fromkeys(missing))


def write_markdown_bundle(path, documents, assets):
    """Bundle actual image references and deduplicate across every document."""
    path = Path(path)
    images = {}
    for name, body in documents:
        for _, _, destination in markdown_image_destinations(body):
            match = ASSET_PATTERN.fullmatch(destination)
            if match:
                key = match[1]
                value = assets.get(key)
                if value is None:
                    raise ValueError('正文图片缺失：' + key)
                image = image_from_data(value)
                if image['key'] != key:
                    raise ValueError('正文图片内容与引用不一致')
                images[key] = base64.b64decode(DATA_PATTERN.fullmatch(value)[2], validate=True)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, body in documents:
                archive.writestr(name, body.encode('utf-8'))
            for key, raw in images.items():
                archive.writestr('assets/' + key, raw)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def validate_image_references(data):
    """Historical text and deleted snapshots must retain their immutable assets."""
    assets = data.get('assets', {})
    def walk(value):
        if isinstance(value, dict):
            for key, item in value.items():
                if key not in ('assets', 'recoverySnapshots'):
                    walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif isinstance(value, str):
            for _, _, destination in markdown_image_destinations(value) if '![' in value else []:
                match = ASSET_PATTERN.fullmatch(destination)
                if match and match[1] not in assets:
                    raise ValueError('正文或历史版本中的图片缺失，无法完整恢复')
    walk(data)
