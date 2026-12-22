"""Windows entry point and native file bridge."""
from __future__ import annotations

import argparse
import base64
import ctypes
import json
import logging
import os
import re
import sys
import threading
import time
import zipfile
from pathlib import Path

from storage import WorkspaceStore, read_payload, validate_workspace, write_json
from window_style import WindowStyle, colorref
from window_runtime import WindowRuntime, configure_logging
from media import image_asset, image_from_data, import_markdown_images, write_markdown_bundle
from skill_store import SkillStore
import uuid
import zlib

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))


def build_html(initial=None):
    html = (ROOT / '界面原型-v2.html').read_text(encoding='utf-8')
    # Only the UI shell travels through NavigateToString (2 MiB limit).
    # Workspace data is fetched separately in bounded native bridge responses.
    start = "let db;try{db=JSON.parse(localStorage.getItem(STORAGE)||localStorage.getItem('prompt-studio-prototype-v1')||'null')}catch{}if(!db||db.schema!=='prompt-studio-prototype/1')db=seed();"
    if start not in html:
        raise ValueError('客户端初始化入口与界面版本不一致')
    html = html.replace(start, 'let db=window.DESKTOP_BOOT.data;')
    html = html.replace("function persist(){try{localStorage.setItem(STORAGE,JSON.stringify(db));storageError=false;return true}catch{storageError=true;toast('浏览器保存失败，请导出示例数据包保留本次内容');return false}}", 'function persist(){return true}')
    html = html.replace("const v1Seed=seed,", "const v1Seed=()=>window.DESKTOP_BOOT.data,")
    html = html.replace('restorePayload(state.pendingBackup);closeModal();', 'await restorePayload(state.pendingBackup);closeModal();')
    html = html.replace('fontSize:13', 'fontSize:14')
    css = '\n'.join((ROOT / name).read_text(encoding='utf-8') for name in ('desktop.css', 'focus.css', 'rich.css', 'sections.css', 'skills.css'))
    script = '\n'.join((ROOT / name).read_text(encoding='utf-8') for name in ('focus.js', 'desktop.js', 'rich.js', 'sections.js', 'performance.js', 'skills.js'))
    html = html.replace('</head>', '<style>' + css + '</style></head>')
    html = html.replace('</body>', '<script>\n' + script + '\n</script></body>')
    scripts = re.findall(r'<script>(.*?)</script>', html, flags=re.S)
    html = re.sub(r'<script>.*?</script>', '', html, flags=re.S)
    scripts_json = json.dumps(scripts, ensure_ascii=True).replace('<', '\\u003c').replace('>', '\\u003e').replace('&', '\\u0026')
    startup = (ROOT / 'startup.js').read_text(encoding='utf-8')
    html = html.replace('</body>', '<script>window.__uiScripts=' + scripts_json + ';\n' + startup + '\n</script></body>')
    if len(html.encode('utf-16-le')) >= 2 * 1024 * 1024:
        raise ValueError('界面资源超过加载上限，请联系维护者；工作区数据未修改')
    return html


