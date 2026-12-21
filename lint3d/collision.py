# SPDX-License-Identifier: GPL-3.0-or-later
"""Automatic component and triangle intersection checks on evaluated surfaces.

A multilevel index prunes disjoint boxes. Only triangle measurements or closed
volume samples can produce findings. All arrays are plain snapshots in meters.
"""

from collections import defaultdict
from time import monotonic

import numpy as np
from mathutils import Vector

from .spatial import EPS, Z_EPS, Incomplete, Surface

BATCH = 32768


def labels(faces, size):
    """Union connected triangle vertices. The smallest vertex identifies each part."""
    roots = np.arange(size, dtype=np.int32)
    while len(faces):
        ids = roots[faces]
        low = ids.min(axis=1)
        high = ids.max(axis=1)
        active = high != low
        if not active.any():
            break
        faces = faces[active]
        np.minimum.at(roots, high[active], low[active])
        while True:
            compressed = roots[roots]
            if np.array_equal(compressed, roots):
                break
            roots = compressed
    return roots


def morton(points):
    """Interleave 10 bits of each coordinate for spatial locality."""
    xyz = ((points - points.min(axis=0)) * 1023 / np.maximum(np.ptp(points, axis=0), EPS)).astype(
        np.uint32
    )
    for shift, mask in ((16, 0x030000FF), (8, 0x0300F00F), (4, 0x030C30C3), (2, 0x09249249)):
        xyz = (xyz | (xyz << shift)) & mask
    return xyz[:, 0] | xyz[:, 1] << 1 | xyz[:, 2] << 2


class Boxes:
    """Flat binary hierarchy, one level per array. The last node can be unary."""

    def __init__(self, low, high):
        order = np.argsort(morton(low + high), kind="stable").astype(np.int32)
        self.order = order
        lo, hi = low[order], high[order]
        self.levels = [(lo, hi)]
        while len(lo) > 1:
            lo = np.minimum.reduceat(lo, np.arange(0, len(lo), 2), axis=0)
            hi = np.maximum.reduceat(hi, np.arange(0, len(hi), 2), axis=0)
            self.levels.append((lo, hi))

    def overlaps(self, other):
        # Cap intermediate allocation, even when many bounds coincide.
        same = self is other
        stack = [
            (
                len(self.levels) - 1,
                len(other.levels) - 1,
                np.zeros(1, dtype=np.int32),
                np.zeros(1, dtype=np.int32),
            )
        ]
        while stack:
            a, b, x, y = stack.pop()
            al, ah = self.levels[a]
            bl, bh = other.levels[b]
            if a == b == 0 and same:
                sel = x < y
                x, y = x[sel], y[sel]
            if not len(x):
                continue
            hit = np.ones(len(x), dtype=bool)
            for k in range(3):
                hit &= (al[x, k] <= bh[y, k] + Z_EPS) & (bl[y, k] <= ah[x, k] + Z_EPS)
            if not hit.any():
                continue
            x, y = x[hit], y[hit]
            if a == b == 0:
                yield self.order[x], other.order[y]
                continue
            if a >= b:
                x = np.repeat(x * 2, 2)
                x[1::2] += 1
                y = np.repeat(y, 2)
                a1 = a - 1
            else:
                a1 = a
            if b >= a:
                y = np.repeat(y * 2, 2)
                y[1::2] += 1
                x = np.repeat(x, 2)
                b -= 1
            a = a1
            keep = (x < len(self.levels[a][0])) & (y < len(other.levels[b][0]))
            if same:
                keep &= x <= y
            x, y = x[keep], y[keep]
            for i in range(0, len(x), BATCH):
                stack.append((a, b, x[i : i + BATCH], y[i : i + BATCH]))


def dot(a, b):
    return np.einsum("ij,ij->i", a, b)


def directions(v):
    return v / np.maximum(np.linalg.norm(v, axis=1)[:, None], 1e-30)


def projected_overlap(a, b, normal):
    """Positive area on all in-plane separating axes. Shared edges do not count."""
    keep = np.ones(len(a), dtype=bool)
    for t in (a, b):
        for k in range(3):
            axis = directions(np.cross(normal, t[:, k] - t[:, k - 1]))
            u = np.einsum("ijk,ik->ij", a, axis)
            v = np.einsum("ijk,ik->ij", b, axis)
            keep &= (
                np.minimum(u.max(axis=1), v.max(axis=1)) - np.maximum(u.min(axis=1), v.min(axis=1))
            ) > EPS
    return keep


