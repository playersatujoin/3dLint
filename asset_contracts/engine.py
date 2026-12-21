# SPDX-License-Identifier: GPL-3.0-or-later
"""Resolve references, validate joint frames, run scoped and sampled checks."""

from collections import defaultdict
from itertools import combinations
from math import atan2, degrees, radians
from time import monotonic

import bpy
from mathutils import Euler, Matrix, Vector

from .collision import scan
from .core import KEY, closure, issue, parse, report
from .geometry import inspect
from .spatial import Incomplete, check_pair


def unit_size(scene):
    return scene.unit_settings.scale_length if scene.unit_settings.system != "NONE" else 1.0


def read(obj):
    if KEY not in obj:
        return {}, None
    try:
        return parse(obj[KEY]), None
    except (ValueError, TypeError, RecursionError, OverflowError) as exc:
        return {}, str(exc)


def scope(scene, objects):
    records = {}
    for o in scene.objects:
        if KEY in o:
            records[o] = read(o)
    if objects is None:
        return {
            o: records.get(o, ({}, None)) for o in scene.objects if o in records or o.type == "MESH"
        }
    chosen = set(objects)
    available = set(scene.objects)
    if not chosen <= available:
        raise ValueError("Objects must belong to the current scene")
    ids = closure(
        [c for c, _ in records.values() if c],
        {records[o][0]["id"] for o in chosen if o in records and records[o][0]},
    )
    return {
        o: records.get(o, ({}, None))
        for o in scene.objects
        if o in chosen or (o in records and records[o][0].get("id") in ids)
    }


def frame_matrix(matrix, config, unit):
    offset = Vector(config.get("at", (0, 0, 0))) / unit
    rotation = Euler(tuple(radians(v) for v in config.get("rotation", (0, 0, 0))), "XYZ")
    return matrix @ Matrix.LocRotScale(offset, rotation, (1, 1, 1))


def pose(matrix):
    if matrix.determinant() <= 0 or not matrix.to_3x3().normalized().is_orthogonal:
        raise Incomplete("Socket frame is mirrored, singular or sheared")
    return matrix.translation, matrix.to_quaternion()


def joint(obj, host, mount, socket, graph, unit):
    base = host.evaluated_get(graph)
    target = base.matrix_world
    if "bone" in socket:
        if host.type != "ARMATURE" or socket["bone"] not in base.pose.bones:
            raise ValueError("Socket needs a valid pose bone on the host armature")
        target = target @ base.pose.bones[socket["bone"]].matrix
    dest, orient = pose(frame_matrix(target, socket, unit))
    current = obj.evaluated_get(graph).matrix_world
    start, rotation = pose(frame_matrix(current, mount, unit))
    delta = orient @ rotation.inverted()
    goal = (
        Matrix.Translation(dest) @ delta.to_matrix().to_4x4() @ Matrix.Translation(-start) @ current
    )
    offset = orient.inverted() @ (start - dest) * unit
    relative = orient.inverted() @ rotation
    angle = degrees(relative.to_matrix().to_quaternion().angle)
    travel = None
    if socket.get("motion") == "hinge":
        # Measure axial rotation in the socket frame, while constraining tilt.
        x = relative @ Vector((1, 0, 0))
        z = Vector((0, 0, 1))
        angle = degrees(z.angle(relative @ z))
        travel = degrees(atan2(x.y, x.x))
    if socket.get("motion") == "rail":
        travel = offset.z
        offset.z = 0.0
    return offset.length, angle, goal, travel


def compatible(c, other, socket):
    m = c["mount"]
    if "min_travel" in m and "motion" not in socket:
        return "Minimum travel requires a moving socket"
    if m["type"] != socket["type"] or c["kind"] not in socket["accepts"]:
        return "Incompatible kind or socket type"
    if "layer" in socket and socket["layer"] != c.get("layer"):
        return "Equipment layer does not match the socket"
    if "body" in other and other["body"] != c.get("body"):
        return "Body variant mismatch or missing body variant"
    return None


def validate_once(objects=None, *, live=False, sampled=False):
    generator = validate_steps(objects, live=live, sampled=sampled)
    while True:
        try:
            next(generator)
        except StopIteration as end:
            return end.value


