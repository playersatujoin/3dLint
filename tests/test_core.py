# SPDX-License-Identifier: GPL-3.0-or-later
import json
import unittest
from pathlib import Path

from asset_contracts.core import closure, diff, issue, links, parse, report


def spec(key="A", **kw):
    return {"version": 1, "id": key, "kind": "part", **kw}


class Contracts(unittest.TestCase):
    def test_roundtrip(self):
        c = spec(
            mount={"host": "B", "socket": "hat", "type": "head", "rotation": [1, 2, 3]},
            frames=[1, 50],
        )
        self.assertEqual(parse(json.dumps(c)), c)

    def test_invalid_data(self):
        for c in (
            None,
            [],
            {},
            spec(version=True),
            spec(profile="vehiclee"),
            spec(requires=["A"]),
            spec(uv="on"),
            spec(mount={"host": "A", "socket": "B", "type": "ball"}),
            spec(frames=[]),
            spec(frames=[True]),
            spec(sockets=[{"name": "x", "accepts": [], "type": "ball"}]),
            spec(relations=[None]),
            spec(relations=[{"target": "B", "rule": "clearance"}]),
            spec(max_bones=-1),
            spec(bones=["head"]),
            spec(relations=[{"target": "B", "rule": "touch", "distance": float("nan")}]),
            '{"id":"A","id":"B","version":1,"kind":"wall"}',
            spec(tollerance=3),
        ):
            with self.subTest(c=c), self.assertRaises(ValueError):
                parse(c)

    def test_dependency_closure(self):
        items = [
            spec(requires=["B"]),
            spec("B", assembly="g"),
            spec("C", assembly="g"),
            spec("D", rig="C"),
            spec("X"),
        ]
        self.assertEqual(closure(items, ["D"]), {"A", "B", "C", "D"})

    def test_diff(self):
        e = issue("ERROR", "GAP", "A", "gap", target="wall")
        a = report([e], ["A"])
        self.assertEqual(diff(a, report([], ["A"]))["resolved"], [e])
        self.assertFalse(diff(a, report([], ["B"]))["resolved"])
        self.assertFalse(diff(a, report([dict(e, message="changed value")], ["A"]))["added"])

    def test_blueprints(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "blueprints.json"
        data = [parse(c) for c in json.loads(path.read_text())]
        by_id = {c["id"]: c for c in data}
        self.assertEqual(len(data), len(by_id))
        for c in data:
            self.assertTrue(links(c) <= by_id.keys())
            if "mount" in c:
                m = c["mount"]
                s = next(s for s in by_id[m["host"]]["sockets"] if s["name"] == m["socket"])
                self.assertIn(c["kind"], s["accepts"])
                self.assertEqual(m["type"], s["type"])

    def test_untested_precedence(self):
        items = [issue(k, "TEST", "A", "") for k in ("WARNING", "UNTESTED", "ERROR")]
        self.assertEqual(
            [report(items[:i], ["A"])["status"] for i in range(4)],
            ["PASS", "WARNING", "UNTESTED", "ERROR"],
        )
