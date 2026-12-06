# PyInstaller spec -- build from the repo root:
#   pyinstaller packaging/pyinstaller/offline_analyzer.spec --noconfirm
# Output: dist/offline-analyzer/ (one-folder build: starts faster than one-file, easier to patch).
# config/, models/ and data/ are NOT bundled; they sit next to the exe (see config/paths.py).

from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

ROOT = Path(SPECPATH).parents[1]
PKG = ROOT / "src" / "offline_analyzer"

datas = [
    (str(PKG / "llm" / "prompts"), "offline_analyzer/llm/prompts"),
    (str(PKG / "skills"), "offline_analyzer/skills"),
    (str(PKG / "office_skills"), "offline_analyzer/office_skills"),
    (str(PKG / "storage" / "sqlite" / "migrations"), "offline_analyzer/storage/sqlite/migrations"),
    (str(PKG / "storage" / "graph" / "migrations"), "offline_analyzer/storage/graph/migrations"),
    (str(PKG / "interfaces" / "gui" / "resources"), "offline_analyzer/interfaces/gui/resources"),
]
binaries = []
for optional in ("llama_cpp", "sqlite_vec"):
    try:
        datas += collect_data_files(optional)
        binaries += collect_dynamic_libs(optional)
    except Exception:
        pass

a = Analysis(
    [str(PKG / "__main__.py")],
    pathex=[str(ROOT / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=["offline_analyzer.llm.llama_cpp", "offline_analyzer.storage.graph.entity_repository"],
    excludes=["tkinter", "matplotlib", "IPython"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="offline-analyzer", console=True)
coll = COLLECT(exe, a.binaries, a.datas, name="offline-analyzer")
