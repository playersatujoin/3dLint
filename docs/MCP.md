# MCP and automation guide

The add-on works with any Blender integration that can execute Python in the current scene. It observes changes through Blender's dependency graph. It does not intercept an MCP transport or modify other add-ons.

## One-time setup

Most users should enable the release ZIP as described in [the README](../README.md). For a managed workstation, an alternative is to run the following once via Blender MCP in a normal interactive Blender session, using a trusted, reviewed checkout.

```python
import runpy

installer = runpy.run_path("/absolute/path/to/blender-asset-contracts/scripts/install_startup.py")
result = installer["install"]()
```

The installer copies the package and license to the current Blender version's user scripts/startup folder and registers it immediately. It refuses to overwrite an existing installation. No preference save is required. This copy stays independent of subsequent changes to the checkout. Choose only one installation method.

To remove a startup installation, quit Blender, remove only the installed `asset_contracts` directory from the returned startup location and restart. For a normal add-on, disable and remove the add-on through Preferences. Neither method strips contracts from .blend files. For updates, replace the previous installation and verify the new version. Factory startup, a new Blender version and other user profiles may need separate setup.

## First scan and live review

The interactive add-on automatically scans the scene on activation and after loading a file. Use `bpy.ops.asset_contracts.check(scene_wide=True)` to queue a new interactive scan. Poll `ac.latest()` across separate MCP calls. Allow Blender's main loop to run between calls. A nonempty `pending` or `progress` value means the last displayed results may be stale. After incremental updates, use `updated` to see the refreshed scope. Use a new full scan for coverage statistics.

For a synchronous whole-scene audit in a background copy, use the following.

```python
import asset_contracts as ac

ac.register()
audit = ac.validate()
crossings = [item for item in audit["issues"] if item["code"] == "INTERSECTION"]
result = {"coverage": audit["collision"], "groups": len(crossings), "first": crossings[:1]}
```

These checks work on meshes without metadata. `NO_CONTRACT` records missing behavioral specifications separately. For automated quality gates, distinguish inferred geometric warnings from explicit policy errors, incomplete checks and missing rules.

## Every modeling session

1. Confirm the active file, unsaved edits and object scope through the live bridge. Preserve the user's selection, view and timeline. Save a versioned backup before destructive work.
2. Identify the asset purpose, dimensions, allowed contacts, compatible sockets, performance budget and required motion tests. Read existing contracts. Preserve IDs and existing rules when editing.
3. Capture a baseline before a revision. Define or update contracts only on the intended objects. Use the same scope for the after report. Keep the original requirements when a test fails.
4. After each edit batch, update the view layer and call `validate` explicitly. Inspect all issue levels. Automatic checking is asynchronous and may cover a smaller or newer set.
5. Fix causes, repeat affected checks, run required movement samples and compare with the baseline. Record unresolved issues. Review renders and test interactions in Play where relevant.

### Load in a factory-startup background process

```python
import sys

sys.path.insert(0, "/absolute/path/to/blender-asset-contracts")
import asset_contracts as ac

ac.register()
```

Registering the same loaded module twice is safe. Avoid loading two installations. In a normal session with the add-on already enabled, just import it. The API runs on Blender's main thread.

### Example MCP Python payload

```python
import bpy
import asset_contracts as ac

objects = [bpy.context.active_object] if bpy.context.active_object else []
baseline = ac.validate(objects, motion=True)
# Perform the authorized revision here, or keep baseline in the MCP client.
bpy.context.view_layer.update()
after = ac.validate(objects, motion=True)
result = {
    "status": after["status"],
    "counts": after["counts"],
    "assets": after["assets"],
    "issues": after["issues"],
    "changes": ac.diff(baseline, after),
}
```

Keep both runs in the same motion mode when comparing a revision. Use a similarly scoped baseline with `motion=True` for animated assets. A caller can approve only reports with no errors, no untested checks, and documented decisions on warnings. Check that all intended IDs appear. An asset removed from the scope is listed separately in `out_of_scope`.

### Public Python API

| Call | Behavior |
| --- | --- |
| `ac.parse(value)` | Validate a dictionary or JSON string without touching Blender. Raises on malformed input. |
| `ac.define(obj, value)` | Validate then replace the object's complete contract. Tags the object for update. |
| `ac.validate([obj])` | Check the object and its connected dependencies, including automatic checks against nearby meshes. Use no argument for all tagged objects and meshes in the active scene. |
| `ac.validate([obj], motion=True)` | Also evaluate the union of specified frames. Restores frame and subframe in a finally block. Animation evaluation can run other Blender handlers. |
| `ac.latest()` | Return the most recent panel report with pending object names, or None before any activity. A pending-only result has no status. |
| `ac.diff(a, b)` | Compare finding identities by asset, code, target, frame, socket and level. Measurement changes alone need direct comparison. |
| `ac.snap(obj)` | Move one eligible object to its declared rest position and revalidate. Returns the report or raises. Use the UI operator for Blender's undo stack. |

Reports remain in memory. A client may store approved JSON locally for comparison. Object names and IDs can disclose project details. Review reports before publishing. No reports are sent over the network by this package.

## Troubleshooting

- **No automatic report** — Check that the add-on is registered once. Wait for edits to settle, stop playback and switch out of Edit Mode. Call `validate` in short-lived background processes.
- **Missing or ambiguous reference** — Verify unique contract IDs, especially after duplicating objects. Blender names and IDs are distinct.
- **Snap refused** — Review compatibility, host availability, animation, parents, locks, existing constraints and companion issues. Never remove a rig to force snapping. Align its controller instead.
- **Spatial check incomplete** — Split large assemblies, define relevant pairs or test separate simplified collision proxies. Do not change an expected contact to `allow` to suppress a failure.
