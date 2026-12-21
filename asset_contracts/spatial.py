# SPDX-License-Identifier: GPL-3.0-or-later
"""Bounded triangle tests in world meters. Never treat an AABB hit as proof."""

from math import inf
from time import monotonic

import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree
from mathutils.geometry import closest_point_on_tri, intersect_line_line

EPS = 1e-6
Z_EPS = 0.0001
MAX_PAIRS = 30000


class Incomplete(Exception):
    """No verdict can be reached under this budget or with this geometry."""


def bounds_gap(a, b):
    return float(np.linalg.norm(np.maximum(np.maximum(a.lo - b.hi, b.lo - a.hi), 0)))


class Surface:
    def __init__(self, xyz, triangles, closed):
        self.xyz, self.indices, self.closed = xyz, triangles, closed
        self.lo, self.hi = xyz.min(axis=0), xyz.max(axis=0)
        self._tree = None
        self._faces = None

    def prepare(self):
        if self._faces is None:
            self._faces = self.xyz[self.indices]
            self.low = self._faces.min(axis=1)
            self.high = self._faces.max(axis=1)
        return self._faces

    def contains(self, p):
        if not self.closed:
            raise Incomplete("Volume test needs a watertight target")
        if self._tree is None:
            self._tree = BVHTree.FromPolygons(
                self.xyz.tolist(), self.indices.tolist(), all_triangles=True
            )
        _, _, index, d = self._tree.find_nearest(p)
        if d is None:
            raise Incomplete("No valid triangle for volume test")
        if d <= EPS:
            return 0
        # BVH nearest points use single precision. Check the actual face plane
        # and half-spaces before classifying a ray starting on a boundary.
        face = tuple(map(Vector, self.prepare()[index]))
        n = normal(face)
        if abs((p - face[0]).dot(n)) <= EPS and all(
            n.cross(v - u).normalized().dot(p - u) >= -EPS for u, v in edges(face)
        ):
            return 0
        # Two oblique rays reduce ambiguity at a shared edge. Boundary is separate.
        parities = []
        for direction in (Vector((1, 0.3179, 0.5137)), Vector((-0.8713, 1, 0.1439))):
            origin = p
            for n in range(128):
                point = self._tree.ray_cast(origin, direction)[0]
                if point is None:
                    parities.append(n % 2)
                    break
                origin = point + direction * (EPS * 2)
            else:
                raise Incomplete("Excessive ray intersections")
        if parities[0] != parities[1]:
            raise Incomplete("Ambiguous volume test")
        return 1 if parities[0] else -1


def edges(t):
    return ((t[0], t[1]), (t[1], t[2]), (t[2], t[0]))


def normal(t):
    n = (t[1] - t[0]).cross(t[2] - t[0])
    if n.length < 1e-12:
        raise Incomplete("Degenerate triangle")
    return n.normalized()


def face_overlap(a, b, n):
    # Separating axes in the shared plane. A common edge has zero area.
    for start, end in edges(a) + edges(b):
        axis = n.cross(end - start).normalized()
        left, right = [axis.dot(p - a[0]) for p in a], [axis.dot(p - a[0]) for p in b]
        if min(max(left), max(right)) - max(min(left), min(right)) <= EPS:
            return False
    return True


def pierces(a, b, n):
    for u, v in edges(a):
        x, y = n.dot(u - b[0]), n.dot(v - b[0])
        if min(x, y) < -EPS and max(x, y) > EPS:
            q = u.lerp(v, x / (x - y))
            if all(n.cross(t - s).normalized().dot(q - s) > EPS for s, t in edges(b)):
                return True
    return False


