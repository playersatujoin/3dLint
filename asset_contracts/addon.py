# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender UI and passive, debounced change listener."""

import json
import traceback
from time import monotonic

import bpy
from bpy.app.handlers import persistent

from . import define
from .core import KEY, issue, report
from .engine import run, snap, unit_size, validate_steps

_last = None
_whole = None
_pending = set()
_known = {}
_scene = None
_due = 0.0
_busy = False
_job = None
_progress = None
_full = False
_running = set()
_marker = None
_PAGE_SIZE = 5


def redraw():
    wm = bpy.context.window_manager
    if wm:
        for win in wm.windows:
            for area in win.screen.areas:
                if area.type == "VIEW_3D":
                    area.tag_redraw()


def latest():
    if _scene != bpy.context.scene.as_pointer():
        return None
    if not _last and not _pending and not _full and not _job:
        return None
    return {
        **(_last or {}),
        "pending": sorted(_pending | _running),
        "progress": _progress,
        "full_scan": _full,
    }


def publish(value):
    global _last, _scene, _marker
    _marker = None
    _last = value
    value["untagged"] = sum(d["code"] == "NO_CONTRACT" for d in value["issues"])
    _scene = bpy.context.scene.as_pointer()
    redraw()
    return value


def remember(value):
    global _whole
    _whole = value
    return publish(value)


def merge(previous, partial):
    """Replace every finding touching a rechecked asset, including reversed pairs."""
    touched = set(partial["assets"])
    kept = [
        i
        for i in previous["issues"]
        if i["asset"] not in touched and i.get("target") not in touched
    ]
    return report(
        kept + partial["issues"],
        set(previous["assets"]) | touched,
        frame=partial["frame"],
        live=True,
        updated=sorted(touched),
        seconds=partial["seconds"],
    )


def cancel():
    global _job, _progress, _full
    _job = None
    _progress = None
    _full = False
    _running.clear()


def validate(objects=None, *, motion=False, live=False):
    global _busy, _known
    if _busy:
        raise RuntimeError("Validation already running")
    if objects is not None:
        objects = list(objects)
    _busy = True
    try:
        bpy.context.view_layer.update()
        value = run(objects, motion=motion, live=live)
        if objects is None:
            _known = inventory(bpy.context.scene)
            _pending.clear()
            cancel()
            if not motion:
                return remember(value)
        return publish(value)
    finally:
        _busy = False


def inventory(scene):
    return {
        o.name: (o.session_uid, o.get(KEY)) for o in scene.objects if KEY in o or o.type == "MESH"
    }


def schedule(delay=0.4):
    if not bpy.app.timers.is_registered(flush):
        bpy.app.timers.register(flush, first_interval=delay)


def request_all():
    global _full, _due, _progress, _known, _scene
    cancel()
    _pending.clear()
    _full = True
    _scene = bpy.context.scene.as_pointer()
    _known = inventory(bpy.context.scene)
    _due = monotonic()
    _progress = ("Preparing", 0, 1)
    schedule(0.02)
    redraw()


@persistent
def reset(*_):
    global _last, _whole, _known, _scene, _marker
    cancel()
    _last = _whole = _scene = _marker = None
    _known = {}
    _pending.clear()


def initial():
    if bpy.context.scene and not _job and not _whole:
        request_all()
    return None


@persistent
def restart(*_):
    reset()
    if not bpy.app.background and not bpy.app.timers.is_registered(initial):
        bpy.app.timers.register(initial, first_interval=0.8)


