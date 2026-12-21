# SPDX-License-Identifier: GPL-3.0-or-later
"""Data-only contract format and diagnostics. Safe to import outside Blender."""

import json
import math
from collections import Counter, defaultdict

KEY = "asset_contract"
VERSION = "0.3.0"
LEVELS = ("ERROR", "UNTESTED", "WARNING", "INFO")
PROFILES = (
    "character",
    "equipment",
    "building",
    "furniture",
    "prop",
    "vehicle",
    "creature",
    "custom",
)
RULES = ("touch", "support", "avoid", "clearance", "inside", "allow")


def string(x):
    return isinstance(x, str) and bool(x.strip()) and len(x) <= 256


def number(x):
    return type(x) in (float, int) and abs(x) < 1e12 and math.isfinite(x)


def vector(x):
    return isinstance(x, list) and len(x) == 3 and all(number(n) for n in x)


def positive(x):
    return number(x) and x > 0


def integer(x):
    return type(x) is int and 0 < x <= 100000000


def strings(x):
    return isinstance(x, list) and all(string(s) for s in x) and len(x) == len(set(x))


def fields(obj, path, required, optional):
    if type(obj) is not dict:
        raise ValueError(f"{path} must be an object")
    for key in required:
        if key not in obj:
            raise ValueError(f"Missing {path}.{key}")
    for k, v in obj.items():
        validator = (required | optional).get(k)
        if not validator:
            raise ValueError(f"Unknown field {path}.{k}")
        if not validator(v):
            raise ValueError(f"Invalid {path}.{k}")


def unique_keys(items):
    result = {}
    for k, v in items:
        if k in result:
            raise ValueError(f"Duplicate field {k}")
        result[k] = v
    return result


def parse(data):
    """Reject typos, ambiguous defaults and invalid units before checking the scene."""
    if isinstance(data, str):
        if len(data) > 100000:
            raise ValueError("Contract exceeds 100000 characters")
        data = json.loads(data, object_pairs_hook=unique_keys)

    def is_list(x):
        return type(x) is list

    def is_bool(x):
        return type(x) is bool

    fields(
        data,
        "asset",
        {"version": lambda x: integer(x) and x == 1, "id": string, "kind": string},
        {
            "profile": lambda x: x in PROFILES,
            "purpose": string,
            "assembly": string,
            "requires": strings,
            "sockets": is_list,
            "mount": lambda x: type(x) is dict,
            "relations": is_list,
            "body": string,
            "rig": string,
            "bones": strings,
            "layer": lambda x: type(x) is int and 0 <= x <= 99,
            "closed": is_bool,
            "uv": is_bool,
            "material": is_bool,
            "unit_scale": is_bool,
            "max_triangles": integer,
            "max_materials": integer,
            "max_bones": integer,
            "max_texture_px": integer,
            "frames": is_list,
            "review": is_bool,
        },
    )
    if "frames" in data:
        frames = data["frames"]
        if (
            not 1 <= len(frames) <= 256
            or not all(type(n) is int and -1048574 <= n <= 1048574 for n in frames)
            or len(set(frames)) != len(frames)
        ):
            raise ValueError("Use 1 to 256 distinct integer frames in Blender's range")
    pose = {"at": vector, "rotation": vector}
    names = set()
    for s in data.get("sockets", []):
        fields(
            s,
            "socket",
            {"name": string, "type": string, "accepts": lambda x: strings(x) and x},
            pose
            | {
                "bone": string,
                "motion": lambda x: x in ("hinge", "rail"),
                "limits": lambda x: (
                    is_list(x)
                    and len(x) == 2
                    and all(number(v) for v in x)
                    and x[0] <= 0 <= x[1]
                    and x[0] < x[1]
                ),
                "capacity": integer,
                "required": is_bool,
                "layer": lambda x: type(x) is int and 0 <= x <= 99,
            },
        )
        if ("motion" in s) != ("limits" in s):
            raise ValueError("Moving sockets need motion and limits")
        if s.get("motion") == "hinge" and max(map(abs, s["limits"])) >= 180:
            raise ValueError("Hinge limits must lie strictly between -180 and 180 degrees")
        if s["name"] in names:
            raise ValueError("Repeated socket name")
        names.add(s["name"])
    if "mount" in data:
        fields(
            data["mount"],
            "mount",
            {"host": string, "socket": string, "type": string},
            pose
            | {
                "min_travel": positive,
                "tolerance": positive,
                "angle": lambda x: positive(x) and x <= 180,
            },
        )
        if "min_travel" in data["mount"] and len(data.get("frames", [])) < 2:
            raise ValueError("min_travel needs at least two sample frames")
    targets = set()
    for r in data.get("relations", []):
        if not isinstance(r, dict):
            raise ValueError("Expected an object in relations")
        fields(
            r,
            "relation",
            {"target": string, "rule": lambda x: x in RULES},
            {"distance": positive} if r.get("rule") in ("touch", "support", "clearance") else {},
        )
        if r["rule"] == "clearance" and "distance" not in r:
            raise ValueError("Clearance requires distance in meters")
        if r["target"] in targets:
            raise ValueError("Repeated relation target")
        targets.add(r["target"])
    if data["id"] in links(data):
        raise ValueError("Self references are invalid")
    if data.get("bones") and not data.get("rig"):
        raise ValueError("bones requires rig")
    return data


def links(c):
    out = set(c.get("requires", []))
    out.update(r["target"] for r in c.get("relations", []))
    if "mount" in c:
        out.add(c["mount"]["host"])
    if "rig" in c:
        out.add(c["rig"])
    return out


def closure(contracts, selected):
    """Expand both ways, including other occupants and assembly peers."""
    graph = defaultdict(set)
    groups = {}
    for c in contracts:
        i = c["id"]
        neighbors = links(c)
        if "assembly" in c:
            neighbors.add(groups.setdefault(c["assembly"], i))
        for j in neighbors:
            graph[i].add(j)
            graph[j].add(i)
    found, todo = set(selected), list(selected)
    while todo:
        for i in graph[todo.pop()] - found:
            found.add(i)
            todo.append(i)
    return found


def issue(level, code, asset, message, **details):
    return dict(level=level, code=code, asset=asset, message=message, **details)


def report(issues, assets, **meta):
    counts = Counter(d["level"] for d in issues)
    status = next((k for k in LEVELS[:-1] if counts[k]), "PASS")
    return dict(
        schema=1,
        version=VERSION,
        status=status,
        counts={k: counts[k] for k in LEVELS},
        assets=sorted(assets),
        issues=sorted(issues, key=lambda d: (LEVELS.index(d["level"]), d["asset"], d["code"])),
        **meta,
    )


def diff(before, after):
    """Compare issue identities, ignoring translated messages and floating point drift."""

    def index(r):
        return {
            tuple(i.get(k) for k in ("asset", "code", "target", "frame", "socket", "level")): i
            for i in r["issues"]
        }

    a, b = index(before), index(after)
    return {
        "added": [v for k, v in b.items() if k not in a],
        "resolved": [v for k, v in a.items() if k not in b and v["asset"] in after["assets"]],
        "out_of_scope": sorted(set(before["assets"]) - set(after["assets"])),
    }
