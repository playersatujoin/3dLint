# SPDX-License-Identifier: GPL-3.0-or-later
"""Add a two-block joint test in a disposable scene. Does not save or delete objects."""

import json

import bmesh
import bpy

import asset_contracts as ac


def block(name, size, z):
    mesh = bpy.data.meshes.new(name)
    bm = bmesh.new()
    try:
        bmesh.ops.create_cube(bm, size=1)
        for v in bm.verts:
            for i in range(3):
                v.co[i] *= size[i]
        bm.to_mesh(mesh)
    finally:
        bm.free()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    obj.location.z = z
    return obj


def demo():
    if bpy.context.scene.unit_settings.scale_length != 1:
        raise ValueError("Use a disposable scene at unit scale 1")
    if any('"ac-demo.' in str(o.get(ac.KEY, "")) for o in bpy.context.scene.objects):
        raise ValueError("Demo IDs are already in use")
    wall = block("AC Demo · Wall", (3, 0.20, 2.5), 1.25)
    roof = block("AC Demo · Roof", (3.3, 0.5, 0.10), 2.562)
    ac.define(
        wall,
        {
            "version": 1,
            "id": "ac-demo.wall",
            "profile": "building",
            "kind": "wall",
            "closed": True,
            "sockets": [
                {
                    "name": "top",
                    "type": "seat",
                    "accepts": ["roof"],
                    "required": True,
                    "at": [0, 0, 1.25],
                }
            ],
        },
    )
    ac.define(
        roof,
        {
            "version": 1,
            "id": "ac-demo.roof",
            "profile": "building",
            "kind": "roof",
            "closed": True,
            "mount": {"host": "ac-demo.wall", "socket": "top", "type": "seat", "at": [0, 0, -0.05]},
            "relations": [{"target": "ac-demo.wall", "rule": "support", "distance": 0.001}],
        },
    )
    return wall, roof


if __name__ == "__main__":
    wall, roof = demo()
    print(json.dumps(ac.validate([roof]), indent=2))