@persistent
def on_change(scene, graph):
    global _known, _due, _scene
    if _busy or scene != bpy.context.scene:
        return
    if _scene != scene.as_pointer():
        reset()
        _scene = scene.as_pointer()
        if not bpy.app.background:
            request_all()
            return
    current = inventory(scene)
    if current != _known and (_whole or _job or _full):
        # Object identity, dependencies or scene membership changed.
        request_all()
        _due = monotonic() + 0.35
        return
    changed = set()
    data = set()
    materials = set()
    for update in graph.updates:
        item = update.id.original
        if isinstance(item, bpy.types.Object) and (item.type == "MESH" or KEY in item):
            if (
                update.is_updated_geometry
                or update.is_updated_transform
                or update.is_updated_shading
            ):
                changed.add(item.name)
        elif isinstance(item, (bpy.types.Mesh, bpy.types.Armature)):
            data.add(item.session_uid)
        elif isinstance(item, bpy.types.Material):
            materials.add(item.session_uid)
        elif isinstance(item, (bpy.types.Image, bpy.types.NodeTree)):
            changed.update(k for k, (_, raw) in current.items() if raw is not None)
    if current != _known:
        changed.update(current.keys() ^ _known.keys())
        changed.update(k for k, v in current.items() if v != _known.get(k) or v[1] is not None)
        _known = current
    if data or materials:
        for o in scene.objects:
            if o.type in ("ARMATURE", "MESH") and (
                o.data.session_uid in data
                or (
                    materials
                    and any(
                        s.material and s.material.session_uid in materials for s in o.material_slots
                    )
                )
            ):
                changed.add(o.name)
    if changed:
        _pending.update(changed)
        _due = monotonic() + 0.35
        schedule()


def flush():
    global _busy, _job, _progress
    if not _pending and not _full and not _job:
        return None
    if (
        _busy
        or monotonic() < _due
        or (bpy.context.screen and bpy.context.screen.is_animation_playing)
        or bpy.app.is_job_running("RENDER")
        or bpy.context.mode != "OBJECT"
    ):
        return 0.25
    if _scene != bpy.context.scene.as_pointer():
        restart()
        return None
    scene = bpy.context.scene
    _busy = True
    try:
        if _job is None:
            bpy.context.view_layer.update()
            _running.update(_pending)
            _pending.clear()
            objects = None if _full else [scene.objects[k] for k in _running if k in scene.objects]
            _job = validate_steps(objects, live=True)
        stop = monotonic() + 0.04
        while True:
            _progress = next(_job)
            if not bpy.app.background and monotonic() >= stop:
                redraw()
                return 0.02
    except StopIteration as done:
        value = done.value
        full = _full
        cancel()
        if full:
            remember(value)
        elif _whole:
            remember(merge(_whole, value))
        else:
            publish(value)
    except Exception as exc:
        traceback.print_exc()
        cancel()
        publish(report([issue("UNTESTED", "LIVE_FAILED", "@scene", str(exc))], [], live=True))
    finally:
        _busy = False
    return 0.4 if _pending else None


class AC_OT_check(bpy.types.Operator):
    bl_idname = "asset_contracts.check"
    bl_label = "Validate Asset Contracts"
    bl_description = "Check selected objects plus dependencies or the current scene"
    scene_wide: bpy.props.BoolProperty(default=False)
    motion: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        if self.scene_wide and not self.motion:
            request_all()
            return {"FINISHED"}
        try:
            r = validate(None if self.scene_wide else context.selected_objects, motion=self.motion)
            self.report({"INFO"}, f"{r['status']} · {len(r['assets'])} assets")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class AC_OT_start(bpy.types.Operator):
    bl_idname = "asset_contracts.start"
    bl_label = "Add Basic Contract"
    bl_options = {"REGISTER", "UNDO"}
    bl_description = "Add a minimal editable contract to the active object"

    @classmethod
    def poll(cls, context):
        o = context.active_object
        return (
            o is not None
            and KEY not in o
            and not o.library
            and o.type in ("MESH", "ARMATURE", "EMPTY")
        )

    def execute(self, context):
        o = context.active_object
        define(o, {"id": o.name, "kind": o.type.lower(), "profile": "custom", "version": 1})
        return {"FINISHED"}


class AC_OT_snap(bpy.types.Operator):
    bl_idname = "asset_contracts.snap"
    bl_label = "Snap to Socket"
    bl_description = "Align active object to its declared host once, retaining its scale"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.active_object is not None and KEY in context.active_object

    def execute(self, context):
        try:
            publish(snap(context.active_object))
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        return {"FINISHED"}


