"""Use Windows caption controls with colors matching the workspace theme."""
from __future__ import annotations

import ctypes
from pathlib import Path


def colorref(hex_color):
    red, green, blue = bytes.fromhex(hex_color.lstrip('#'))
    return red | (green << 8) | (blue << 16)


class WindowStyle:
    def __init__(self, window, icon: Path, theme='light'):
        self.window, self.icon, self.theme = window, icon, theme
        self._native_icon = None
        self._attributes = {}

    def apply(self, theme=None):
        if theme in ('light', 'dark'):
            self.theme = theme
        native = self.window.native
        if native is None:
            return {'ok': False, 'error': '窗口尚未创建'}
        try:
            from System import Action
            from System.Drawing import Icon

            def update():
                if self._native_icon is None:
                    self._native_icon = Icon(str(self.icon))
                    native.Icon = self._native_icon
                handle = ctypes.c_void_p(native.Handle.ToInt64())
                set_attribute = ctypes.windll.dwmapi.DwmSetWindowAttribute
                set_attribute.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
                set_attribute.restype = ctypes.c_long
                dark = self.theme == 'dark'
                values = {20: int(dark), 35: colorref('#202736' if dark else '#F7F9FC'),
                          36: colorref('#DCE3EF' if dark else '#42516A'),
                          34: colorref('#344054' if dark else '#E2E7EF')}
                for attribute, value in values.items():
                    data = ctypes.c_uint(value)
                    # Caption color attributes are available on Windows 11;
                    # the light/dark attribute also covers earlier Windows.
                    status = set_attribute(handle, attribute, ctypes.byref(data), ctypes.sizeof(data))
                    self._attributes[attribute] = {'status': status, 'value': value}

            if native.InvokeRequired:
                native.Invoke(Action(update))
            else:
                update()
            return {'ok': True, 'theme': self.theme, 'attributes': dict(self._attributes)}
        except Exception as error:
            return {'ok': False, 'error': str(error)}

    def inspect(self):
        """Read native caption attributes for packaged Windows verification."""
        handle = ctypes.c_void_p(self.window.native.Handle.ToInt64())
        getter = ctypes.windll.dwmapi.DwmGetWindowAttribute
        getter.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
        getter.restype = ctypes.c_long
        result = {}
        for name, attribute in [('dark', 20), ('caption', 35), ('text', 36)]:
            value = ctypes.c_uint()
            status = getter(handle, attribute, ctypes.byref(value), ctypes.sizeof(value))
            result[name] = value.value if status == 0 else None
        result['icon'] = self._native_icon is not None
        result['attributes'] = dict(self._attributes)
        return result

    def capture(self, path):
        from System import Action
        from System.Drawing import Bitmap, Graphics
        from System.Drawing.Imaging import ImageFormat
        native = self.window.native

        def render():
            bitmap = Bitmap(native.Width, native.Height)
            graphics = Graphics.FromImage(bitmap)
            dc = graphics.GetHdc()
            try:
                printer = ctypes.windll.user32.PrintWindow
                printer.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint]
                printer.restype = ctypes.c_int
                printer(ctypes.c_void_p(native.Handle.ToInt64()), ctypes.c_void_p(dc.ToInt64()), 2)
            finally:
                graphics.ReleaseHdc(dc)
                graphics.Dispose()
            bitmap.Save(str(path), ImageFormat.Png)
            bitmap.Dispose()
        if native.InvokeRequired:
            native.Invoke(Action(render))
        else:
            render()
