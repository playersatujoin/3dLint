# SPDX-License-Identifier: GPL-3.0-or-later
"""Read evaluated meshes without mutating the source or changing modes."""

import numpy as np

from .spatial import Incomplete, Surface


def array(collection, key, width, dtype=np.int32):
    out = np.empty(len(collection) * width, dtype=dtype)
    collection.foreach_get(key, out)
    return out.reshape(-1, width)


def inspect(obj, graph, unit, c, add, live):
    ev = obj.evaluated_get(graph)
    if c.get("unit_scale") and any(abs(x - 1) > 1e-5 for x in ev.matrix_world.to_scale()):
        add("ERROR", "SCALE", "World scale must be 1 on all axes")
    if obj.type == "ARMATURE":
        if len(obj.data.bones) > c.get("max_bones", float("inf")):
            add("ERROR", "BONE_BUDGET", "Armature exceeds bone budget", actual=len(obj.data.bones))
        return None
    if obj.type != "MESH":
        if obj.type != "EMPTY":
            add(
                "UNTESTED",
                "UNSUPPORTED",
                "Only mesh geometry, armatures and transform sockets are supported",
            )
        return None
    if obj.mode == "EDIT":
        raise Incomplete("Exit Edit Mode to check evaluated geometry")
    mesh = ev.data
    nv, nf, ne = len(mesh.vertices), len(mesh.polygons), len(mesh.edges)
    if not nv or not nf:
        add("ERROR", "EMPTY_MESH", "No usable faces")
        return None
    if live and (nv > 100000 or len(mesh.loops) > 450000):
        raise Incomplete("Large mesh deferred to explicit validation")
    xyz = array(mesh.vertices, "co", 3, np.float32).astype(np.float64)
    matrix = np.array(ev.matrix_world)
    xyz = (xyz @ matrix[:3, :3].T + matrix[:3, 3]) * unit
    if not np.isfinite(xyz).all():
        add("ERROR", "NONFINITE", "Vertex or transform is not finite")
        return None
    tri = array(mesh.loop_triangles, "vertices", 3)

    def flag(mask, level, code, msg, domain):
        ids = np.flatnonzero(mask)
        if len(ids):
            add(level, code, msg, domain=domain, count=int(len(ids)), indices=ids[:12].tolist())
        return bool(len(ids))

    p, q, r = (xyz[tri[:, k]] for k in range(3))
    degenerate = flag(
        np.linalg.norm(np.cross(q - p, r - p), axis=1) < 1e-12,
        "ERROR",
        "ZERO_AREA",
        "Degenerate triangle",
        "triangle",
    )
    edges = array(mesh.edges, "vertices", 2)
    flag(
        np.linalg.norm(xyz[edges[:, 0]] - xyz[edges[:, 1]], axis=1) < 1e-7,
        "ERROR",
        "SHORT_EDGE",
        "Edge shorter than 0.1 micrometers",
        "edge",
    )
    flag(
        np.bincount(edges.ravel(), minlength=nv) == 0,
        "WARNING",
        "ISOLATED",
        "Isolated vertex",
        "vertex",
    )
    edge_ids = array(mesh.loops, "edge_index", 1).ravel()
    usages = np.bincount(edge_ids, minlength=ne)
    flag(usages > 2, "ERROR", "NON_MANIFOLD", "More than two incident polygons", "edge")
    flag(usages == 0, "WARNING", "LOOSE_EDGE", "Edge without face", "edge")
    if c.get("closed"):
        flag(usages == 1, "ERROR", "BOUNDARY", "Open boundary on a closed mesh", "edge")
    starts = array(mesh.loops, "vertex_index", 1).ravel()
    sign = np.where(edges[edge_ids, 0] == starts, 1, -1)
    winding = flag(
        (usages == 2) & (np.bincount(edge_ids, weights=sign, minlength=ne) != 0),
        "ERROR",
        "WINDING",
        "Adjacent faces have inconsistent winding",
        "edge",
    )
    closed = bool(np.all(usages == 2) and not degenerate and not winding)
    if closed:
        p0 = xyz.mean(axis=0)
        volume = float(np.einsum("ij,ij->", p - p0, np.cross(q - p0, r - p0)) / 6)
        if volume < -1e-12:
            add(
                "WARNING",
                "INWARD",
                "Negative total signed volume. Inspect normals and mirror transforms",
            )
    # Coincident positions can also be intentional seams.
    positions = np.ascontiguousarray(xyz + 0.0).view("V24").ravel()
    _, indices, inverse = np.unique(positions, return_index=True, return_inverse=True)
    if len(indices) < nv:
        duplicate = np.ones(nv, dtype=bool)
        duplicate[indices] = False
        flag(
            duplicate,
            "WARNING",
            "DUPLICATE_VERTEX",
            "Coincident positions. Review before welding",
            "vertex",
        )
    faces = (
        np.ascontiguousarray(np.sort(inverse.ravel()[tri], axis=1).astype(np.int64, copy=False))
        .view("V24")
        .ravel()
    )
    _, unique = np.unique(faces, return_index=True)
    if len(unique) < len(tri):
        duplicate = np.ones(len(tri), dtype=bool)
        duplicate[unique] = False
        flag(
            duplicate,
            "ERROR",
            "DUPLICATE_FACE",
            "Coincident triangle with identical corners",
            "triangle",
        )
    if len(tri) > c.get("max_triangles", float("inf")):
        add("ERROR", "TRIANGLE_BUDGET", "Triangle budget exceeded", actual=len(tri))
    if c.get("uv"):
        if not mesh.uv_layers.active:
            add("ERROR", "UV_MISSING", "No active UV map")
        else:
            uv = array(mesh.uv_layers.active.uv, "vector", 2, np.float32)
            a, b, d = (uv[array(mesh.loop_triangles, "loops", 3)[:, k]] for k in range(3))
            e, f = b - a, d - a
            area = np.abs(e[:, 0] * f[:, 1] - e[:, 1] * f[:, 0])
            flag(
                (area < 1e-12) | ~np.isfinite(area),
                "ERROR",
                "UV_AREA",
                "Missing or collapsed UV area",
                "triangle",
            )
    slots = ev.material_slots
    if c.get("material"):
        used = set(array(mesh.polygons, "material_index", 1).ravel())
        if any(i >= len(slots) or not slots[int(i)].material for i in used):
            add("ERROR", "MATERIAL_MISSING", "Faces have no assigned material")
    if len(slots) > c.get("max_materials", float("inf")):
        add("ERROR", "MATERIAL_BUDGET", "Material slot count exceeded", actual=len(slots))
    if "max_texture_px" in c:
        for slot in slots:
            tree = getattr(slot.material, "node_tree", None)
            if tree:
                for node in tree.nodes:
                    if node.type == "GROUP":
                        add("UNTESTED", "TEXTURE_GROUP", "Inspect nested shader groups separately")
                    if node.type == "TEX_IMAGE":
                        if not node.image or min(node.image.size) == 0:
                            add("ERROR", "TEXTURE_MISSING", "Missing image data")
                        elif max(node.image.size) > c["max_texture_px"]:
                            add(
                                "ERROR",
                                "TEXTURE_BUDGET",
                                "Image exceeds maximum side",
                                target=node.image.name,
                            )
    return Surface(xyz, tri, closed)