class AC_OT_select(bpy.types.Operator):
    bl_idname = "asset_contracts.select_issue"
    bl_label = "Select Finding"
    bl_description = "Select the affected objects. Repeat to step through sample locations"
    row_index: bpy.props.IntProperty()
    zoom: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        global _marker
        if not _last or self.row_index >= len(_last["issues"]):
            return {"CANCELLED"}
        item = _last["issues"][self.row_index]
        names = [item.get("object"), item.get("target_object")]
        objects = [context.view_layer.objects.get(n) for n in names if n]
        available = [o for o in objects if o and o.visible_get() and not o.hide_select]
        if not available or context.mode != "OBJECT":
            self.report({"WARNING"}, "Select in Object Mode with the affected objects visible")
            return {"CANCELLED"}
        for o in context.selected_objects:
            o.select_set(False)
        for o in available:
            o.select_set(True)
        context.view_layer.objects.active = available[0]
        examples = item.get("examples", [])
        if examples:
            pos = (
                (_marker[1] + 1) % len(examples) if _marker and _marker[0] == self.row_index else 0
            )
            _marker = (self.row_index, pos)
            if self.zoom and context.space_data and context.space_data.type == "VIEW_3D":
                from mathutils import Vector

                rv = context.space_data.region_3d
                if rv.view_perspective != "CAMERA" and not getattr(rv, "lock_rotation", False):
                    rv.view_location = Vector(examples[pos]["near_m"]) / unit_size(context.scene)
                    rv.view_distance = 2.5 / unit_size(context.scene)
            self.report({"INFO"}, f"{item['message']} · sample {pos + 1} of {len(examples)}")
        else:
            _marker = None
            self.report({"INFO"}, item["message"])
        redraw()
        return {"FINISHED"}


class AC_OT_page(bpy.types.Operator):
    bl_idname = "asset_contracts.page"
    bl_label = "Change Page"
    number: bpy.props.IntProperty(min=0)

    def execute(self, context):
        context.window_manager.ac_page = self.number
        return {"FINISHED"}


class AC_OT_whole(bpy.types.Operator):
    bl_idname = "asset_contracts.whole"
    bl_label = "Show Last Scene Scan"

    def execute(self, context):
        if _whole:
            publish(_whole)
        return {"FINISHED"}


class AC_OT_copy(bpy.types.Operator):
    bl_idname = "asset_contracts.copy"
    bl_label = "Copy JSON Report"

    def execute(self, context):
        context.window_manager.clipboard = json.dumps(latest(), indent=2, ensure_ascii=False)
        return {"FINISHED"}


def first_page(self, context):
    self.ac_page = 0


def category(d):
    if d["code"] == "NO_CONTRACT":
        return "MISSING"
    if d.get("render_hidden"):
        return "HIDDEN"
    if d["code"] == "INTERSECTION":
        return "INTERNAL" if d.get("internal") else "BETWEEN"
    if d["code"] == "Z_FIGHTING":
        return "OVERLAY"
    return "OTHER"


def filtered(wm, r):
    query = wm.ac_query.casefold().split()
    result = []
    for idx, item in enumerate(r["issues"]):
        cat = category(item)
        if wm.ac_filter == "REVIEW":
            if cat in {"MISSING", "HIDDEN"}:
                continue
        elif wm.ac_filter not in {"ALL", item["level"], cat}:
            continue
        if query:
            text = " ".join(
                str(item.get(k, ""))
                for k in ("object", "asset", "target_object", "target", "code", "message")
            ).casefold()
            if not all(word in text for word in query):
                continue
        result.append(idx)

    def rank(n):
        item = r["issues"][n]
        return (
            item["level"] != "ERROR",
            category(item) != "BETWEEN",
            item.get("internal", False),
            -item.get("count", 0),
        )

    return sorted(result, key=rank)