def section(t, d, axis):
    """Project each triangle's cut by the opposite plane onto the common line."""
    u = np.einsum("ijk,ik->ij", t, axis)
    low = np.full(len(t), np.inf)
    high = -low
    for i in range(3):
        p, q = d[:, i], d[:, i - 1]
        ratio = np.divide(p, p - q, out=np.zeros_like(p), where=p != q)
        value = u[:, i] + ratio * (u[:, i - 1] - u[:, i])
        hit = (p * q <= 0) & (p != q)
        np.minimum(low, value, out=low, where=hit)
        np.maximum(high, value, out=high, where=hit)
    return low, high


def classify(a, b, na, nb):
    """Return crossing and same-facing overlap masks, plus witness points."""
    da = np.einsum("ijk,ik->ij", a - b[:, 0:1], nb)
    db = np.einsum("ijk,ik->ij", b - a[:, 0:1], na)
    cross = (
        (da.min(axis=1) < -EPS)
        & (da.max(axis=1) > EPS)
        & (db.min(axis=1) < -EPS)
        & (db.max(axis=1) > EPS)
    )
    stacked = (
        (dot(na, nb) > 0.999999)
        & (np.max(np.abs(da), axis=1) <= Z_EPS)
        & (np.max(np.abs(db), axis=1) <= Z_EPS)
    )
    if cross.any():
        axis = directions(np.cross(na[cross], nb[cross]))
        amin, amax = section(a[cross], da[cross], axis)
        bmin, bmax = section(b[cross], db[cross], axis)
        cross[cross] = (np.minimum(amax, bmax) - np.maximum(amin, bmin)) > EPS
    if stacked.any():
        stacked[stacked] = projected_overlap(a[stacked], b[stacked], na[stacked])
    return cross, stacked & ~cross


class MeshIndex:
    def __init__(self, surface):
        self.surface = surface
        self.f = surface.indices
        xyz = surface.xyz
        roots = labels(self.f, len(xyz))
        self.keys, self.first, self.parts = np.unique(
            roots[self.f[:, 0]], return_index=True, return_inverse=True
        )
        self.parts = self.parts.ravel().astype(np.int32)
        self.order = np.argsort(self.parts, kind="stable")
        self.offsets = np.r_[0, np.cumsum(np.bincount(self.parts))]
        triangles = xyz[self.f]
        self.normals = directions(
            np.cross(triangles[:, 1] - triangles[:, 0], triangles[:, 2] - triangles[:, 0])
        )
        lo, hi = triangles.min(axis=1), triangles.max(axis=1)
        self.lo = np.minimum.reduceat(lo[self.order], self.offsets[:-1], axis=0)
        self.hi = np.maximum.reduceat(hi[self.order], self.offsets[:-1], axis=0)
        self.boxes = Boxes(lo, hi)
        self.parts_tree = Boxes(self.lo, self.hi)
        self._volumes = {}

    def volume(self, part):
        if part not in self._volumes:
            ids = self.order[self.offsets[part] : self.offsets[part + 1]]
            verts, inv = np.unique(self.f[ids], return_inverse=True)
            f = inv.reshape(-1, 3)
            closed = self.surface.closed
            if not closed:
                # A mesh may contain both solid parts and single sheets.
                edges = np.concatenate([f[:, [0, 1]], f[:, [1, 2]], f[:, [2, 0]]])
                u, v = edges.T
                undirected = np.minimum(u, v) * len(verts) + np.maximum(u, v)
                closed = bool(np.all(np.unique(undirected, return_counts=True)[1] == 2))
            self._volumes[part] = Surface(self.surface.xyz[verts], f, True) if closed else None
        return self._volumes[part]


