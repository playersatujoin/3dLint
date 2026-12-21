# SPDX-License-Identifier: GPL-3.0-or-later
"""Optional local startup installation. Run from a trusted checkout in Blender."""

import importlib
import shutil
import sys
from pathlib import Path

import bpy


def install():
    root = Path(__file__).resolve().parents[1]
    package = root / "lint3d"
    target = Path(bpy.utils.user_resource("SCRIPTS", path="startup", create=True))
    dest = target / package.name
    if (target / "asset_contracts").exists() or "asset_contracts" in sys.modules:
        raise RuntimeError(
            "Remove the previous Asset Contracts installation before installing 3dLint"
        )
    if dest.exists() or package.name in sys.modules:
        raise RuntimeError("3dLint is already present. Remove the earlier installation first.")
    dest.mkdir()
    try:
        for source in sorted(package.glob("*.py")):
            shutil.copyfile(source, dest / source.name)
        shutil.copyfile(root / "LICENSE", dest / "LICENSE")
        sys.path.insert(0, str(target))
        try:
            importlib.invalidate_caches()
            module = importlib.import_module(package.name)
            if Path(module.__file__).resolve().parent != dest.resolve():
                raise RuntimeError("Another copy of 3dLint is on the Python path")
            module.register()
        finally:
            sys.path.remove(str(target))
    except Exception:
        shutil.rmtree(dest)
        raise
    return str(dest)


if __name__ == "__main__":
    print("Installed 3dLint in", install())
