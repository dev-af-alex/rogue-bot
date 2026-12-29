"""Run from Build.cmd. All source paths are anchored at the repository root."""
from pathlib import Path
import av
from PyInstaller.utils.hooks import collect_all, collect_submodules, copy_metadata

root = Path(SPECPATH).parent
package = root / "src/rogue_bot"
datas, binaries, hidden = collect_all("av")
datas += copy_metadata("rogue-bot")
datas += [
    (str(package / "locales"), "rogue_bot/locales"),
    (str(package / "domain/skills.json"), "rogue_bot/domain"),
    (str(package / "domain/build.json"), "rogue_bot/domain"),
    (str(package / "interfaces/index.html"), "rogue_bot/interfaces"),
    (str(package / "interfaces/static"), "rogue_bot/interfaces/static"),
    (str(root / "build/portable"), "rogue_bot/bootstrap/portable"),
]
binaries.append((str(Path(av.__file__).resolve().parents[1] / "av.libs"), "av.libs"))
analysis = Analysis(
    [str(package / "bootstrap/launcher.py")],
    pathex=[str(root / "src")],
    datas=datas,
    binaries=binaries,
    hiddenimports=hidden + collect_submodules("uvicorn"),
)
pyz = PYZ(analysis.pure)
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="RogueBot", console=True, upx=False)
app = COLLECT(exe, analysis.binaries, analysis.datas, name="RogueBot", upx=False)
