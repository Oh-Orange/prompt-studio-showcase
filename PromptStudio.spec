from pathlib import Path
from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH)
datas = [(str(root / name), '.') for name in ('界面原型-v2.html', 'desktop.js', 'desktop.css', 'focus.js', 'focus.css', 'startup.js', 'rich.js', 'rich.css')]
datas.append((str(root / 'vendor'), 'vendor'))
datas.append((str(root / 'assets' / 'app-icon.ico'), 'assets'))
datas.extend((str(root / name), '.') for name in ('sections.js', 'sections.css', 'performance.js', 'record-worker.js', 'skills.js', 'skills.css'))
binaries, hiddenimports = [], ['webview.platforms.edgechromium', 'webview.platforms.winforms']
for package in ('webview', 'pythonnet', 'clr_loader'):
    d, b, h = collect_all(package)
    datas += d
    binaries += b
    hiddenimports += h
a = Analysis([str(root / 'desktop.py')], pathex=[str(root)], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, excludes=['PyQt5', 'PyQt6', 'PySide2', 'PySide6', 'gi', 'cefpython3', 'numpy', 'matplotlib', 'pytest', 'IPython'],
             noarchive=False, optimize=1)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='PromptStudio',
          debug=False, strip=False, upx=False, console=False,
          version=str(root / 'version.txt'), icon=str(root / 'assets' / 'app-icon.ico'))
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name='PromptStudio')
