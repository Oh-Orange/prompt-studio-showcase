"""Stable JSON records: edit one prompt without rewriting unrelated history."""
from __future__ import annotations
import json

COLLECTIONS = {'projects', 'library', 'entries', 'versions', 'combos', 'recoveries',
               'recoverySnapshots', 'deletedProjects', 'deletedModules'}


def encode_records(data):
    records = {}
    def key(path):
        return json.dumps(path, ensure_ascii=False, separators=(',', ':'))
    def walk(value, path):
        if isinstance(value, dict):
            result = {}
            for field, item in value.items():
                if field in COLLECTIONS and isinstance(item, list):
                    items = []
                    for index, child in enumerate(item):
                        if isinstance(child, dict):
                            identity = str(child.get('id', child.get('number', index)))
                            child_key = key(path + [field, identity])
                            if child_key in records:
                                raise ValueError('数据记录编号重复')
                            records[child_key] = json.dumps(walk(child, path + [field, identity]), ensure_ascii=False, separators=(',', ':'), allow_nan=False)
                            items.append({'$ps_record': child_key})
                        else:
                            items.append(walk(child, path + [field, str(index)]))
                    result[field] = items
                else:
                    result[field] = walk(item, path + [field])
            return result
        if isinstance(value, list):
            return [walk(item, path + [str(i)]) for i, item in enumerate(value)]
        return value
    root = walk(data, [])
    records['[]'] = json.dumps(root, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return records


def decode_records(records):
    active = set()
    def walk(value, depth=0):
        if depth > 120:
            raise ValueError('数据记录层级过深')
        if isinstance(value, dict):
            if set(value) == {'$ps_record'}:
                name = value['$ps_record']
                if not isinstance(name, str) or name not in records or name in active:
                    raise ValueError('数据记录缺失或循环引用')
                active.add(name)
                try:
                    return walk(json.loads(records[name]), depth + 1)
                finally:
                    active.remove(name)
            return {k: walk(v, depth + 1) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, depth + 1) for v in value]
        return value
    if '[]' not in records:
        raise ValueError('工作区入口记录缺失')
    return walk(json.loads(records['[]']))


def validate_sections(value):
    if 'parts' not in value:
        return
    parts = value['parts']
    if not isinstance(parts, list) or not isinstance(value.get('separator', '\n\n'), str):
        raise ValueError('提示词分段格式无效')
    ids, names = set(), set()
    for p in parts:
        if not isinstance(p, dict) or not all(isinstance(p.get(k), str) for k in ('id', 'name', 'text')):
            raise ValueError('分段名称或正文缺失')
        if not p['id'] or not p['name'].strip() or p['id'] in ids or p['name'].strip() in names:
            raise ValueError('分段名称或编号为空、重复')
        ids.add(p['id']); names.add(p['name'].strip())
    # Compatibility body is derived, so old search/export paths remain accurate.
    expected = value.get('separator', '\n\n').join(p['text'] for p in parts)
    if value.get('body') != expected or value.get('admission', '') != '':
        raise ValueError('分段拼接结果与正文不一致')
