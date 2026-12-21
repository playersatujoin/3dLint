# 3dLint for Blender

[![Contract tests](https://github.com/playersatujoin/3dLint/actions/workflows/ci.yml/badge.svg)](https://github.com/playersatujoin/3dLint/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-GPL--3.0--or--later-blue)](LICENSE)

**Scan the scene for collisions without tagging a single mesh.** 3dLint inspects neighbors and disconnected parts inside large joined meshes, then puts the findings in Blender. Add explicit rules when you know how the parts should fit.

A roof can require a seat on a wall, a helmet can specify a head shape and an equipment layer, and a drawer can require 30 cm of unobstructed travel. 3dLint checks those expectations against Blender's evaluated scene and returns findings to artists and automation.

[Download the add-on](https://github.com/playersatujoin/3dLint/releases/latest) · [Contract reference](docs/CONTRACTS.md) · [MCP guide](docs/MCP.md) · [Roadmap](docs/ROADMAP.md)

**v0.3.0 is an early release, tested on Blender 5.3.0 with Linux.** It uses Python, Blender's built-in math utilities and bundled NumPy. There is no separate server, account, telemetry or network dependency. The type-safety analogy refers to explicit compatibility rules and diagnostics. Geometry and movement are checked at runtime.

### Upgrading from Asset Contracts

3dLint is the new name for this project. The Blender panel, on-screen summary, repository and release package now use **3dLint**. Disable the earlier add-on or remove its startup installation before enabling this version. Existing `asset_contract` properties and version 1 JSON remain readable. Python integrations should use `import lint3d as ac` and `bpy.ops.lint3d`. Python module identifiers must start with a letter or underscore.

## Try it in five minutes

1. Download `3dLint-0.3.0.zip` from the release. Choose the add-on ZIP from the release assets.
2. In Blender, open **Edit → Preferences → Add-ons → Install from Disk**. Select the ZIP and enable **3dLint**. Keep only one installation active.
3. In Object Mode, wait for the initial scene scan. The on-screen summary shows progress. Press **N → 3dLint** to review the results. **Scan All** starts a fresh scan.
4. Filter by **Between objects**, **Inside meshes**, or **Z-fighting risks**. Search for words from either object's name. **Select** selects the visible objects. **Locate** also centers the view on an approximate sample when the view is free. Repeat to cycle through examples. Leave camera view before locating.
5. Move an object and let the check finish. Live updates replace findings involving affected objects and keep unrelated findings. Use **All findings** to include hidden geometry and untagged notices. **Copy JSON Report** includes the entire current report, independent of the search.

The add-on never moves geometry or rewrites contracts during validation. **Add Contract** creates basic metadata on the active object. **Snap to Socket** makes an explicit one-time alignment. **Sample Motion · Selection** evaluates configured animation frames.

### Reading the results

- A **group** combines findings for one object or object pair and one diagnostic code. The number next to the code counts component pairs for spatial checks. A single visible defect can involve several trim pieces, shafts and bases.
- A crossing detected without a rule is a **warning**. Interlocking trim, bolts and framing can intentionally penetrate other parts. An explicit `avoid` relation makes detected violations errors.
- **Untagged** means checks for intended behavior such as socket alignment and travel have no specification. The automatic geometry pass still runs. **Incomplete** indicates other untested work.
- The default filter keeps render-hidden pairs and missing-contract notices out of the list. Inspect **Render-hidden pairs** when reviewing collision helpers. Select **Show Last Scene Scan** after checking a subset to restore the last full results.
- For an untagged test, overlap two cubes, then join them. The finding moves from **Between objects** to **Inside meshes**. A clean shared boundary should not count as a volume crossing.

### First example — a floating roof

Use an **empty disposable** scene with unit scale 1. Open [examples/roof.py](examples/roof.py) in Blender's Text Editor and run it once. It creates two test blocks and leaves your other objects alone. Select **AC Demo · Roof**, click **Selection**, then **Snap to Socket**.

| Check | Before snapping | After snapping |
| --- | --- | --- |
| Position relative to the wall socket | 12 mm high | Within 1 mm |
| Support contact | Missing | Present |
| Report on the two blocks | `ALIGNMENT` and `GAP` | `PASS` |

Move the wall sideways. Checking the wall also checks the roof because the roof references it. The relationship describes the fit. For continuous following, build the appropriate parent, bone binding or Blender constraint separately.

## How a contract works

An asset has a unique ID, a kind and optional rules. A **socket** is a local coordinate frame on a host, with a type and a list of accepted kinds. A **mount** describes where the guest connects. A **relation** explains how two surfaces should interact. Use stable IDs even if display names change.

For example, given two existing mesh objects with centered origins, a 2.5 m high wall and a 0.1 m thick roof, run the following in Blender's Python environment.

```python
import bpy
import lint3d as ac

wall = bpy.data.objects["Wall"]
roof = bpy.data.objects["Roof"]

ac.define(
    wall,
    {
        "version": 1,
        "id": "hall.wall",
        "kind": "wall",
        "profile": "building",
        "sockets": [
            {
                "name": "top",
                "type": "seat",
                "accepts": ["roof"],
                "at": [0, 0, 1.25],
                "required": True,
            }
        ],
    },
)
ac.define(
    roof,
    {
        "version": 1,
        "id": "hall.roof",
        "kind": "roof",
        "profile": "building",
        "mount": {
            "host": "hall.wall",
            "socket": "top",
            "type": "seat",
            "at": [0, 0, -0.05],
            "tolerance": 0.001,
        },
        "relations": [{"target": "hall.wall", "rule": "support", "distance": 0.001}],
    },
)

before = ac.validate([roof])
print(before["status"], before["issues"])
# Optional, explicit transform edit on this example's free-standing roof
after = ac.snap(roof)
print(ac.diff(before, after))
```

Lengths use meters and rotations use degrees. Local positions follow object scale. Run `ac.define` on new data or a merged copy of an existing contract. It replaces the full JSON value. Save the .blend normally to keep metadata.

## What v0.3 checks

| Area | Checks available now |
| --- | --- |
| Geometry | Empty faces, isolated or coincident vertices, duplicate triangles, short edges, open boundaries when requested, non-manifold edges, winding and signed volume |
| Relationships | Unique IDs, missing dependencies, mount cycles, allowed kinds, socket type, occupancy, body variants and equipment layer |
| Space | Surface crossings, coplanar overlap risk, contact, +Z support, minimum clearance, sampled containment and explicit exemptions |
| Motion | Rigid fit, local-Z hinges and rails, joint limits, minimum sampled travel, collision rules at chosen frames and frame restoration |
| Characters | Pose-bone sockets, active armature binding, required deform bones and groups with positive weights |
| Production | Optional unit scale, UV area, material assignment and caps on triangles, material slots, bones and image dimensions |
| Automation | Debounced change checks, dependency expansion, structured JSON, before/after comparisons and explicit snap with rollback on new blocking findings |

Find adaptable contracts for hair, a helmet, shirt, boot, earring, doorway and drawer in [examples/blueprints.json](examples/blueprints.json). These describe intended relationships. Substitute actual IDs, dimensions, bone names, limits and frames from your project.

## Read a report

| Status | Meaning |
| --- | --- |
| `ERROR` | At least one rule failed. Locate the asset and fix the cause. |
| `UNTESTED` | A check needs more data, a different scope, a motion run, human review or a smaller test case. |
| `WARNING` | A finding needs judgment. Coincident positions may be intentional seams. |
| `INFO` | Supplemental information, reserved for non-blocking diagnostics. |
| `PASS` | The rules evaluated in this scope passed. |

The worst status wins. Check the counts too. For example, an error can coexist with untested work. An empty selection cannot pass. A live result may be pending. Check progress before interpreting it. Use an explicit run to decide whether a revision is ready.

### Important limits

- Automatic checks cover evaluated mesh objects in the active view layer. Use `relations` or a shared `assembly` to declare intended behavior.
- Exact duplicate triangles are detected within a mesh. The automatic pass checks same-facing near-coplanar area overlap within and between meshes. A Z-fighting finding indicates geometric risk, independent of the camera or renderer.
- Complex surfaces, open shells, tiny features, very large coordinates and discrete sampling have limits. Use low-resolution helper meshes for dense assemblies. See [test boundaries](docs/CONTRACTS.md#limits).
- A support check tests geometric placement. A motion check examines specified poses. Review the actual design, render from several angles, and test gameplay, path clearance and interaction in the target engine.
- The add-on leaves saving and exporting available even when a check fails. A build process can enforce its own policy using [the MCP workflow](docs/MCP.md).

## Development

```sh
python3 -m unittest discover -s tests -v
python3 scripts/package.py
```

The first command runs portable schema, example and regression tests. The second builds a reproducible add-on ZIP in `dist/`. GitHub Actions runs the portable tests and verifies the ZIP. The Blender suite runs separately in a disposable background Blender via MCP as described in [CONTRIBUTING.md](CONTRIBUTING.md).

## Credits and license

Conceptual references include [fake-bpy-module](https://github.com/nutti/fake-bpy-module) for editor assistance, [Poly Haven HAT](https://github.com/Poly-Haven/HAT) for asset quality checks and [STUKACH](https://github.com/abyrvalg379/STUKACH) for interactive diagnostics. This implementation is independent and does not require those projects.

The source is available under [GNU GPL v3.0 or later](LICENSE). Contributions, reproducible bug reports and small test fixtures are welcome.