def containment(a, b, seen, reverse=False):
    """A nested shell may have no triangle crossings. Probe it inside a closed part."""
    for u, v in a.parts_tree.overlaps(b.parts_tree):
        choices = [(u, v)]
        if a is b:
            choices.append((v, u))
        for x, y in choices:
            fits = (
                (a.lo[x] >= b.lo[y] - EPS) & (a.hi[x] <= b.hi[y] + EPS) & (b.hi[y] - b.lo[y] > EPS)
            ).all(axis=1)
            for i, j in zip(x[fits].tolist(), y[fits].tolist(), strict=True):
                key = (j, i) if reverse else (i, j)
                if a is b:
                    key = tuple(sorted(key))
                if key in seen:
                    continue
                volume = b.volume(j)
                if volume is None:
                    continue
                points = a.surface.xyz[a.f[a.first[i]]]
                for pt in (points.mean(axis=0), *points):
                    state = volume_state(volume, pt)
                    if state:
                        break
                if state == 1 or state is None:
                    left, right = (j, i) if reverse else (i, j)
                    seen[key] = (
                        "INTERSECTION" if state else "AMBIGUOUS_VOLUME",
                        left,
                        right,
                        None,
                        None,
                        pt,
                    )


def volume_state(volume, point):
    """Retry ambiguous parity in double precision using the oriented solid angle."""
    try:
        return volume.contains(Vector(point))
    except Incomplete:
        tris = volume.prepare() - point
        x, y, z = tris[:, 0], tris[:, 1], tris[:, 2]
        lx, ly, lz = np.linalg.norm(tris, axis=2).T
        top = dot(x, np.cross(y, z))
        bottom = lx * ly * lz + dot(x, y) * lz + dot(y, z) * lx + dot(z, x) * ly
        winding = abs(float(np.arctan2(top, bottom).sum() / (2 * np.pi)))
        if winding < 1e-5:
            return -1
        if abs(winding - 1) < 1e-5:
            return 1
        return None


def detect_steps(a, b):
    """One measured finding per intersecting pair of components, with a witness."""
    same = a is b
    found = {}
    checkpoint = monotonic()
    for x, y in a.boxes.overlaps(b.boxes):
        if monotonic() - checkpoint > 0.03:
            yield
            checkpoint = monotonic()
        if same:
            # A common vertex makes triangle adjacency an expected contact.
            xf, yf = a.f[x], b.f[y]
            independent = np.ones(len(x), dtype=bool)
            for i in range(3):
                for j in range(3):
                    independent &= xf[:, i] != yf[:, j]
            x, y = x[independent], y[independent]
        if not len(x):
            continue
        t1, t2 = a.surface.xyz[a.f[x]], b.surface.xyz[b.f[y]]
        cross, overlay = classify(t1, t2, a.normals[x], b.normals[y])
        for mask, code in ((cross, "INTERSECTION"), (overlay, "Z_FIGHTING")):
            where = np.flatnonzero(mask)
            if not len(where):
                continue
            left, right = a.parts[x[where]], b.parts[y[where]]
            if same:
                left, right = np.minimum(left, right), np.maximum(left, right)
            _, first = np.unique(left.astype(np.int64) * len(b.keys) + right, return_index=True)
            for h in first:
                k = where[h]
                u, v = x[k], y[k]
                key = (int(left[h]), int(right[h]))
                if key in found and (code == "Z_FIGHTING" or found[key][0] == "INTERSECTION"):
                    continue
                lo = np.maximum(t1[k].min(axis=0), t2[k].min(axis=0))
                hi = np.minimum(t1[k].max(axis=0), t2[k].max(axis=0))
                found[key] = (code, a.parts[u], b.parts[v], int(u), int(v), (lo + hi) / 2)
    containment(a, b, found)
    if not same:
        containment(b, a, found, True)
    results = defaultdict(list)
    for code, i, j, u, v, p in found.values():
        if code == "Z_FIGHTING" and (not same or i != j):
            # Axially aligned boxes can share side faces despite overlapping
            # volumes. Confirm an interior point instead of relying on bounds.
            lo = np.maximum(a.lo[i], b.lo[j])
            hi = np.minimum(a.hi[i], b.hi[j])
            if np.all(hi - lo > 2 * EPS):
                av, bv = a.volume(i), b.volume(j)
                center = (lo + hi) / 2
                if av and bv and volume_state(av, center) == 1 and volume_state(bv, center) == 1:
                    code = "INTERSECTION"
                    u, v, p = None, None, center
        data = dict(parts=[int(a.keys[i]), int(b.keys[j])], near_m=p.round(6).tolist())
        if u is not None:
            data["triangles"] = [u, v]
        else:
            data["sample_inside"] = code == "INTERSECTION"
        results[code].append(data)
    return results


