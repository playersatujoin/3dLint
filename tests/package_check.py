# SPDX-License-Identifier: GPL-3.0-or-later
"""Smoke test a trusted local build in a disposable Blender process."""

import json
import sys
import tempfile
import zipfile
from pathlib import Path

import addon_utils
import bpy

if not bpy.app.background or bpy.data.filepath:
    raise RuntimeError("Use factory startup in a background process")

root = Path(__file__).resolve().parents[1]
from runpy import run_path  # noqa: E402

version = run_path(str(root / "asset_contracts" / "core.py"))["VERSION"]
archive = root / "dist" / f"asset_contracts-{version}.zip"
with tempfile.TemporaryDirectory() as dest:
    with zipfile.ZipFile(archive) as package:
        package.extractall(dest)
    sys.path.insert(0, dest)
    try:
        mod = addon_utils.enable("asset_contracts", default_set=False)
        assert mod and Path(mod.__file__).resolve().is_relative_to(Path(dest).resolve())
        assert mod.addon.AC_PT_main.is_registered
        result = mod.validate()
        assert result["issues"][0]["code"] == "NO_CONTRACT"
        addon_utils.disable("asset_contracts", default_set=False)
        assert mod.addon.on_change not in bpy.app.handlers.depsgraph_update_post
        print(
            "RESULT",
            json.dumps({"version": result["version"], "addon": True, "unregistered": True}),
        )
    finally:
        sys.path.remove(dest)