def validate_steps(objects=None, *, live=False, sampled=False):
    scene = bpy.context.scene
    graph = bpy.context.evaluated_depsgraph_get()
    unit = unit_size(scene)
    start = monotonic()
    evaluated = {}
    records = scope(scene, objects)
    issues = []
    members = defaultdict(list)
    ids = {}
    for o, (c, _) in records.items():
        key = c.get("id", "@" + o.name)
        members[key].append(o)
        ids[o] = key

    def emit(o, level, code, msg, **extra):
        issues.append(issue(level, code, ids[o], msg, object=o.name, **extra))

    if not records:
        issues.append(issue("UNTESTED", "EMPTY_SCOPE", "@scene", "No meshes or contracts in scope"))
    by_id = {key: lst[0] for key, lst in members.items() if len(lst) == 1 and records[lst[0]][0]}
    occupants = defaultdict(list)
    groups = defaultdict(list)
    pairs = {}
    surfaces = {}
    positions = {}
    parents = {}
    for progress, (o, (c, err)) in enumerate(records.items(), 1):
        yield ("Geometry", progress, len(records))
        key = ids[o]
        if len(members[key]) > 1:
            emit(o, "ERROR", "DUPLICATE_ID", "Each object needs a unique contract ID")
        if err:
            emit(o, "ERROR", "INVALID_CONTRACT", err)
        elif not c:
            emit(o, "UNTESTED", "NO_CONTRACT", "Automatic checks only. No declared behavior.")
        if c.get("review"):
            emit(
                o,
                "UNTESTED",
                "REVIEW",
                "Human review requested. Inspect saved renders and reference",
            )
        if c.get("frames") and not sampled:
            emit(o, "UNTESTED", "MOTION", "Run sample checks at the requested frames")
        if o.name not in bpy.context.view_layer.objects:
            emit(o, "UNTESTED", "EXCLUDED", "Object is outside the active view layer")
            continue
        if o.type != "MESH" and any(
            k in c
            for k in (
                "closed",
                "material",
                "uv",
                "max_triangles",
                "max_texture_px",
                "max_materials",
                "rig",
            )
        ):
            emit(o, "ERROR", "TYPE", "Mesh-specific rules require a mesh")
        if "max_bones" in c and o.type != "ARMATURE":
            emit(o, "ERROR", "TYPE", "Bone budget requires an armature")
        try:
            surface = inspect(o, graph, unit, c, lambda *a, obj=o, **kw: emit(obj, *a, **kw), live)
            if surface:
                surfaces[key] = surface
                evaluated[o] = surface
        except Incomplete as exc:
            emit(o, "UNTESTED", "GEOMETRY", str(exc))
        except Exception as exc:
            emit(o, "UNTESTED", "EVALUATION", f"{type(exc).__name__}: {exc}")
        if not c or key not in by_id:
            continue
        if "assembly" in c and o.type == "MESH":
            groups[c["assembly"]].append(key)
        for target in c.get("requires", []):
            if target not in by_id:
                emit(
                    o,
                    "ERROR",
                    "MISSING_DEPENDENCY",
                    "Missing or ambiguous dependency",
                    target=target,
                )
        if "rig" in c:
            rig = by_id.get(c["rig"])
            if (
                not rig
                or rig.type != "ARMATURE"
                or not any(
                    m.type == "ARMATURE" and m.object == rig and m.show_viewport
                    for m in o.modifiers
                )
            ):
                emit(
                    o,
                    "ERROR",
                    "RIG",
                    "Expected an active armature modifier targeting this rig",
                    target=c["rig"],
                )
            else:
                for bone in c.get("bones", []):
                    group = o.vertex_groups.get(bone)
                    if (
                        bone not in rig.data.bones
                        or not rig.data.bones[bone].use_deform
                        or not group
                    ):
                        emit(o, "ERROR", "BONE", "Missing deform bone or vertex group", target=bone)
                    elif live and len(o.data.vertices) > 10000:
                        emit(o, "UNTESTED", "WEIGHTS", "Run explicit weight check", target=bone)
                    elif not any(
                        g.group == group.index and g.weight > 0
                        for v in o.data.vertices
                        for g in v.groups
                    ):
                        emit(o, "ERROR", "WEIGHTS", "No positive weight", target=bone)
        for r in c.get("relations", []):
            target = r["target"]
            pair = tuple(sorted((key, target)))
            if target not in by_id:
                emit(
                    o,
                    "ERROR",
                    "MISSING_TARGET",
                    "Missing or ambiguous relation target",
                    target=target,
                )
            elif pair in pairs:
                emit(
                    o, "ERROR", "CONFLICT", "Define each pair in one direction only", target=target
                )
            else:
                pairs[pair] = (key, target, r["rule"], r.get("distance", 0.001))
        if "mount" in c:
            m = c["mount"]
            host = by_id.get(m["host"])
            args = dict(target=m["host"], socket=m["socket"])
            if not host:
                emit(o, "ERROR", "MISSING_HOST", "Missing or ambiguous host", **args)
                continue
            parents[key] = m["host"]
            hc = records[host][0]
            s = next((s for s in hc.get("sockets", []) if s["name"] == m["socket"]), None)
            if not s:
                emit(o, "ERROR", "MISSING_SOCKET", "Host has no such socket", **args)
                continue
            problem = compatible(c, hc, s)
            if problem:
                emit(o, "ERROR", "INCOMPATIBLE", problem, **args)
                continue
            occupants[(host, s["name"])].append(o)
            try:
                if host.name not in bpy.context.view_layer.objects:
                    raise Incomplete("Host excluded from active view layer")
                d, angle, _, travel = joint(o, host, m, s, graph, unit)
                if travel is not None:
                    positions[key] = travel
                    lo, hi = s["limits"]
                    slop = 0.0001 if s["motion"] == "hinge" else 0.000001
                    if travel < lo - slop or travel > hi + slop:
                        emit(
                            o,
                            "ERROR",
                            "JOINT_LIMIT",
                            "Outside permitted range",
                            position=travel,
                            limits=[lo, hi],
                            **args,
                        )
                if d > m.get("tolerance", 0.001) or angle > m.get("angle", 0.5):
                    emit(
                        o,
                        "ERROR",
                        "ALIGNMENT",
                        "Socket frames must coincide",
                        gap_m=d,
                        angle_deg=angle,
                        **args,
                    )
            except (ValueError, Incomplete) as exc:
                emit(
                    o,
                    "UNTESTED" if isinstance(exc, Incomplete) else "ERROR",
                    "FRAME",
                    str(exc),
                    **args,
                )
    for key, o in by_id.items():
        seen = set()
        cur = key
        while cur in parents:
            if cur in seen:
                emit(o, "ERROR", "CYCLE", "Attachment chain contains a loop")
                break
            seen.add(cur)
            cur = parents[cur]
        for s in records[o][0].get("sockets", []):
            socket = s["name"]
            occ = occupants[(o, socket)]
            if "bone" in s and (o.type != "ARMATURE" or s["bone"] not in o.data.bones):
                emit(o, "ERROR", "SOCKET_BONE", "Socket bone not found", socket=socket)
            if s.get("required") and not occ:
                emit(
                    o,
                    "ERROR",
                    "EMPTY_SOCKET",
                    "Required socket has no compatible occupant",
                    socket=socket,
                )
            if len(occ) > s.get("capacity", 1):
                emit(
                    o,
                    "ERROR",
                    "CAPACITY",
                    "Socket capacity exceeded",
                    socket=socket,
                    actual=len(occ),
                )
    for group, keys in groups.items():
        if len(keys) > 100:
            emit(
                by_id[keys[0]],
                "UNTESTED",
                "ASSEMBLY_SIZE",
                "Split this assembly into groups of up to 100",
                target=group,
            )
            continue
        for a, b in combinations(sorted(keys), 2):
            pairs.setdefault((a, b), (a, b, "avoid", 0.0))
    stats = yield from scan(scene, graph, unit, evaluated, ids, pairs, emit)
    deadline = monotonic() + 12.0
    for a, b, rule, distance in pairs.values():
        if rule == "allow":
            continue
        try:
            if a not in surfaces or b not in surfaces:
                raise Incomplete("Relation requires two evaluated meshes")
            if rule == "avoid":
                continue
            for code, msg, detail in check_pair(surfaces[a], surfaces[b], rule, distance, deadline):
                emit(by_id[a], "ERROR", code, msg, target=b, rule=rule, **detail)
        except Incomplete as exc:
            emit(by_id[a], "UNTESTED", "SPATIAL", str(exc), target=b)
        except Exception as exc:
            emit(by_id[a], "UNTESTED", "SPATIAL", f"{type(exc).__name__}: {exc}", target=b)
    return report(
        issues,
        ids.values(),
        frame=scene.frame_current,
        live=live,
        positions=positions,
        collision=stats,
        seconds=round(monotonic() - start, 4),
    )


