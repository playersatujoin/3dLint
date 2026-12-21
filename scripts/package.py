# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a deterministic, allowlisted Blender add-on archive."""

from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]


def build():
    import sys

    sys.path.insert(0, str(ROOT))
    from asset_contracts.core import VERSION

    name = "asset_contracts"
    dest = ROOT / "dist" / f"{name}-{VERSION}.zip"
    dest.parent.mkdir(exist_ok=True)
    with ZipFile(dest, "w") as archive:
        for source in [*sorted((ROOT / name).glob("*.py")), ROOT / "LICENSE", ROOT / "README.md"]:
            if source.is_symlink():
                raise ValueError(f"Refusing symlink {source}")
            entry = ZipInfo(f"{name}/{source.name}", (2026, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            archive.writestr(entry, source.read_bytes(), compress_type=ZIP_DEFLATED)
    return dest


if __name__ == "__main__":
    print(build())