def triangle_pair(a, b):
    a, b = tuple(map(Vector, a)), tuple(map(Vector, b))
    na, nb = normal(a), normal(b)
    parallel = abs(na.dot(nb)) > 0.999999
    overlay = parallel and max(abs(na.dot(p - a[0])) for p in b) <= Z_EPS and face_overlap(a, b, na)
    if not parallel and (pierces(a, b, nb) or pierces(b, a, na)):
        return 0.0, True, False
    d = min(
        (p - closest_point_on_tri(p, *t)).length for t, other in ((a, b), (b, a)) for p in other
    )
    if d > EPS:
        for u, v in edges(a):
            for x, y in edges(b):
                pair = intersect_line_line(u, v, x, y)
                if pair:
                    p, q = pair
                    if (p - u).dot(p - v) <= 0 and (q - x).dot(q - y) <= 0:
                        d = min(d, (p - q).length)
    return d, False, overlay


def samples(surface):
    # Vertices plus face centers catch identical or aligned boxes via inward probes.
    for p in surface.xyz:
        yield Vector(p)
    for t in surface.prepare():
        yield Vector(t.mean(axis=0))


def check_pair(a, b, rule, distance, deadline):
    if rule == "allow":
        return []

    def budget():
        if monotonic() > deadline:
            raise Incomplete("Spatial time budget exhausted")

    def fail(code, msg, **measurements):
        return [(code, msg, measurements)]

    gap = bounds_gap(a, b)
    threshold = max(Z_EPS, distance) + EPS
    if gap > threshold:
        if rule in ("touch", "support", "inside"):
            return fail("GAP", "Bounds are separated", minimum_gap_m=gap)
        return []
    budget()
    if not len(a.indices) or not len(b.indices):
        raise Incomplete("Both meshes need faces")
    if len(a.indices) * len(b.indices) > 25000000:
        raise Incomplete("Use lower resolution collision proxies for this pair")
    if rule == "support" and (abs(a.lo[2] - b.hi[2]) > distance + EPS or a.hi[2] <= b.hi[2]):
        return fail(
            "SUPPORT",
            "Base must rest on the top of its support (+Z)",
            offset_m=float(a.lo[2] - b.hi[2]),
        )
    left, right = a.prepare(), b.prepare()
    count = 0
    nearest, overlay, crossing = inf, None, None
    for i, t in enumerate(left):
        budget()
        candidates = np.flatnonzero(
            ((b.low <= a.high[i] + threshold) & (b.high >= a.low[i] - threshold)).all(axis=1)
        )
        count += len(candidates)
        if count > MAX_PAIRS:
            raise Incomplete("Triangle candidate limit reached")
        for j in candidates:
            if int(j) % 32 == 0:
                budget()
            d, crosses, stacked = triangle_pair(t, right[j])
            nearest = min(d, nearest)
            if crosses:
                crossing = [i, int(j)]
                break
            if stacked:
                overlay = [i, int(j)]
        if crossing:
            break
    if crossing:
        return fail("INTERSECTION", "Surfaces cross", triangles=crossing)
    if rule == "inside":
        for p in samples(a):
            budget()
            if b.contains(p) < 0:
                return fail("OUTSIDE", "A sample lies outside the container", point_m=list(p))
        return []
    if rule == "clearance" and nearest + EPS < distance:
        return fail("CLEARANCE", "Surfaces are too close", gap_m=nearest, required_m=distance)
    if rule in ("support", "touch") and nearest > distance + EPS:
        return fail("GAP", "No contact within tolerance", tolerance_m=distance)
    for own, other in ((a, b), (b, a)):
        if other.closed:
            for p in samples(own):
                budget()
                if other.contains(p) > 0:
                    return fail("INTERSECTION", "Sample inside another solid", point_m=list(p))
    if rule == "avoid" and overlay:
        return fail(
            "Z_FIGHTING", "Coplanar area overlap or near-coincident surfaces", triangles=overlay
        )
    if rule in ("support", "touch") and overlay and a.closed and b.closed:
        # Touching solids have opposite outward normals. Coincident solids
        # can otherwise pass all vertex-on-boundary tests.
        i, j = overlay
        face = tuple(map(Vector, left[i]))
        center = sum(face, Vector((0, 0, 0))) / 3
        for sign in (-1, 1):
            probe = center + normal(face) * (EPS * 8 * sign)
            if a.contains(probe) > 0 and b.contains(probe) > 0:
                return fail("INTERSECTION", "Coincident solids share interior volume")
    return []