class AC_PT_main(bpy.types.Panel):
    bl_label = "Asset Contracts"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Contracts"

    def draw(self, context):
        ui = self.layout
        wm = context.window_manager
        row = ui.row(align=True)
        row.operator(
            "asset_contracts.check", text="Scan All", icon="FILE_REFRESH"
        ).scene_wide = True
        row.operator("asset_contracts.check", text="Selection")
        ui.prop(wm, "ac_hud", text="Show results in 3D View")
        if _progress:
            phase, n, total = _progress
            ui.progress(factor=n / max(total, 1), text=f"{phase}   {n} / {total}")
        elif _pending:
            ui.label(text="Update pending · Object Mode", icon="TIME")
        if _last and _scene == context.scene.as_pointer():
            r = _last
            counts = r["counts"]
            label = "Scene" if r is _whole else "Last check"
            if _progress or _pending:
                label = "Previous"
            ui.label(text=f"{label} · {len(r['assets'])} assets")
            ui.label(text=f"{counts['ERROR']} errors   {counts['WARNING']} warnings")
            missing = sum(d["code"] == "NO_CONTRACT" for d in r["issues"])
            ui.label(text=f"{counts['UNTESTED'] - missing} incomplete   {missing} untagged")
            if _whole and _whole is not r:
                ui.operator("asset_contracts.whole")
            ui.prop(wm, "ac_filter", text="")
            ui.prop(wm, "ac_query", text="", icon="VIEWZOOM")
            indices = filtered(wm, r)
            pages = max(1, (len(indices) + _PAGE_SIZE - 1) // _PAGE_SIZE)
            page = min(wm.ac_page, pages - 1)
            row = ui.row(align=True)
            row.operator("asset_contracts.page", text="", icon="TRIA_LEFT").number = (
                page - 1
            ) % pages
            row.label(text=f"{len(indices)} groups · {page + 1}/{pages}")
            row.operator("asset_contracts.page", text="", icon="TRIA_RIGHT").number = (
                page + 1
            ) % pages
            for n in indices[page * _PAGE_SIZE : (page + 1) * _PAGE_SIZE]:
                d = r["issues"][n]
                box = ui.box()
                row = box.row(align=True)
                row.alert = d["level"] == "ERROR"
                title = d["code"].replace("_", " ").title()
                if d.get("internal"):
                    title = "Internal · " + title
                if "count" in d:
                    title += f" × {d['count']}"
                row.label(text=title, icon="ERROR" if d["level"] == "ERROR" else "INFO")
                box.label(text=d.get("object", d["asset"]))
                if d.get("target") and not d.get("internal"):
                    box.label(text=d.get("target_object", d["target"]), icon="LINKED")
                if not d.get("examples"):
                    box.label(text=d["message"])
                if "frame" in d:
                    box.label(text=f"Frame {d['frame']}")
                row = box.row(align=True)
                op = row.operator(
                    "asset_contracts.select_issue", text="Select", icon="RESTRICT_SELECT_OFF"
                )
                op.row_index = n
                if d.get("examples"):
                    op = row.operator(
                        "asset_contracts.select_issue", text="Locate", icon="VIEWZOOM"
                    )
                    op.row_index = n
                    op.zoom = True
            ui.operator("asset_contracts.copy", icon="COPYDOWN")
        ui.separator()
        ui.operator("asset_contracts.check", text="Sample Motion · Selection").motion = True
        row = ui.row(align=True)
        row.operator("asset_contracts.start", text="Add Contract")
        row.operator("asset_contracts.snap", text="Snap to Socket")


def draw_summary():
    """Small local HUD. Never move a view or change a selection during a scan."""
    import blf
    import gpu
    from bpy_extras.view3d_utils import location_3d_to_region_2d
    from gpu_extras.batch import batch_for_shader
    from mathutils import Vector

    ctx = bpy.context
    if not ctx.window_manager.ac_hud or not ctx.region_data or _scene != ctx.scene.as_pointer():
        return
    lines = []
    if _progress:
        stage, n, total = _progress
        lines = [
            f"Asset Contracts   /   {stage}",
            f"{n} of {total}   ·   {round(100 * n / max(1, total))}%",
        ]
    elif _last:
        c = _last["counts"]
        pending = " · updating" if _pending else ""
        lines = [
            f"Asset Contracts   /   {len(_last['assets'])} assets{pending}",
            f"{c['ERROR']} errors    {c['WARNING']} warnings",
            f"{c['UNTESTED'] - _last['untagged']} incomplete    {_last['untagged']} untagged",
            "N  /  Contracts   ·   Review findings",
        ]
        if _marker:
            item = _last["issues"][_marker[0]]
            samples = item["examples"]
            loc = Vector(samples[_marker[1]]["near_m"]) / unit_size(ctx.scene)
            pixel = location_3d_to_region_2d(ctx.region, ctx.region_data, loc)
            lines[-1] = f"{item['code']}   ·   {_marker[1] + 1} / {len(samples)}"
            if pixel:
                blf.size(0, 23)
                blf.color(0, 1, 0.22, 0.06, 1)
                blf.position(0, pixel.x - 9, pixel.y - 8, 0)
                blf.draw(0, "⊕")
    if not lines:
        return
    scale = ctx.preferences.system.ui_scale
    blf.size(0, max(11, round(12 * scale)))
    step = 19 * scale
    w = max(blf.dimensions(0, line)[0] for line in lines) + 26 * scale
    x = 18 * scale
    y = 44 * scale
    top = y + step * len(lines) + 12 * scale
    shader = gpu.shader.from_builtin("UNIFORM_COLOR")
    batch = batch_for_shader(
        shader,
        "TRIS",
        {"pos": [(x, y), (x + w, y), (x + w, top), (x, top)]},
        indices=((0, 1, 2), (0, 2, 3)),
    )
    old = gpu.state.blend_get()
    try:
        gpu.state.blend_set("ALPHA")
        shader.bind()
        shader.uniform_float("color", (0.018, 0.022, 0.032, 0.88))
        batch.draw(shader)
    finally:
        gpu.state.blend_set(old)
    for i, line in enumerate(lines):
        blf.position(0, x + 12 * scale, top - (i + 1) * step - 2 * scale, 0)
        blf.color(0, *((0.36, 0.86, 0.97, 1) if i == 0 else (0.98, 0.98, 0.98, 1)))
        blf.draw(0, line)


_DRAW = None
FILTERS = [
    ("REVIEW", "Review visible assets", "Excludes untagged notices and render-hidden pairs"),
    ("BETWEEN", "Between objects", "Spatial crossings"),
    ("INTERNAL", "Inside meshes", "Internal crossings"),
    ("OVERLAY", "Z-fighting risks", "Coplanar overlap"),
    ("ERROR", "Errors", "Failed rules"),
    ("UNTESTED", "Untested", "Missing or incomplete checks"),
    ("HIDDEN", "Render-hidden pairs", "Includes hidden proxies"),
    ("MISSING", "Untagged meshes", "Basic automatic checks only"),
    ("ALL", "All findings", "Complete report"),
]


CLASSES = (
    AC_OT_check,
    AC_OT_start,
    AC_OT_snap,
    AC_OT_select,
    AC_OT_page,
    AC_OT_whole,
    AC_OT_copy,
    AC_PT_main,
)
HANDLERS = (
    (bpy.app.handlers.depsgraph_update_post, on_change),
    (bpy.app.handlers.load_post, restart),
    (bpy.app.handlers.undo_post, restart),
    (bpy.app.handlers.redo_post, restart),
)


def register():
    global _DRAW
    if on_change in bpy.app.handlers.depsgraph_update_post:
        return
    wm = bpy.types.WindowManager
    wm.ac_hud = bpy.props.BoolProperty(default=True, options={"SKIP_SAVE"})
    wm.ac_filter = bpy.props.EnumProperty(
        items=FILTERS, default="REVIEW", update=first_page, options={"SKIP_SAVE"}
    )
    wm.ac_query = bpy.props.StringProperty(default="", update=first_page, options={"SKIP_SAVE"})
    wm.ac_page = bpy.props.IntProperty(default=0, min=0, options={"SKIP_SAVE"})
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for handlers, fn in HANDLERS:
        handlers.append(fn)
    if not bpy.app.background:
        if not bpy.app.timers.is_registered(initial):
            bpy.app.timers.register(initial, first_interval=0.8)
        _DRAW = bpy.types.SpaceView3D.draw_handler_add(draw_summary, (), "WINDOW", "POST_PIXEL")


def unregister():
    global _DRAW
    if _DRAW is not None:
        bpy.types.SpaceView3D.draw_handler_remove(_DRAW, "WINDOW")
        _DRAW = None
    for k in ("ac_hud", "ac_query", "ac_page", "ac_filter"):
        if hasattr(bpy.types.WindowManager, k):
            delattr(bpy.types.WindowManager, k)
    if bpy.app.timers.is_registered(initial):
        bpy.app.timers.unregister(initial)
    if bpy.app.timers.is_registered(flush):
        bpy.app.timers.unregister(flush)
    for handlers, fn in HANDLERS:
        if fn in handlers:
            handlers.remove(fn)
    for cls in reversed(CLASSES):
        if cls.is_registered:
            bpy.utils.unregister_class(cls)
    reset()
