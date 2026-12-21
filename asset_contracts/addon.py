# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender UI and passive, debounced change listener."""

import json
import traceback
from time import monotonic

import bpy
from bpy.app.handlers import persistent

from . import define
from .core import KEY, issue, report
from .engine import run, snap

_last = None
_pending = set()
_known = {}
_scene = None
_due = 0.0
_busy = False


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
    if not _last and not _pending:
        return None
    return {**(_last or {}), "pending": sorted(_pending)}


def publish(value):
    global _last, _scene
    _last = value
    _scene = bpy.context.scene.as_pointer()
    redraw()
    return value


def validate(objects=None, *, motion=False, live=False):
    global _busy
    if _busy:
        raise RuntimeError("Validation already running")
    if objects is not None:
        objects = list(objects)
    _busy = True
    try:
        bpy.context.view_layer.update()
        value = run(objects, motion=motion, live=live)
        if objects is None:
            _pending.clear()
        else:
            _pending.difference_update(o.name for o in objects)
        return publish(value)
    finally:
        _busy = False


def inventory(scene):
    return {o.name: (o.session_uid, o.get(KEY)) for o in scene.objects if KEY in o}


@persistent
def reset(*_):
    global _last, _known, _scene
    _last = None
    _scene = None
    _known = {}
    _pending.clear()


@persistent
def on_change(scene, graph):
    global _known, _due, _scene, _last
    if _busy or scene != bpy.context.scene:
        return
    if _scene != scene.as_pointer():
        reset()
        _scene = scene.as_pointer()
    changed = set()
    data = set()
    materials = set()
    all_contracts = False
    for update in graph.updates:
        item = update.id.original
        if isinstance(item, bpy.types.Object) and (item.type == "MESH" or KEY in item):
            changed.add(item.name)
        elif isinstance(item, (bpy.types.Mesh, bpy.types.Armature)):
            data.add(item.session_uid)
        elif isinstance(item, bpy.types.Material):
            materials.add(item.session_uid)
        elif isinstance(item, (bpy.types.Image, bpy.types.NodeTree)):
            all_contracts = True
    current = inventory(scene)
    if current != _known:
        # Re-test old partners even if a contract was detached, changed ID or deleted.
        changed.update(current)
        changed.update(set(_known) - set(current))
        _known = current
    if all_contracts:
        changed.update(current)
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
        if not bpy.app.timers.is_registered(flush):
            bpy.app.timers.register(flush, first_interval=0.4)


def flush():
    if not _pending:
        return None
    if (
        _busy
        or monotonic() < _due
        or (bpy.context.screen and bpy.context.screen.is_animation_playing)
        or bpy.app.is_job_running("RENDER")
    ):
        return 0.25
    if _scene != bpy.context.scene.as_pointer():
        reset()
        return None
    scene = bpy.context.scene
    objects = [
        scene.objects[name]
        for name in sorted(_pending)
        if name in scene.objects
        and (scene.objects[name].type == "MESH" or KEY in scene.objects[name])
    ]
    _pending.clear()
    try:
        validate(objects, live=True)
    except Exception as exc:
        traceback.print_exc()
        publish(report([issue("UNTESTED", "LIVE_FAILED", "@scene", str(exc))], [], live=True))
    return 0.4 if _pending else None


class AC_OT_check(bpy.types.Operator):
    bl_idname = "asset_contracts.check"
    bl_label = "Validate Asset Contracts"
    bl_description = "Check selected objects plus dependencies or the current scene"
    scene_wide: bpy.props.BoolProperty(default=False)
    motion: bpy.props.BoolProperty(default=False)

    def execute(self, context):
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
    bl_label = "Select Issue"
    bl_options = {"UNDO"}
    object_name: bpy.props.StringProperty()
    detail: bpy.props.StringProperty()

    @classmethod
    def description(cls, context, properties):
        return properties.detail or "Select this object"

    def execute(self, context):
        o = context.view_layer.objects.get(self.object_name)
        if not o or context.mode != "OBJECT" or not o.visible_get() or o.hide_select:
            self.report({"WARNING"}, "Object is unavailable for selection")
            return {"CANCELLED"}
        for other in context.selected_objects:
            other.select_set(False)
        o.select_set(True)
        context.view_layer.objects.active = o
        self.report({"INFO"}, self.detail)
        return {"FINISHED"}


class AC_OT_copy(bpy.types.Operator):
    bl_idname = "asset_contracts.copy"
    bl_label = "Copy JSON Report"

    def execute(self, context):
        context.window_manager.clipboard = json.dumps(latest(), indent=2, ensure_ascii=False)
        return {"FINISHED"}


class AC_PT_main(bpy.types.Panel):
    bl_label = "Asset Contracts"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Contracts"

    def draw(self, context):
        ui = self.layout
        ui.label(text="Live checks enabled", icon="CHECKMARK")
        row = ui.row(align=True)
        row.operator("asset_contracts.check", text="Selection")
        row.operator("asset_contracts.check", text="Scene").scene_wide = True
        ui.operator("asset_contracts.check", text="Sample Motion · Selection").motion = True
        row = ui.row(align=True)
        row.operator("asset_contracts.start", text="Add Contract")
        row.operator("asset_contracts.snap", text="Snap to Socket")
        r = latest()
        if not r:
            ui.label(text="No report yet")
            return
        if r["pending"]:
            ui.label(text="Checks pending…", icon="TIME")
        if "status" not in r:
            return
        ui.separator()
        label = "Live" if r.get("live") else "Last run"
        ui.label(text=f"{label} · {r['status']} · {len(r['assets'])} assets")
        counts = r["counts"]
        ui.label(
            text=f"{counts['ERROR']} errors · {counts['UNTESTED']} untested · {counts['WARNING']} warnings"
        )
        ui.operator("asset_contracts.copy", icon="COPYDOWN")
        for i in r["issues"][:16]:
            box = ui.box()
            box.label(text=i["level"] + " · " + i["code"])
            name = i.get("object", i["asset"])
            op = box.operator("asset_contracts.select_issue", text=name, icon="RESTRICT_SELECT_OFF")
            op.object_name = name
            op.detail = (
                i["message"]
                + " "
                + str(
                    {
                        k: v
                        for k, v in i.items()
                        if k not in {"object", "asset", "level", "code", "message"}
                    }
                )
            )
            box.label(text=i["message"])
        if len(r["issues"]) > 16:
            ui.label(text="Copy JSON for all findings")


CLASSES = (AC_OT_check, AC_OT_start, AC_OT_snap, AC_OT_select, AC_OT_copy, AC_PT_main)
HANDLERS = (
    (bpy.app.handlers.depsgraph_update_post, on_change),
    (bpy.app.handlers.load_post, reset),
    (bpy.app.handlers.undo_post, reset),
    (bpy.app.handlers.redo_post, reset),
)


def register():
    if on_change in bpy.app.handlers.depsgraph_update_post:
        return
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    for handlers, fn in HANDLERS:
        handlers.append(fn)


def unregister():
    if bpy.app.timers.is_registered(flush):
        bpy.app.timers.unregister(flush)
    for handlers, fn in HANDLERS:
        if fn in handlers:
            handlers.remove(fn)
    for cls in reversed(CLASSES):
        if cls.is_registered:
            bpy.utils.unregister_class(cls)
    reset()
