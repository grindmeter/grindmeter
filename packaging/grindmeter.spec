# PyInstaller : onedir, sans console. Lancé par packaging/build.py (ne pas lancer l'exe produit hors --version/--selftest).
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None
# Flask ne sert qu'à `mctime dashboard` (dev) : jamais dans l'exe (plus léger, moins suspect pour les antivirus)
hidden = (collect_submodules("mctracker", filter=lambda name: name != "mctracker.web.app") + collect_submodules("dns") + collect_submodules("webview")
          + ["pystray._win32", "clr_loader", "pythonnet"])
datas = collect_data_files("mctracker") + collect_data_files("webview")

a = Analysis(["entry.py"], pathex=["../src"], datas=datas, hiddenimports=hidden,
             excludes=["tkinter", "matplotlib", "numpy", "pytest", "IPython",
                       "mctracker.web.app", "flask", "werkzeug", "jinja2"], noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Grindmeter", console=False,
          icon="grindmeter.ico", version="version_info.txt", upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Grindmeter", upx=False)
