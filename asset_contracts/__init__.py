# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender add-on entry point. Lazy imports keep the schema usable in CI."""

from .core import KEY, diff, parse

__all__ = ["KEY", "define", "diff", "latest", "parse", "register", "snap", "unregister", "validate"]

bl_info = {
    "name": "Asset Contracts",
    "author": "Asset Contracts contributors",
    "version": (0, 2, 0),
    "blender": (5, 3, 0),
    "location": "View3D > Sidebar > Contracts",
    "description": "Check modular assets, snap typed sockets and inspect evaluated geometry",
    "category": "Object",
}


def register():
    from . import addon

    addon.register()


def unregister():
    from . import addon

    addon.unregister()


def define(obj, contract):
    import json

    obj[KEY] = json.dumps(parse(contract), allow_nan=False, separators=(",", ":"))
    obj.update_tag()


def validate(objects=None, *, motion=False):
    from . import addon

    return addon.validate(objects, motion=motion)


def latest():
    from . import addon

    return addon.latest()


def snap(obj):
    from . import addon

    return addon.publish(addon.snap(obj))