def neighbor_surface(o, graph, unit):
    """Read an unselected potential neighbor only when its bounds overlap."""
    from .geometry import array

    if o.mode == "EDIT":
        raise Incomplete("Exit Edit Mode for neighbor evaluation")
    ev = o.evaluated_get(graph)
    mesh = ev.data
    matrix = np.array(ev.matrix_world)
    xyz = array(mesh.vertices, "co", 3, np.float32).astype(np.float64)
    tri = array(mesh.loop_triangles, "vertices", 3)
    xyz = (xyz @ matrix[:3, :3].T + matrix[:3, 3]) * unit
    if not len(tri) or not np.isfinite(xyz).all():
        raise Incomplete("Missing or invalid neighbor geometry")
    return Surface(xyz, tri, False)


def scan(scene, graph, unit, surfaces, ids, pairs, emit):
    """Visit the requested meshes, every nearby neighbor and internal geometry."""
    import bpy

    from .engine import read

    selected = set(surfaces)
    bounds = {}
    for o in scene.objects:
        if o.type != "MESH":
            continue
        if o in selected:
            bounds[o] = (surfaces[o].lo, surfaces[o].hi)
        elif o not in ids and o.name in bpy.context.view_layer.objects:
            ev = o.evaluated_get(graph)
            mat = np.array(ev.matrix_world)
            corners = (np.array(ev.bound_box) @ mat[:3, :3].T + mat[:3, 3]) * unit
            bounds[o] = (corners.min(axis=0), corners.max(axis=0))
    stats = dict(
        meshes=len(selected),
        components=0,
        neighbors=0,
        candidates=0,
        checked=0,
        internal=0,
        incomplete=0,
        overrides=0,
    )
    if not selected:
        return stats
    names = sorted(bounds, key=lambda o: o.name)
    tree = Boxes(np.array([bounds[o][0] for o in names]), np.array([bounds[o][1] for o in names]))
    tasks = [(o, o) for o in names if o in selected]
    for x, y in tree.overlaps(tree):
        for i, j in zip(x, y, strict=True):
            a, b = names[min(i, j)], names[max(i, j)]
            if a not in selected and b not in selected:
                continue
            if a not in selected:
                a, b = b, a
            tasks.append((a, b))
    stats["candidates"] = len(tasks) - len(selected)
    stats["neighbors"] = len({b for _, b in tasks if b not in selected})
    keys = dict(ids)
    cache = {}

    def index(o):
        if o not in cache:
            if o in surfaces:
                surface = surfaces[o]
            else:
                surface = neighbor_surface(o, graph, unit)
            cache[o] = MeshIndex(surface)
            if o in selected:
                stats["components"] += len(cache[o].keys)
        return cache[o]

    remaining = defaultdict(int)
    for a, b in tasks:
        remaining[a] += 1
        remaining[b] += 1
    for progress, (a, b) in enumerate(tasks, 1):
        if b not in keys:
            keys[b] = read(b)[0].get("id", "@" + b.name)
        explicit = pairs.get(tuple(sorted((keys[a], keys[b])))) if a != b else None
        if explicit and explicit[2] != "avoid":
            stats["overrides"] += 1
        else:
            meta = dict(
                target=keys[b],
                target_object=b.name,
                internal=a == b,
                automatic=not explicit,
                render_hidden=bool(a.hide_render or b.hide_render),
            )
            try:
                run = detect_steps(index(a), index(b))
                while True:
                    try:
                        next(run)
                        yield ("Intersections", progress - 1, len(tasks))
                    except StopIteration as done:
                        findings = done.value
                        break
                stats["internal" if a == b else "checked"] += 1
                for code, items in findings.items():
                    level = "ERROR" if explicit else "WARNING"
                    if code == "AMBIGUOUS_VOLUME":
                        level = "UNTESTED"
                        stats["incomplete"] += 1
                    text = {
                        "INTERSECTION": "Intersecting geometry",
                        "Z_FIGHTING": "Coplanar area overlap",
                        "AMBIGUOUS_VOLUME": "Uncertain containment",
                    }[code]
                    emit(a, level, code, text, **meta, count=len(items), examples=items[:12])
            except Exception as exc:
                stats["incomplete"] += 1
                emit(a, "UNTESTED", "SPATIAL", f"{type(exc).__name__}: {exc}", **meta)
        for obj in (a, b):
            remaining[obj] -= 1
            if remaining[obj] == 0:
                cache.pop(obj, None)
        yield ("Intersections", progress, len(tasks))
    return stats
