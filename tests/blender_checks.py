# SPDX-License-Identifier: GPL-3.0-or-later
"""Use only in a disposable factory-startup Blender process through Blender MCP."""

import json
import sys
import unittest
from pathlib import Path

import bpy

if not bpy.app.background or bpy.data.filepath:
    raise RuntimeError("Run in a disposable background session only")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import asset_contracts as ac  # noqa: E402
from asset_contracts import addon  # noqa: E402
from examples.roof import block, demo  # noqa: E402


def define(o, key, **kw):
    ac.define(o, dict(version=1, id=key, kind="part", **kw))


def codes(r):
    json.dumps(r, allow_nan=False)
    return {d["code"] for d in r["issues"]}


class Checks(unittest.TestCase):
    def setUp(self):
        for obj in list(bpy.context.scene.objects):
            bpy.data.objects.remove(obj, do_unlink=True)
        bpy.context.scene.unit_settings.scale_length = 1
        bpy.context.scene.frame_set(1)
        addon.reset()

    def clean(self, r):
        self.assertEqual(r["status"], "PASS", str(r))

    def test_demo_and_snap(self):
        wall, roof = demo()
        a = ac.validate([wall])
        self.assertIn("ALIGNMENT", codes(a))
        self.assertIn("GAP", codes(a))
        self.assertEqual(len(a["assets"]), 2)
        self.clean(ac.snap(roof))
        self.assertAlmostEqual(roof.location.z, 2.55, 5)
        wall.location.x += 0.2
        self.assertIn("ALIGNMENT", codes(ac.validate([wall])))
        self.clean(ac.snap(roof))
        bpy.data.objects.remove(wall, do_unlink=True)
        self.assertIn("MISSING_HOST", codes(ac.validate([roof])))

    def test_geometry_and_budget(self):
        a = block("Block", (1, 1, 1), 0)
        self.assertIn("NO_CONTRACT", codes(ac.validate()))
        define(a, "a", uv=True, closed=True, max_triangles=1, material=True)
        r = ac.validate()
        self.assertEqual(codes(r), {"UV_MISSING", "MATERIAL_MISSING", "TRIANGLE_BUDGET"}, r)
        a.data.vertices[0].co = a.data.vertices[1].co
        a.data.update()
        self.assertIn("DUPLICATE_VERTEX", codes(ac.validate()))

    def test_open_mesh_and_overlap(self):
        for key in ("A", "B"):
            bpy.ops.mesh.primitive_plane_add(size=1)
            define(bpy.context.object, key, assembly="g", closed=(key == "A"))
        b = bpy.context.object
        r = ac.validate()
        self.assertEqual(codes(r), {"Z_FIGHTING", "BOUNDARY"}, r)
        b.location.x = 1
        self.assertNotIn("Z_FIGHTING", codes(ac.validate()))
        b.location.x = 0.2
        b.location.z = 0.00005
        self.assertIn("Z_FIGHTING", codes(ac.validate()))

    def test_volumes_and_rules(self):
        a = block("Part", (1, 1, 1), 0)
        b = block("Housing", (2, 2, 2), 0)
        define(b, "b")

        def test(rule, **kw):
            define(a, "a", relations=[dict(target="b", rule=rule, **kw)])
            return ac.validate([a])

        self.assertIn("INTERSECTION", codes(test("avoid")))
        self.clean(test("inside"))
        self.clean(test("allow"))
        a.location.z = 1.5
        self.clean(test("touch"))
        self.clean(test("support"))
        a.location.z = 1.6
        self.assertIn("CLEARANCE", codes(test("clearance", distance=0.15)))
        self.clean(test("clearance", distance=0.05))
        a.location.z = 1.3
        self.assertIn("INTERSECTION", codes(test("touch")))
        a.location.z = 4
        self.assertIn("GAP", codes(test("inside")))

    def test_motion_and_restore(self):
        a = block("Slider", (1, 1, 1), 0)
        b = block("Stop", (1, 1, 1), 2)
        define(a, "a", frames=[1, 10], assembly="track")
        define(b, "b", assembly="track")
        a.keyframe_insert(data_path="location", frame=1)
        a.location.z = 1.8
        a.keyframe_insert(data_path="location", frame=10)
        scene = bpy.context.scene
        scene.frame_set(2, subframe=0.25)
        self.assertIn("MOTION", codes(ac.validate([a])))
        r = ac.validate([a], motion=True)
        self.assertEqual(r["sampled_frames"], [1, 10])
        self.assertTrue(
            any(d["code"] == "INTERSECTION" and d.get("frame") == 10 for d in r["issues"]), r
        )
        self.assertEqual((scene.frame_current, scene.frame_subframe), (2, 0.25))

    def test_slot_capacity(self):
        wall, roof = demo()
        other = block("Another", (1, 1, 1), 5)
        c = ac.parse(roof[ac.KEY])
        ac.define(other, dict(c, id="another"))
        self.assertIn("CAPACITY", codes(ac.validate([wall])))
        with self.assertRaises(ValueError):
            ac.snap(roof)
        ac.define(other, dict(c, id="another", kind="wheel"))
        self.assertIn("INCOMPATIBLE", codes(ac.validate([wall])))
        ac.define(other, c)
        self.assertIn("DUPLICATE_ID", codes(ac.validate()))

    def test_legacy_and_live(self):
        a = block("Legacy", (1, 1, 1), 0)
        bpy.context.view_layer.update()
        self.assertIn(a.name, ac.latest()["pending"])
        addon._due = 0
        addon.flush()
        self.assertIn("NO_CONTRACT", codes(ac.latest()))
        define(a, "a", requires=["b"])
        bpy.context.view_layer.update()
        addon._due = 0
        addon.flush()
        self.assertIn("MISSING_DEPENDENCY", codes(ac.latest()))
        b = block("Added", (1, 1, 1), 2)
        define(b, "b")
        bpy.context.view_layer.update()
        addon._due = 0
        addon.flush()
        self.clean(ac.latest())
        bpy.data.objects.remove(b, do_unlink=True)
        bpy.context.view_layer.update()
        addon._due = 0
        addon.flush()
        self.assertIn("MISSING_DEPENDENCY", codes(ac.latest()))

    def moving_pair(self, mode, limit, required):
        host = bpy.data.objects.new("Frame", None)
        bpy.context.collection.objects.link(host)
        obj = block("Travel", (1, 1, 1), 0)
        define(
            host,
            "frame",
            sockets=[
                dict(name="joint", type="socket", accepts=["part"], motion=mode, limits=[0, limit])
            ],
        )
        define(
            obj,
            "moving",
            mount=dict(host="frame", socket="joint", type="socket", min_travel=required),
            frames=[1, 10],
        )
        return host, obj

    def test_hinge(self):
        from math import radians

        host, obj = self.moving_pair("hinge", 95, 90)
        self.assertIn("TRAVEL", codes(ac.validate([host], motion=True)))
        obj.keyframe_insert(data_path="rotation_euler", frame=1)
        obj.rotation_euler.z = radians(90)
        obj.keyframe_insert(data_path="rotation_euler", frame=10)
        self.clean(ac.validate([host], motion=True))
        obj.rotation_euler.z = radians(100)
        self.assertIn("JOINT_LIMIT", codes(ac.validate([obj])))

    def test_rail(self):
        host, obj = self.moving_pair("rail", 0.4, 0.3)
        obj.keyframe_insert(data_path="location", frame=1)
        obj.location.z = 0.35
        obj.keyframe_insert(data_path="location", frame=10)
        self.clean(ac.validate([host], motion=True))
        obj.location.x = 0.1
        self.assertIn("ALIGNMENT", codes(ac.validate([obj])))

    def test_rollback(self):
        wall, roof = demo()
        obstacle = block("Obstruction", (1, 1, 0.004), 2.502)
        define(obstacle, "obstacle", relations=[{"target": "ac-demo.roof", "rule": "avoid"}])
        before = roof.location.copy()
        with self.assertRaisesRegex(ValueError, "introduce errors"):
            ac.snap(roof)
        self.assertEqual(roof.location, before)

    def test_body_and_layer(self):
        host, gear = demo()
        hc = ac.parse(host[ac.KEY])
        gc = ac.parse(gear[ac.KEY])
        hc["sockets"][0]["layer"] = 4
        ac.define(host, dict(hc, body="v1"))
        ac.define(gear, dict(gc, body="v2", layer=4))
        self.assertIn("INCOMPATIBLE", codes(ac.validate([host])))
        ac.define(gear, dict(gc, body="v1", layer=2))
        self.assertIn("INCOMPATIBLE", codes(ac.validate([host])))
        ac.define(gear, dict(gc, body="v1", layer=4))
        self.clean(ac.snap(gear))

    def test_units_and_rotation(self):
        from math import radians

        bpy.context.scene.unit_settings.system = "METRIC"
        bpy.context.scene.unit_settings.scale_length = 0.01
        host = block("Socket", (1, 1, 1), 0)
        item = block("Mount", (1, 1, 1), 0)
        host.rotation_euler.z = radians(90)
        define(
            host, "a", sockets=[dict(name="joint", type="clip", accepts=["part"], at=[0.1, 0, 0])]
        )
        define(item, "b", mount=dict(host="a", socket="joint", type="clip", at=[0.01, 0, 0]))
        self.clean(ac.snap(item))
        self.assertAlmostEqual(item.location.y, 9.0, 4)

    def test_rig(self):
        bpy.ops.object.armature_add()
        rig = bpy.context.object
        bone = rig.data.bones[0].name
        define(rig, "arm", sockets=[dict(name="clip", bone=bone, type="asset", accepts=["part"])])
        clip = block("Probe", (1, 1, 1), 0)
        define(
            clip,
            "probe",
            mount=dict(host="arm", socket="clip", type="asset"),
            rig="arm",
            bones=[bone],
        )
        self.assertIn("RIG", codes(ac.validate([clip])))
        clip.modifiers.new("Binder", "ARMATURE").object = rig
        self.assertIn("BONE", codes(ac.validate([clip])))
        group = clip.vertex_groups.new(name=bone)
        self.assertIn("WEIGHTS", codes(ac.validate([clip])))
        group.add(list(range(8)), 1.0, "REPLACE")
        self.clean(ac.snap(clip))

    def test_untagged_and_nearby(self):
        a = block("Column", (0.55, 0.61, 2.5), 1.25)
        b = block("Arcade", (0.46, 0.43, 1.9), 1.45)
        b.location.x = 0.31
        b.rotation_euler.z = 0.15
        unrelated = block("Other", (1, 1, 1), 20)
        for selection in (None, [a], [b]):
            r = ac.validate(selection)
            hits = [i for i in r["issues"] if i["code"] == "INTERSECTION"]
            self.assertEqual(len(hits), 1, r)
            self.assertEqual({hits[0]["object"], hits[0]["target_object"]}, {a.name, b.name})
            self.assertTrue(hits[0]["examples"][0]["triangles"])
            self.assertEqual(hits[0]["count"], 1)
            self.assertTrue(hits[0]["automatic"])
        self.assertNotIn("INTERSECTION", codes(ac.validate([unrelated])))
        self.assertNotIn(ac.KEY, a)

    def test_inside_and_touch_untagged(self):
        block("Shell", (2, 2, 2), 0)
        b = block("Inner", (0.1, 0.1, 0.1), 0)
        self.assertIn("INTERSECTION", codes(ac.validate([b])))
        b.location.z = 1.05
        self.assertEqual(codes(ac.validate([b])), {"NO_CONTRACT"})
        b.location.z = 1.04
        self.assertIn("INTERSECTION", codes(ac.validate([b])))

    def test_tiled_large_mesh(self):
        import bmesh
        from mathutils import Matrix

        def joined(name, offset, delta):
            bm = bmesh.new()
            for i in range(450):
                x = offset + 3 * i
                if i == 449:
                    x -= delta
                bmesh.ops.create_cube(bm, size=1, matrix=Matrix.Translation((x, 0, 0)))
            mesh = bpy.data.meshes.new(name)
            bm.to_mesh(mesh)
            bm.free()
            ob = bpy.data.objects.new(name, mesh)
            bpy.context.collection.objects.link(ob)
            return ob

        a = joined("Arcade", 0, 2.6)
        b = joined("Canopy", 1.5, 3.5)
        r = ac.validate()
        self.assertGreater(len(a.data.loop_triangles) * len(b.data.loop_triangles), 25000000)
        self.assertEqual(r["collision"]["components"], 900)
        self.assertEqual(r["collision"]["incomplete"], 0, r)
        hits = [d for d in r["issues"] if d["code"] == "INTERSECTION"]
        self.assertEqual({d["internal"] for d in hits}, {True, False}, r)
        define(a, "a", assembly="set")
        define(b, "b", assembly="set")
        self.assertTrue(
            any(d["level"] == "ERROR" and not d.get("internal") for d in ac.validate()["issues"])
        )

    def test_overlay_automatic(self):
        for _ in range(2):
            bpy.ops.mesh.primitive_plane_add(size=1)
        b = bpy.context.object
        b.location.z = 0.00005
        self.assertIn("Z_FIGHTING", codes(ac.validate([b])))
        b.location.x = 1
        self.assertEqual(codes(ac.validate()), {"NO_CONTRACT"})

    def test_spatial_hierarchy(self):
        import numpy as np

        from asset_contracts.collision import Boxes
        from asset_contracts.spatial import Z_EPS

        random = np.random.default_rng(245)
        for n, m in [(1, 1), (17, 3), (13, 91), (37, 37), (4, 5), (31, 1)]:
            a = random.random((n, 3))
            b = random.random((m, 3))
            ta = Boxes(a, a + 0.2)
            for other, tb in ((b, Boxes(b, b + 0.2)), (a, ta)):
                pairs = {
                    (int(i), int(j)) if ta is not tb else tuple(sorted((i, j)))
                    for x, y in ta.overlaps(tb)
                    for i, j in zip(x, y, strict=True)
                }
                want = {
                    (i, j)
                    for i in range(n)
                    for j in range(len(other))
                    if (ta is not tb or i < j) and np.all(np.abs(a[i] - other[j]) <= 0.2 + Z_EPS)
                }
                self.assertEqual(pairs, want)

    def test_scan_all_invalidation_and_panel(self):
        a = block("North post", (1, 1, 1), 0)
        b = block("North wall", (1, 1, 1), 0.3)
        block("South post", (1, 1, 1), 10)
        block("South wall", (1, 1, 1), 10.3)
        bpy.context.view_layer.update()
        bpy.ops.asset_contracts.check(scene_wide=True)
        addon.flush()
        wm = bpy.context.window_manager
        wm.ac_filter = "BETWEEN"
        wm.ac_query = "North"
        indices = addon.filtered(wm, ac.latest())
        self.assertEqual(len(indices), 1)
        bpy.ops.asset_contracts.select_issue(row_index=indices[0])
        self.assertEqual(set(bpy.context.selected_objects), {a, b})
        a.location.x += 2.0
        bpy.context.view_layer.update()
        addon._due = 0
        addon.flush()
        after = ac.latest()
        self.assertEqual(len(after["assets"]), 4)
        self.assertEqual(addon.filtered(wm, after), [], after)
        wm.ac_query = "South"
        self.assertEqual(len(addon.filtered(wm, after)), 1)
        wm.ac_query = ""
        wm.ac_filter = "REVIEW"

    def test_unknown_and_empty(self):
        self.assertIn("EMPTY_SCOPE", codes(ac.validate()))
        a = block("Invalid", (1, 1, 1), 0)
        a[ac.KEY] = '{"version": 9}'
        self.assertEqual(codes(ac.validate()), {"INVALID_CONTRACT"})


ac.register()
ac.register()
try:
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stdout).run(
        unittest.defaultTestLoader.loadTestsFromTestCase(Checks)
    )
    print(
        "RESULT",
        json.dumps(
            {
                "ran": result.testsRun,
                "success": result.wasSuccessful(),
                "blender": bpy.app.version_string,
            }
        ),
    )
    if not result.wasSuccessful():
        raise AssertionError("Integration checks failed")
finally:
    ac.unregister()
    assert addon.on_change not in bpy.app.handlers.depsgraph_update_post
