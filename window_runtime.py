"""Windows lifecycle controls independent of the embedded renderer."""
from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
import threading
from pathlib import Path


def configure_logging(directory):
    folder = Path(directory) / 'logs'
    folder.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(folder / 'client.log', maxBytes=512 * 1024, backupCount=3, encoding='utf-8')
    handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    # Third-party exception strings can contain page/user data.
    logging.getLogger('pywebview').setLevel(logging.CRITICAL)
    return handler


class WindowRuntime:
    def __init__(self, window, api, startup_timeout=45):
        self.window, self.api = window, api
        self.startup_timeout = startup_timeout
        self.panel = None
        self.timer = None
        self.installed = threading.Event()
        self._callbacks = []

    def post(self, callback):
        from System import Action
        native = self.window.native
        if native is not None and not native.IsDisposed:
            native.BeginInvoke(Action(callback))

    def install(self):
        self.post(self._install)

    def _install(self):
        from System.Drawing import Color, Font, FontStyle, Point, Size
        from System.Windows.Forms import Button, DockStyle, Label, Panel, FlatStyle, Padding, AutoSizeMode
        native = self.window.native
        self.panel = Panel()
        self.panel.Dock = DockStyle.Fill
        self.panel.BackColor = Color.FromArgb(247, 249, 252)
        self.title, self.detail = Label(), Label()
        self.title.Font = Font('Microsoft YaHei UI', 18, FontStyle.Bold)
        self.title.ForeColor = Color.FromArgb(42, 54, 72)
        self.title.AutoSize = True
        self.title.Location = Point(64, 80)
        self.detail.Font = Font('Microsoft YaHei UI', 11)
        self.detail.ForeColor = Color.FromArgb(85, 98, 118)
        self.detail.Size = Size(820, 140)
        self.detail.Location = Point(66, 130)
        self.buttons = []
        for index in range(3):
            button = Button()
            button.Size = Size(220 if index == 1 else 130, 42)
            button.Location = Point((66, 214, 450)[index], 300)
            button.Font = Font('Microsoft YaHei UI', 10)
            button.AutoSize = True
            button.AutoSizeMode = AutoSizeMode.GrowAndShrink
            button.Padding = Padding(16, 8, 16, 8)
            button.FlatStyle = FlatStyle.Flat
            button.FlatAppearance.BorderColor = Color.FromArgb(215, 223, 233)
            button.BackColor = Color.White
            self.buttons.append(button)
            self.panel.Controls.Add(button)
        self.panel.Controls.Add(self.title)
        self.panel.Controls.Add(self.detail)
        native.Controls.Add(self.panel)
        # Apply bounds after insertion: WinForms otherwise rescales controls
        # added to an already scaled high-DPI form, clipping button captions.
        self.title.Location = Point(64, 80)
        self.detail.Location = Point(66, 135)
        self.detail.Size = Size(800, 130)
        for index, button in enumerate(self.buttons):
            button.Location = Point((66, 214, 462)[index], 285)
            button.Size = Size(230 if index == 1 else 130, 42)
        self._set_panel('正在打开提示词工作室', '正在读取本地工作区，请稍候…', 'loading')
        webview = native.webview

        def initialized(sender, args):
            if not args.IsSuccess:
                self.api.ui_failed('initialization')
                return
            logging.info('WebView2 initialized: runtime=%s', sender.CoreWebView2.Environment.BrowserVersionString)
            sender.CoreWebView2.ProcessFailed += process_failed

        def navigation(sender, args):
            if not args.IsSuccess and not self.api._allow_close:
                self.api.ui_failed('navigation')

        def process_failed(sender, args):
            logging.error('WebView2 process failed: %s', args.ProcessFailedKind)
            self.api.ui_failed('renderer')

        self._callbacks.extend([initialized, navigation, process_failed])
        webview.CoreWebView2InitializationCompleted += initialized
        webview.NavigationCompleted += navigation
        if webview.CoreWebView2:
            webview.CoreWebView2.ProcessFailed += process_failed
        # pywebview's private-cache cleanup assumes a live browser process.
        # Dispose first; cache deletion runs in a daemon and cannot hold exit.
        def clear_user_data():
            try:
                webview.Dispose()
            except Exception:
                logging.error('WebView disposal failed')
            from shutil import rmtree
            import tempfile
            cache = Path(native.browser.user_data_folder).resolve()
            temp_root = Path(tempfile.gettempdir()).resolve()
            if cache.parent == temp_root and cache.name.startswith('tmp'):
                threading.Thread(target=lambda: rmtree(cache, ignore_errors=True), daemon=True).start()
            else:
                logging.warning('Skipped cache cleanup outside temporary directory')
        native.browser.clear_user_data = clear_user_data
        self.installed.set()
        self.start_timer()
        if self.api._phase == 'ready':
            self.panel.Visible = False
        elif self.api._phase == 'failed':
            self.show_failure('interface')

    def start_timer(self):
        if self.timer:
            self.timer.cancel()
        def expired():
            if self.api._phase == 'starting':
                self.api.ui_failed('timeout')
        self.timer = threading.Timer(self.startup_timeout, expired)
        self.timer.daemon = True
        self.timer.start()

    def _set_panel(self, title, detail, mode):
        self.title.Text, self.detail.Text = title, detail
        self.mode = mode
        captions = {'loading': ('', '', '退出'), 'failed': ('重新加载', '', '退出'),
                    'close': ('返回编辑', '退出（保留已保存内容）', '')}[mode]
        for index, button in enumerate(self.buttons):
            button.Text = captions[index]
            button.Visible = bool(captions[index])
            if not getattr(self, '_buttons_bound', False):
                def click(sender, args, index=index):
                    self._click(index)
                self._callbacks.append(click)
                button.Click += click
        self._buttons_bound = True
        self.panel.Visible = True
        self.panel.BringToFront()
        # Use measured text and client bounds, including after DPI autoscale.
        self.title.AutoSize = True
        self.title.Left, self.title.Top = 48, 52
        self.detail.Left, self.detail.Top = 50, self.title.Bottom + 18
        self.detail.AutoSize = True
        from System.Drawing import Size
        self.detail.MaximumSize = Size(max(600, self.panel.ClientSize.Width - 100), 0)
        position = 50
        for button in self.buttons:
            if button.Visible:
                button.Left, button.Top = position, self.detail.Bottom + 24
                position += button.Width + 16

    def _click(self, index):
        if self.mode == 'close' and index == 0:
            self.panel.Visible = False
            self.send_message({'type': 'close-cancel'})
        elif self.mode == 'close':
            from System.Windows.Forms import MessageBox, MessageBoxButtons, MessageBoxIcon, DialogResult
            answer = MessageBox.Show(self.window.native,
                '将保留已经保存到本地的内容。尚未保存的编辑可能丢失，是否退出？',
                '确认退出', MessageBoxButtons.YesNo, MessageBoxIcon.Warning)
            if answer == DialogResult.Yes:
                self.api.finish_close()
        elif index == 0 and self.mode == 'failed':
            self.retry()
        else:
            self.api.finish_close()

    def retry(self):
        with self.api._close_lock:
            self.api._phase = 'starting'
            self.api._ready_event.clear()
            self.api._close_pending = False
        self._set_panel('正在重新打开工作区', '正在读取本地已保存的内容…', 'loading')
        self.start_timer()
        core = self.window.native.webview.CoreWebView2
        if core:
            core.Reload()
        else:
            self.window.native.webview.EnsureCoreWebView2Async(None)

    def show_workspace(self):
        if self.timer:
            self.timer.cancel()
        self.post(lambda: setattr(self.panel, 'Visible', False) if self.panel else None)

    def show_failure(self, stage):
        if self.timer:
            self.timer.cancel()
        messages = {'timeout': '启动超过等待时间', 'renderer': '页面运行进程已停止',
                    'navigation': '页面加载失败', 'initialization': '页面运行组件初始化失败',
                    'bridge': '本地接口未就绪', 'data': '本地工作区读取失败', 'interface': '界面初始化失败'}
        detail = messages.get(stage, '启动失败') + '。\n已经保存的工作区仍保留在本地。可以重新加载或退出。\n诊断记录位于数据目录的 logs 文件夹。'
        self.post(lambda: self._set_panel('工作区暂时无法打开', detail, 'failed') if self.panel else None)

    def show_close_failure(self):
        self.post(lambda: self._set_panel('保存或页面响应超时',
            '可以返回编辑并重试保存，也可以退出并保留已经保存的内容。\n若页面停止响应，仍可通过这里退出应用。', 'close'))

    def send_message(self, message):
        import json
        payload = json.dumps(message)
        def send():
            core = self.window.native.webview.CoreWebView2
            if core:
                core.PostWebMessageAsJson(payload)
        self.post(send)

    def close_window(self):
        self.post(self.window.native.Close)

    def stop(self):
        if self.timer:
            self.timer.cancel()