def run(objects=None, *, motion=False, live=False):
    if objects is not None:
        objects = list(objects)
    if not motion:
        return validate_once(objects, live=live)
    scene = bpy.context.scene
    original, sub = scene.frame_current, scene.frame_subframe
    records = scope(scene, objects)
    frames = sorted({f for c, _ in records.values() for f in c.get("frames", [])})
    if not frames:
        return validate_once(objects)
    if len(frames) > 256:
        raise ValueError("Too many unique frames. Split the validation scope")
    start = monotonic()
    base = validate_once(objects, sampled=True)
    issues = base["issues"] if original not in frames or sub else []
    samples = {}
    tested = []
    try:
        for f in frames:
            # Force evaluation even on the current frame after inserting keys.
            scene.frame_set(f)
            value = validate_once(objects, sampled=True)
            issues.extend(dict(i, frame=f) for i in value["issues"])
            samples[str(f)] = value["positions"]
            tested.append(f)
    finally:
        scene.frame_set(original, subframe=sub)
    for obj, (c, _) in records.items():
        minimum = c.get("mount", {}).get("min_travel")
        if minimum is None:
            continue
        key = c["id"]
        points = [samples[str(f)].get(key) for f in c["frames"]]
        if None in points:
            issues.append(
                issue("UNTESTED", "TRAVEL", key, "Missing joint measurement", object=obj.name)
            )
        elif max(points) - min(points) + 1e-5 < minimum:
            issues.append(
                issue(
                    "ERROR",
                    "TRAVEL",
                    key,
                    "Insufficient travel",
                    actual=max(points) - min(points),
                    required=minimum,
                    object=obj.name,
                )
            )
    return report(
        issues,
        base["assets"],
        samples=samples,
        frame=original,
        live=False,
        sampled_frames=tested,
        seconds=round(monotonic() - start, 4),
    )