class DesktopApi:
    def __init__(self, store):
        self._store = store
        self._window = None
        self._allow_close = False
        self._close_pending = False
        self._close_lock = threading.Lock()
        self._style = None
        self._runtime = None
        self._phase = 'starting'
        self._ready_event = threading.Event()
        self._close_event = threading.Event()
        self._close_id = 0
        self._close_result = None
        self._bootstrap = None
        self._bootstrap_lock = threading.Lock()
        self._close_timeout = 15
        self._preview_resources = {}
        self._jobs = {}
        self._jobs_lock = threading.Lock()
        self._asset_cache = {}
        self._skill_store = None

    @property
    def _skills(self):
        # Created on first use so lightweight tests can supply a partial store.
        if self._skill_store is None:
            self._skill_store = SkillStore(self._store.directory)
        return self._skill_store

    def begin_bootstrap(self):
        with self._bootstrap_lock:
            if self._phase in ('failed', 'closed'):
                return {'ok': False, 'error': '启动已停止，请重新打开客户端'}
            initial = self._store.load(hydrate=False)
            if getattr(self, '_reliability_check', False):
                initial['reliabilityCheck'] = True
            encoded = json.dumps(initial, ensure_ascii=False, allow_nan=False)
            compressed = len(encoded) > 512 * 1024
            self._bootstrap = base64.b64encode(zlib.compress(encoded.encode('utf-8'), 3)).decode('ascii') if compressed else json.dumps(initial, ensure_ascii=True, allow_nan=False)
            logging.info('Workspace transfer: revision=%s chars=%s', initial['revision'], len(self._bootstrap))
            return {'ok': True, 'compressed': compressed, 'chunks': (len(self._bootstrap) + 32767) // 32768}

    def read_bootstrap_chunk(self, index):
        with self._bootstrap_lock:
            if self._bootstrap is None or type(index) is not int or index < 0 or index * 32768 >= len(self._bootstrap):
                raise ValueError('工作区加载请求无效')
            return self._bootstrap[index * 32768:(index + 1) * 32768]

    def read_preview_resource(self, name, index=0):
        if name not in ('markdown-it.min.js', 'highlight.min.js', 'mermaid.min.js', 'record-worker.js') or type(index) is not int or index < 0:
            raise ValueError('预览资源请求无效')
        if name not in self._preview_resources:
            self._preview_resources[name] = (ROOT / ('' if name == 'record-worker.js' else 'vendor') / name).read_text(encoding='utf-8')
        value = self._preview_resources[name]
        # Resources never become part of NavigateToString or workspace data.
        start = index * 32768
        if start >= len(value):
            raise ValueError('预览资源请求越界')
        return {'text': value[start:start + 32768], 'chunks': (len(value) + 32767) // 32768}

    def ui_ready(self):
        with self._close_lock:
            if self._phase != 'starting':
                return {'ok': False}
            self._phase = 'ready'
            self._ready_event.set()
        with self._bootstrap_lock:
            self._bootstrap = None
        logging.info('Workspace UI ready')
        if self._runtime:
            self._runtime.show_workspace()
        return {'ok': True}

    def ui_failed(self, stage='interface'):
        # Error text may include user content; log only a fixed stage label.
        stage = stage if stage in ('bridge', 'data', 'interface', 'timeout', 'renderer', 'navigation', 'initialization') else 'interface'
        with self._close_lock:
            if self._allow_close:
                return {'ok': False}
            self._phase = 'failed'
            self._ready_event.set()
        logging.error('Workspace unavailable: stage=%s', stage)
        if self._runtime:
            self._runtime.show_failure(stage)
        return {'ok': True}

    def close_completed(self, request_id, ok):
        with self._close_lock:
            if not self._close_pending or request_id != self._close_id:
                return {'ok': False}
            self._close_result = bool(ok)
            self._close_event.set()
        return {'ok': True}

    def set_window_theme(self, theme):
        return self._style.apply(theme) if self._style else {'ok': False}

    def on_closing(self):
        # FormClosing runs on the UI thread. Waiting for WebView2 here deadlocks
        # its script callback, which also needs that same UI thread.
        with self._close_lock:
            if self._allow_close:
                return True
            if self._phase in ('starting', 'failed', 'closed'):
                self._allow_close = True
                return True
            if self._close_pending:
                return False
            self._close_pending = True
            self._close_id += 1
            self._close_result = None
            self._close_event.clear()
        threading.Thread(target=self._dispatch_close, name='workspace-close', daemon=True).start()
        return False

    def _dispatch_close(self):
        try:
            # No evaluate_js polling: a renderer that stops responding cannot
            # block this native deadline. JS acknowledges through the bridge.
            request_id = self._close_id
            self._runtime.send_message({'type': 'close', 'requestId': request_id})
            if self._close_event.wait(self._close_timeout):
                if self._close_result:
                    self.finish_close()
                else:
                    self.cancel_close()
                    self._runtime.show_close_failure()
                return
            logging.error('Close acknowledgement timed out')
            self.cancel_close()
            self._runtime.show_close_failure()
        except Exception:
            self.cancel_close()
            logging.exception('Unable to request workspace close')
            if self._runtime:
                self._runtime.show_close_failure()

    def cancel_close(self):
        with self._close_lock:
            self._close_pending = False
        return {'ok': True}

    def save_workspace(self, data, revision, reason='edit'):
        try:
            if isinstance(data, dict) and data.get('__recordPatchCompressed') == 3:
                data = json.loads(zlib.decompress(base64.b64decode(data['data'], validate=True)))
                if not isinstance(data, dict) or data.get('__recordPatch') != 3:
                    raise ValueError('保存传输格式无效')
            result = self._store.save(data, revision, reason)
            return {'ok': True, **result}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def _choose(self, save=False, filename='', file_types=()):
        import webview
        mode = webview.FileDialog.SAVE if save else webview.FileDialog.OPEN
        result = self._window.create_file_dialog(mode, save_filename=filename, file_types=file_types)
        return Path(result[0]) if result else None

    # ---- skill packages -------------------------------------------------
    def skills_list(self):
        try:
            return {'ok': True, 'skills': self._skills.list()}
        except Exception as error:
            logging.error('Skill list failed: %s', type(error).__name__)
            return {'ok': False, 'error': str(error)}

    def skills_import(self, kind='file'):
        try:
            if kind == 'folder':
                import webview
                result = self._window.create_file_dialog(webview.FileDialog.FOLDER)
                path = Path(result[0]) if result else None
            else:
                path = self._choose(file_types=('Skill 包 (*.zip)', 'Markdown (*.md)', '所有文件 (*.*)'))
            if not path:
                return {'ok': True, 'cancelled': True}
            token, candidates = self._skills.analyze(path)
            return {'ok': True, 'token': token, 'candidates': candidates, 'source': path.name}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_commit(self, token, selections):
        try:
            if not isinstance(selections, list):
                raise ValueError('导入选择无效')
            created = self._skills.commit(token, selections)
            return {'ok': True, 'created': created}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_cancel(self, token):
        try:
            self._skills.cancel(token)
            return {'ok': True}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_read(self, skill_id, relative=None):
        try:
            return {'ok': True, **self._skills.read_text(skill_id, relative)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_save_text(self, skill_id, relative, text):
        try:
            return {'ok': True, 'skill': self._skills.save_text(skill_id, relative, text)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_update(self, skill_id, values):
        try:
            if not isinstance(values, dict):
                raise ValueError('修改内容无效')
            return {'ok': True, 'skill': self._skills.update(skill_id, values)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_dimensions(self):
        try:
            return {'ok': True, 'dimensions': self._skills.dimensions()}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_save_dimensions(self, dimensions):
        try:
            return {'ok': True, 'dimensions': self._skills.update_dimensions(dimensions)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_delete(self, skill_id):
        try:
            return {'ok': True, **self._skills.delete(skill_id)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def skills_export(self, skill_ids):
        try:
            if not isinstance(skill_ids, list) or not skill_ids:
                raise ValueError('请选择要导出的 skill')
            names = [self._skills.get(sid)['folder'] for sid in skill_ids]
            default = (names[0] + '.zip') if len(names) == 1 else 'skills-导出.zip'
            path = self._choose(True, default, ('Skill 压缩包 (*.zip)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            if path.suffix.lower() != '.zip':
                path = path.with_suffix('.zip')
            return {'ok': True, **self._skills.export(skill_ids, path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def export_file(self, name, text):
        try:
            name = ''.join('_' if c in '<>:"/\\|?*' else c for c in str(name))
            path = self._choose(True, name, ('所有文件 (*.*)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            if not path.suffix:
                path = path.with_suffix(Path(name).suffix or '.md')
            if path.suffix.lower() == '.json':
                candidate = json.loads(text)
                candidate = self._store.assets.hydrate(candidate)
                validate_workspace(candidate.get('data', candidate))
                write_json(path, candidate)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                temp = path.with_name(path.name + '.tmp')
                with temp.open('w', encoding='utf-8', newline='\n') as stream:
                    stream.write(text)
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temp, path)
            return {'ok': True, 'path': str(path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def import_prompt(self, encoding='utf-8'):
        try:
            path = self._choose(file_types=('提示词 (*.md;*.txt)', '所有文件 (*.*)'))
            if not path:
                return {'ok': True, 'cancelled': True}
            raw = path.read_bytes()
            if encoding == 'utf-8' and raw.startswith((b'\xff\xfe', b'\xfe\xff')):
                encoding = 'utf-16'
            try:
                text = raw.decode('utf-8-sig' if encoding == 'utf-8' else encoding, errors='strict')
            except UnicodeDecodeError:
                return {'ok': False, 'error': '文件不是 UTF-8，请选择 GB18030 编码再导入。'}
            text, assets, missing = import_markdown_images(text, path.parent)
            return {'ok': True, 'name': path.stem, 'filename': path.name, 'text': text,
                    'assets': assets, 'missingImages': missing}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def import_backup(self, name=None):
        try:
            if name is not None:
                path = (self._store.backups / Path(name).name).resolve()
                if path.parent != self._store.backups.resolve() or path.suffix != '.json':
                    raise ValueError('备份文件路径无效')
            else:
                path = self._choose(file_types=('完整数据包 (*.json)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            return {'ok': True, 'data': read_payload(path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def list_backups(self):
        return self._store.backup_list()

    def read_asset_chunk(self, reference, thumbnail=False, index=0):
        if type(index) is not int or index < 0 or type(thumbnail) is not bool:
            raise ValueError('图片读取请求无效')
        # Keep at most two recently requested images; transfer in bounded chunks.
        key = (reference, thumbnail)
        if key not in self._asset_cache:
            value = self._store.assets.read_data(reference, thumbnail)
            if len(self._asset_cache) >= 2:
                self._asset_cache.pop(next(iter(self._asset_cache)))
            self._asset_cache[key] = value
        value = self._asset_cache[key]
        start = index * 262144
        if start >= len(value):
            raise ValueError('图片读取请求越界')
        return {'text': value[start:start + 262144], 'chunks': (len(value) + 262143) // 262144}

    def store_image(self, value):
        try:
            asset = image_from_data(value)
            return {'ok': True, 'key': asset['key'], 'reference': asset['reference'],
                    'data': self._store.assets.put(asset['data'])}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def _start_job(self, operation):
        token = uuid.uuid4().hex
        job = {'state': 'running', 'stage': '准备', 'done': 0, 'total': 1, 'cancelled': False}
        with self._jobs_lock:
            if any(j['state'] == 'running' for j in self._jobs.values()):
                return {'ok': False, 'error': '已有导入或导出任务正在进行'}
            self._jobs = {token: job}
        def progress(stage, done, total):
            with self._jobs_lock:
                job.update(stage=stage, done=done, total=total)
        def run():
            try:
                result = operation(progress, lambda: job['cancelled'])
                with self._jobs_lock:
                    job.update(state='complete', result=result)
            except InterruptedError:
                with self._jobs_lock:
                    job.update(state='cancelled')
            except Exception as error:
                with self._jobs_lock:
                    job.update(state='failed', error=str(error))
        threading.Thread(target=run, name='workspace-transfer', daemon=True).start()
        return {'ok': True, 'job': token}

    def job_status(self, token):
        with self._jobs_lock:
            job = self._jobs.get(token)
            if not job:
                return {'state': 'failed', 'error': '任务已失效'}
            # Import preview travels separately through the bootstrap chunks.
            result = {k: v for k, v in job.items() if k != 'cancelled'}
            return result

    def cancel_job(self, token):
        with self._jobs_lock:
            if token in self._jobs:
                self._jobs[token]['cancelled'] = True
        return {'ok': True}

    def export_workspace_package(self):
        path = self._choose(True, '提示词工作室-完整工作区.zip', ('完整迁移包 (*.zip)',))
        if not path:
            return {'ok': True, 'cancelled': True}
        path = path.with_suffix('.zip')
        # Snapshot commits before this API is called; later edits remain independent.
        def operation(progress, cancelled):
            data = self._store.load(hydrate=False)['data']
            self._store.assets.write_package(path, data, progress, cancelled, skills=self._skills)
            return {'path': str(path)}
        return self._start_job(operation)

    def stage_workspace_package(self, name=None):
        if name is not None:
            path = (self._store.backups / Path(name).name).resolve()
            if path.parent != self._store.backups.resolve() or path.suffix not in ('.json', '.zip'):
                return {'ok': False, 'error': '备份文件路径无效'}
        else:
            path = self._choose(file_types=('完整数据包 (*.zip;*.json)',))
        if not path:
            return {'ok': True, 'cancelled': True}
        def operation(progress, cancelled):
            if path.suffix.lower() == '.zip':
                data = self._store.assets.read_package(path, progress, cancelled, skills=self._skills)
            else:
                progress('读取旧版数据包', 0, 1)
                data = self._store.assets.externalize(read_payload(path))
            if cancelled():
                raise InterruptedError()
            encoded = json.dumps(data, ensure_ascii=False, allow_nan=False)
            compressed = len(encoded) > 512 * 1024
            encoded = base64.b64encode(zlib.compress(encoded.encode('utf-8'), 3)).decode('ascii') if compressed else json.dumps(data, ensure_ascii=True, allow_nan=False)
            with self._bootstrap_lock:
                self._import_preview = encoded
            return {'compressed': compressed, 'chunks': (len(encoded) + 32767) // 32768}
        return self._start_job(operation)

    def read_import_chunk(self, index):
        with self._bootstrap_lock:
            value = getattr(self, '_import_preview', None)
            if value is None or type(index) is not int or index < 0 or index * 32768 >= len(value):
                raise ValueError('导入预览请求无效')
            return value[index * 32768:(index + 1) * 32768]

    def open_data_directory(self):
        os.startfile(self._store.directory)
        return True

    def import_image(self):
        try:
            path = self._choose(file_types=('图片 (*.png;*.jpg;*.jpeg;*.webp;*.gif)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            return {'ok': True, 'name': path.stem, **image_asset(path.read_bytes())}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def prepare_image(self, value):
        try:
            return {'ok': True, **image_from_data(value)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def export_preview_image(self, name, value):
        try:
            name = ''.join('_' if c in '<>:"/\\|?*' else c for c in str(name))
            suffix = Path(name).suffix.lower()
            if suffix == '.png':
                asset = image_from_data(value)
                if not asset['data'].startswith('data:image/png;'):
                    raise ValueError('PNG 图片格式无效')
                raw = base64.b64decode(asset['data'].split(',', 1)[1], validate=True)
            elif suffix == '.svg' and isinstance(value, str) and len(value) <= 8 * 1024 * 1024:
                import xml.etree.ElementTree as ET
                if re.search(r'<!DOCTYPE|<!ENTITY', value, re.I):
                    raise ValueError('SVG 图片格式无效')
                tree = ET.fromstring(value)
                if tree.tag.split('}')[-1] != 'svg':
                    raise ValueError('SVG 图片格式无效')
                for element in tree.iter():
                    if element.tag.split('}')[-1] in ('script', 'foreignObject', 'iframe', 'image'):
                        raise ValueError('SVG 包含不支持的元素')
                    if any(key.lower().startswith('on') for key in element.attrib):
                        raise ValueError('SVG 包含不支持的属性')
                raw = value.encode('utf-8')
            else:
                raise ValueError('请选择 PNG 或 SVG 图片')
            path = self._choose(True, name, ('图片 (*' + suffix + ')',))
            if not path:
                return {'ok': True, 'cancelled': True}
            path = path.with_suffix(suffix)
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(path.name + '.tmp')
            try:
                temp.write_bytes(raw)
                os.replace(temp, path)
            finally:
                temp.unlink(missing_ok=True)
            return {'ok': True, 'path': str(path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def export_markdown_bundle(self, name, text, assets):
        try:
            name = ''.join('_' if c in '<>:"/\\|?*' else c for c in str(name))
            path = self._choose(True, name + '-含图片.zip', ('Markdown 与图片 (*.zip)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            path = path.with_suffix('.zip')
            write_markdown_bundle(path, [(name + '.md', text)], self._hydrate_export_assets(assets, [text]))
            return {'ok': True, 'path': str(path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def export_modules(self, name, items, assets=None):
        try:
            path = self._choose(True, name + '-模块文件包.zip', ('模块文件包 (*.zip)',))
            if not path:
                return {'ok': True, 'cancelled': True}
            if path.suffix.lower() != '.zip':
                path = path.with_suffix('.zip')
            documents = []
            for i, item in enumerate(items, 1):
                label = ''.join('_' if c in '<>:"/\\|?*' else c for c in item['name'])
                documents.append((f'{i:02d}-{label}-V{item["number"]}.md', item['body']))
            supplied = assets or self._store.load(hydrate=False)['data']['assets']
            write_markdown_bundle(path, documents, self._hydrate_export_assets(supplied, [text for _, text in documents]))
            return {'ok': True, 'path': str(path)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def _hydrate_export_assets(self, assets, texts):
        from media import markdown_image_destinations, ASSET_PATTERN
        needed = set()
        for text in texts:
            for _, _, destination in markdown_image_destinations(text):
                match = ASSET_PATTERN.fullmatch(destination)
                if match:
                    needed.add(match[1])
        return {key: self._store.assets.read_data(assets[key]) if assets.get(key, '').startswith('ps-asset:') else assets.get(key)
                for key in needed}

    def finish_close(self):
        with self._close_lock:
            self._allow_close = True
        # Native BeginInvoke is asynchronous and does not require a renderer.
        if self._runtime:
            self._runtime.close_window()
        else:
            threading.Thread(target=self._window.destroy, name='window-close', daemon=True).start()
        return {'ok': True}


def check_close(window, api, args):
    """Exercise the real native close event, then reopen the isolated database."""
    checks = []

    def verify(name, condition):
        checks.append({'name': name, 'passed': bool(condition)})
        if not condition:
            raise RuntimeError(name)

    mode = args.close_test
    marker = 'close-test-' + mode
    script = r"""
    window.__closeTestReady=null;
    (async()=>{try{
      db.projects=[{id:'close-project',name:'关闭验收项目',desc:'',audience:'通用',tags:[],
        productTypes:['写作助手'],directions:[],purpose:'内容整理',modules:['角色设定','任务说明','技能'],
        moduleKinds:{'角色设定':'text','任务说明':'text','技能':'skill'},customDimensions:{},photo:'',
        entries:[{id:'close-entry',name:'关闭验收正文',module:'任务说明',kind:'text',body:'# 初始正文',
          admission:'',tags:[],versions:[],recoveries:[]}],skills:[],combos:[],usage:[],
        comboOrder:[],selectedVersions:{},excluded:[]}];
      enrich(db);state.page='workspace';state.project='close-project';state.owner='project';
      state.module='任务说明';state.entry='close-entry';state.historyVersion=null;render();persist();await flushWorkspace();
      window.__nativeSaveForClose=window.pywebview.api.save_workspace;
      if(MODE==='retry')window.pywebview.api.save_workspace=async()=>({ok:false,error:'关闭验收模拟磁盘保存失败'});
      if(['saving','repeat'].includes(MODE))window.pywebview.api.save_workspace=async(...args)=>{
        await new Promise(resolve=>setTimeout(resolve,400));return window.__nativeSaveForClose(...args)};
      const edit=text=>{const source=document.getElementById('source');source.value=text;
        source.dispatchEvent(new Event('input',{bubbles:true}))};
      edit('# 关闭保存验证\n'+MARKER+'\n${today}');
      if(MODE==='saved')await flushWorkspace();
      if(MODE==='saving'){enqueueSave().catch(()=>{});await new Promise(resolve=>setTimeout(resolve,30));
        edit('# 关闭保存验证\n'+MARKER+'\n${today}\n保存期间继续编辑');}
      window.__closeTestReady={ok:true,pending:pendingSave,saving};
    }catch(error){window.__closeTestReady={ok:false,error:String(error)}}})();
    """.replace('MODE', json.dumps(mode)).replace('MARKER', json.dumps(marker))
    window.evaluate_js(script)
    for _ in range(100):
        ready = window.evaluate_js('window.__closeTestReady')
        if ready:
            break
        time.sleep(.03)
    verify('关闭测试界面和正文已准备', ready and ready.get('ok'))
    def native_close():
        handle = ctypes.c_void_p(window.native.Handle.ToInt64())
        if not ctypes.windll.user32.PostMessageW(handle, 0x0010, 0, 0):
            raise RuntimeError('无法发送测试窗口关闭消息')

    started = time.monotonic()
    native_close()  # WM_CLOSE, the same native message as the title-bar X.
    if mode == 'repeat':
        for _ in range(3):
            native_close()
    if mode == 'retry':
        for _ in range(100):
            failed = window.evaluate_js('Boolean(lastSaveError&&!desktopClosing)')
            if failed:
                break
            time.sleep(.03)
        verify('保存失败后窗口继续响应且保留编辑', failed and not window.events.closed.is_set())
        verify('关闭失败后能够继续操作界面', window.evaluate_js("!document.body.inert&&!!document.querySelector('[data-action=retry-save]')"))
        for _ in range(100):
            with api._close_lock:
                can_retry = not api._close_pending
            if can_retry:
                break
            time.sleep(.03)
        verify('保存失败后释放关闭状态以便重试', can_retry)
        window.evaluate_js('window.pywebview.api.save_workspace=window.__nativeSaveForClose')
        native_close()
    verify('真实关闭流程在限定时间内完成', window.events.closed.wait(8))
    elapsed = round(time.monotonic() - started, 3)
    with api._close_lock:
        verify('保存完成后才允许关闭窗口', api._allow_close)
    restored = WorkspaceStore(args.data_dir)
    try:
        entry = restored.load()['data']['projects'][0]['entries'][0]
        verify('重开数据库保留关闭前最后正文', marker in entry['body'] and '${today}' in entry['body'])
        if mode == 'saving':
            verify('保存过程中继续编辑的内容一并落盘', '保存期间继续编辑' in entry['body'])
    finally:
        restored.close()
    return {'ok': True, 'checks': checks, 'mode': mode, 'seconds': elapsed}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--data-dir')
    parser.add_argument('--smoke-report')
    parser.add_argument('--focus-test', action='store_true')
    parser.add_argument('--rich-test', action='store_true')
    parser.add_argument('--sections-test', action='store_true')
    parser.add_argument('--performance-test', action='store_true')
    parser.add_argument('--close-test', choices=('saved', 'pending', 'saving', 'repeat', 'retry'))
    parser.add_argument('--reliability-test', choices=('loaded', 'before-ready', 'startup-failed', 'renderer-frozen', 'renderer-crashed', 'save-stall'))
    args = parser.parse_args()
    directory = Path(args.data_dir) if args.data_dir else Path(os.environ['LOCALAPPDATA']) / 'PromptStudio'
    configure_logging(directory)
    logging.info('PromptStudio 1.1.0 starting')
    store = WorkspaceStore(directory)
    initial = {'data': {'settings': store.settings()}}
    import webview
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except (AttributeError, OSError):
        pass
    webview.settings.update({'ALLOW_DOWNLOADS': False, 'OPEN_EXTERNAL_LINKS_IN_BROWSER': False})
    api = DesktopApi(store)
    api._reliability_check = bool(args.reliability_test)
    if args.reliability_test == 'before-ready':
        original_bootstrap = api.begin_bootstrap
        def delayed_bootstrap():
            time.sleep(3)
            return original_bootstrap()
        api.begin_bootstrap = delayed_bootstrap
    elif args.reliability_test == 'startup-failed':
        api.begin_bootstrap = lambda: {'ok': False, 'error': '模拟启动失败'}
    html = build_html()
    logging.info('Static UI shell: utf8=%s utf16=%s', len(html.encode('utf-8')), len(html.encode('utf-16-le')))
    window = webview.create_window('提示词工作室', html=html, js_api=api,
                                   width=1440, height=900, min_size=(1000, 680),
                                   text_select=True, hidden=bool(args.smoke_report), background_color='#FFFFFF')
    api._window = window
    api._style = WindowStyle(window, ROOT / 'assets' / 'app-icon.ico', initial['data']['settings']['theme'])
    api._runtime = WindowRuntime(window, api)
    def style_window():
        api._style.apply()
    window.events.before_show += style_window
    window.events.before_show += api._runtime.install
    window.events.shown += style_window

    window.events.closing += api.on_closing

    def smoke():
        report = {'ok': False}
        try:
            if args.reliability_test:
                from reliability_checks import check_reliability
                report = check_reliability(window, api, args)
                return
            for _ in range(150):
                if window.evaluate_js('Boolean(window.__desktopReady)'):
                    break
                time.sleep(.1)
            else:
                raise RuntimeError('客户端未完成初始化')
            if not args.close_test:
                light_style_result = api._style.apply('light')
                native_style = api._style.inspect()
                api._style.capture(Path(args.smoke_report).parent / 'Windows浅色标题栏.png')
                style_checks = [{'name': 'Windows 浅色标题栏与指定图标生效',
                                 'passed': native_style['attributes'][35] == {'status': 0, 'value': colorref('#F7F9FC')} and native_style['dark'] == 0 and native_style['icon'],
                                 'details': {'apply': light_style_result, 'native': native_style}}]
                dark_style_result = api._style.apply('dark')
                style_checks.append({'name': 'Windows 标题栏随深色主题切换',
                                     'passed': api._style.inspect()['attributes'][35] == {'status': 0, 'value': colorref('#202736')} and api._style.inspect()['dark'] == 1,
                                     'details': {'apply': dark_style_result, 'native': api._style.inspect()}})
                api._style.apply(initial['data']['settings']['theme'])
            if args.close_test:
                report = check_close(window, api, args)
                return
            if args.sections_test or args.performance_test:
                api._runtime.post(window.native.Show)
                export_directory = Path(args.smoke_report).resolve().parent / 'exports'
                export_directory.mkdir(parents=True, exist_ok=True)
                api._choose = lambda save=False, filename='', file_types=(): export_directory / (filename or '提示词工作室-完整工作区.zip')
                window.evaluate_js((ROOT / ('performance_checks.js' if args.performance_test else 'sections_checks.js')).read_text(encoding='utf-8'))
                for _ in range(500):
                    result = window.evaluate_js('window.__performanceResult||null' if args.performance_test else 'window.__sectionsResult||null')
                    if result:
                        report = result
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError('分段检查超时')
                report['checks'].extend(style_checks)
                report['ok'] = report.get('ok') and all(c['passed'] for c in report['checks'])
                time.sleep(.7)
                api._style.capture(Path(args.smoke_report).parent / '正式分段编辑.png')
                return
            if args.rich_test:
                api._runtime.post(window.native.Show)
                time.sleep(.25)
                export_directory = Path(args.smoke_report).resolve().parent / 'exports'
                export_directory.mkdir(parents=True, exist_ok=True)
                api._choose = lambda save=False, filename='', file_types=(): export_directory / filename
                window.evaluate_js((ROOT / 'rich_checks.js').read_text(encoding='utf-8'))
                for _ in range(600):
                    result = window.evaluate_js('window.__richResult||null')
                    if result:
                        report = result
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError('图文检查超时：' + str(window.evaluate_js('window.__richProgress||null')))
                report['checks'].extend(style_checks)
                report['ok'] = report.get('ok') and all(check['passed'] for check in report['checks'])
                if report['ok']:
                    for mode, label in [('split', '图文分屏'), ('preview', '图文全屏')]:
                        window.evaluate_js('state.view=' + json.dumps(mode) + ';state.fullscreen=true;state.focusToolsOpen=false;applyPresentation()')
                        time.sleep(.5)
                        api._style.capture(Path(args.smoke_report).parent / (label + '.png'))
                return
            if args.focus_test:
                api._runtime.post(window.native.Show)
                time.sleep(.2)
                script = (ROOT / 'focus_checks.js').read_text(encoding='utf-8')
                window.evaluate_js(script)
                for _ in range(400):
                    result = window.evaluate_js('window.__focusResult||null')
                    if result:
                        report = result
                        break
                    time.sleep(.1)
                else:
                    raise RuntimeError('专注模式检查超时：' + str(window.evaluate_js('window.__focusProgress||null')))
                report['checks'].extend(style_checks)
                report['ok'] = report.get('ok') and all(check['passed'] for check in report['checks'])
                if report['ok']:
                    window.resize(1000, 680)
                    time.sleep(.6)
                    narrow = window.evaluate_js("""(()=>{
                      state.historyVersion=null;state.inspector='';state.view='split';state.fullscreen=true;state.focusToolsOpen=true;state.focusFindOpen=false;renderInspector();applyPresentation();
                      const bar=document.querySelector('.entrybar'),dock=document.querySelector('.focus-dock');
                      return {width:innerWidth,height:bar.getBoundingClientRect().height,
                        passed:innerWidth<=1000&&bar.getBoundingClientRect().height<130&&dock.getClientRects().length>0&&document.documentElement.scrollWidth<=innerWidth};
                    })()""")
                    report['checks'].append({'name': '1000像素窄窗口工具紧凑且无横向溢出', 'passed': narrow['passed'], 'details': narrow})
                    time.sleep(.6)
                    api._style.capture(Path(args.smoke_report).parent / '窄窗工具.png')
                    window.resize(1440, 900)
                    time.sleep(.6)
                    for theme, tools, mode, label in [('light', False, 'split', '全屏分屏'),
                                                     ('light', False, 'preview', '全屏预览'),
                                                     ('light', True, 'split', '展开工具'),
                                                     ('dark', False, 'preview', '深色预览')]:
                        window.evaluate_js('db.settings.theme=' + json.dumps(theme) +
                                           ';state.focusToolsOpen=' + json.dumps(tools) +
                                           ';state.view=' + json.dumps(mode) + ";state.inspector='';renderInspector();document.querySelectorAll('.toast').forEach(el=>el.remove());applyPresentation()")
                        time.sleep(.6)
                        api._style.capture(Path(args.smoke_report).parent / (label + '.png'))
                    report['ok'] = all(check['passed'] for check in report['checks'])
                return
            export_directory = Path(args.smoke_report).resolve().parent / '.native-exports-v1.0.3'
            export_directory.mkdir(exist_ok=True)
            api._choose = lambda save=False, filename='', file_types=(): export_directory / filename
            script = (ROOT / 'native_smoke.js').read_text(encoding='utf-8')
            window.evaluate_js(script)
            for _ in range(300):
                result = window.evaluate_js('window.__smokeResult||null')
                if result:
                    report = result
                    break
                time.sleep(.1)
            else:
                raise RuntimeError('客户端检查超时')
            if report.get('ok'):
                report['checks'].extend(style_checks)
                report['ok'] = all(check['passed'] for check in report['checks'])
            if report.get('ok') and not report.get('restarted'):
                markdown = (export_directory / 'independent-skill.md').read_text(encoding='utf-8')
                report['checks'].append({'name': '原生导出 Markdown 文件保留技能两部分和变量',
                                         'passed': '项目准入修改' in markdown and '${today}' in markdown})
                with zipfile.ZipFile(export_directory / 'independent-project-模块文件包.zip') as archive:
                    contents = [archive.read(name).decode('utf-8') for name in archive.namelist()]
                report['checks'].append({'name': '原生模块文件包包含独立技能正文',
                                         'passed': any('项目准入修改' in text for text in contents)})
                report['ok'] = all(check['passed'] for check in report['checks'])
        except Exception as error:
            report = {'ok': False, 'error': str(error)}
        finally:
            Path(args.smoke_report).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
            if (not args.close_test and not args.reliability_test) or not report.get('ok'):
                api._allow_close = True
                window.destroy()

    try:
        webview.start(smoke if args.smoke_report else None, gui='edgechromium', private_mode=True)
    finally:
        api._runtime.stop()
        store.close()
        logging.info('PromptStudio exited')


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        if '--smoke-report' in sys.argv:
            report_path = sys.argv[sys.argv.index('--smoke-report') + 1]
            Path(report_path).write_text(json.dumps({'ok': False, 'error': str(error)}, ensure_ascii=False), encoding='utf-8')
        else:
            ctypes.windll.user32.MessageBoxW(None, str(error), '提示词工作室无法启动', 0x10)
        raise