def snap(obj):
    """Explicit, single-object rigid fit. Refuse ambiguous or driven transforms."""
    c = parse(obj[KEY])
    if "mount" not in c:
        raise ValueError("Object needs a mount")
    m = c["mount"]
    scene = bpy.context.scene
    records = scope(scene, [obj])
    hosts = [o for o, (hc, _) in records.items() if hc.get("id") == m["host"]]
    if len(hosts) != 1:
        raise ValueError("Expected one host")
    host = hosts[0]
    if (
        obj.library
        or obj.parent
        or obj.constraints
        or obj.animation_data
        or obj.mode != "OBJECT"
        or any(obj.lock_location)
        or any(obj.lock_rotation)
        or any(obj.lock_scale)
    ):
        raise ValueError(
            "Snap only a local, unlocked, unparented object without animation or constraints"
        )
    if host in obj.children_recursive:
        raise ValueError("Host depends on the moving object")
    before = run([obj])
    if any(
        i["code"]
        in {
            "INCOMPATIBLE",
            "MISSING_SOCKET",
            "DUPLICATE_ID",
            "CAPACITY",
            "CYCLE",
            "FRAME",
            "EXCLUDED",
            "SOCKET_BONE",
        }
        for i in before["issues"]
    ):
        raise ValueError("Resolve socket or dependency errors before snapping")
    s = next(s for s in records[host][0]["sockets"] if s["name"] == m["socket"])
    graph = bpy.context.evaluated_depsgraph_get()
    previous = obj.matrix_world.copy()
    _, _, goal, _ = joint(obj, host, m, s, graph, unit_size(scene))
    try:
        obj.matrix_world = goal
        bpy.context.view_layer.update()
        result = run([obj])
        if any(i["code"] == "ALIGNMENT" and i["asset"] == c["id"] for i in result["issues"]):
            raise ValueError("Could not realize the requested rigid transform")
        from .core import diff

        if any(i["level"] in ("ERROR", "UNTESTED") for i in diff(before, result)["added"]):
            raise ValueError("Snap would introduce errors or incomplete checks")
        return result
    except Exception:
        obj.matrix_world = previous
        bpy.context.view_layer.update()
        raise
