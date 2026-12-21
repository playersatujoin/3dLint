# Version 1 contract reference

A contract is one JSON object in the Blender object custom property `asset_contract`. Contracts are data only. No user expressions are evaluated. Use `ac.parse` for input validation and `ac.define` to assign a complete contract. Unknown fields, duplicate JSON keys, non-finite numbers, duplicate socket names and self-references are rejected.

## Identity and scope

| Field | Type | Meaning |
| --- | --- | --- |
| `version` | integer, required | Must equal 1. This is the data format version. |
| `id` | string, required | Stable identifier unique in the active scene. Use project names such as `house01.door02`. Avoid the `@` prefix used for unnamed contracts. |
| `kind` | string, required | Project-defined part type, matched exactly by a socket's `accepts` list. |
| `profile` | enum | `character`, `equipment`, `building`, `furniture`, `prop`, `vehicle`, `creature` or `custom`. Organizational metadata in v0.1. |
| `purpose` | string | Short description of intended use. |
| `requires` | array of unique strings | IDs that must be present. |
| `assembly` | string | All meshes sharing this value receive pairwise `avoid` checks unless a relation overrides the pair. |
| `body` | string | A host's body tag must match its mounted guest's tag when the host specifies one. |
| `layer` | integer 0–99 | Equipment tag checked against the receiving socket's optional layer. |
| `sockets` | array | Receiving frames on the host. |
| `mount` | object | One outgoing attachment per guest. |
| `relations` | array | Surface requirements described below. |

All strings must be nonblank and at most 256 characters. JSON inputs are limited to 100,000 characters. Keep IDs stable when changing display names. When duplicating a module, assign fresh IDs and update internal references.

Selection checks follow references in both directions, including rig bindings and assembly peers. This covers siblings competing for a socket. A host's removal can therefore invalidate the guest. Missing or ambiguous IDs fail. Unrelated objects are outside selection scope. Excluded objects may require enabling their collection for evaluation.

## Local frames

`at` is a three-number local position in meters. `rotation` is an XYZ Euler rotation in degrees. Both default to [0, 0, 0]. The scene length scale converts Blender units to meters. With no unit system, one Blender unit is treated as one meter. The host's transform and scale apply to its local offset, as do the guest's to its mount. The frames align when their origins and axes agree. Model opposing physical faces with the proper local rotation offset.

### Socket fields

| Field | Meaning |
| --- | --- |
| `name`, `type`, `accepts` | Required local name, exact type token and nonempty array of accepted guest kinds. |
| `at`, `rotation` | Optional local frame. |
| `bone` | Optional pose-bone name on an armature. The local frame is relative to that pose bone. |
| `capacity`, `required` | Maximum compatible guests, default 1. Set required to true for a minimum of one. |
| `layer` | Optional exact guest layer. |
| `motion`, `limits` | Provide both for moving sockets. Omit both for a fixed socket. |

A `hinge` rotates around the socket's local +Z axis. Limits are signed degrees strictly between -180 and +180. A `rail` moves along the same axis, with limits in meters. The ordered [minimum, maximum] interval must include zero, the rest position. A moving socket permits only its declared freedom. Set both local rotations appropriately to orient a slide along another axis.

### Mount fields

| Field | Meaning |
| --- | --- |
| `host`, `socket`, `type` | Required host contract ID, socket name and matching type. |
| `at`, `rotation` | The connection frame in guest space. |
| `tolerance` | Positive position tolerance in meters, default 0.001. |
| `angle` | Positive angular tolerance up to 180 degrees, default 0.5. |
| `min_travel` | Minimum sampled range, in degrees for a hinge and meters for a rail. Requires at least two guest frames. |

A snap moves an eligible, local, unparented, unanimated guest to the rest frame. It preserves scale, checks its declared dependencies and attempts to restore the original transform if alignment fails or a new error or untested finding appears. Resolve locked transforms, constraints, mirrored or sheared frames and ambiguous attachments first. Only declared relationships can protect other assets. Inspect children and undeclared neighbors separately. Snapping creates no parent, physics joint or animation.

## Spatial policy

Each relation requires one `target` ID and one `rule`. Declare a pair only once, on the subject. Explicit relations override the default assembly check. A mount alone describes alignment and does not imply a surface test.

| Rule | Contract |
| --- | --- |
| `avoid` | Reject detected penetration or positive-area near-coplanar overlap. A shared edge alone is acceptable. |
| `touch` | Require contact within `distance` and reject detected penetration. Intended flush seats are allowed. |
| `support` | Apply touch and require the subject's world-space base near the target's top on +Z. Use for a horizontal seat. |
| `clearance` | Require at least the specified positive surface distance and reject detected penetration. |
| `inside` | Check sampled subject points against a closed target and test surface crossings. Boundary points are allowed. |
| `allow` | Explicitly skip spatial checks for the pair. The target must still exist. |

`distance` is a positive value in meters. It defaults to 0.001 for touch and support, is mandatory for clearance and is invalid for the other rules.

For a desk, test a drawer against an interior clearance volume using `inside` only when the whole drawer must stay there. For normal opening, test the moving body against solid side panels and use a rail to constrain travel. For a slanted roof, combine a socket with a `touch` relation on the actual bearing surface.

## Mesh, rig and production checks

- Basic evaluation inspects mesh objects after active viewport modifiers. It looks for loose topology, inconsistent shared-edge winding, exact duplicate positions or triangle corners, short edges and degenerate triangles. Indices refer to evaluated geometry. An original editable mesh may have different indices.
- `closed: true` treats boundary edges as errors. Leave it off for deliberately open surfaces. A negative total signed volume is a warning to check orientation.
- `unit_scale: true` checks world scale against (1, 1, 1). It does not change the object's transform.
- `uv: true` requires an active UV layer with finite, nonzero triangle areas. It does not measure island overlap, padding or density.
- `material: true` requires used face material slots to resolve to materials.
- `max_triangles`, `max_materials`, `max_texture_px` and `max_bones` are positive integer budgets. The latter applies to armatures. Image limits apply to the longest side of top-level Image Texture nodes. Nested groups request further checking.
- `rig` names a required armature ID on a mesh. An enabled viewport Armature modifier must reference it. `bones` lists expected deform bones with vertex groups and at least one positive weight each. This is a binding check. Inspect deformation across actual poses.
- `review: true` leaves a human review item untested. Document the review separately. There is no automatic artistic approval.

## Motion and report format

`frames` lists 1 to 256 distinct integer frames. The union across a check is limited to 256. A normal run marks motion untested when frames are requested. A motion run measures the current pose and each designated frame. A joint's minimum travel is calculated over its own frames as maximum minus minimum. A collision between sampled frames may go undetected. Use denser samples where needed.

A report includes `schema`, `version`, `assets`, `status`, `counts`, `issues`, `frame`, `live` and `seconds`. Moving joints expose `positions` or per-frame `samples`. Each issue has a stable code, level, asset and message. Additional fields may include object names, targets, sockets, sample frames, measurements in meters or degrees, and up to 12 geometry indices.

```json
{
  "level": "ERROR",
  "code": "ALIGNMENT",
  "asset": "hall.roof",
  "object": "Roof",
  "target": "hall.wall",
  "socket": "top",
  "gap_m": 0.012,
  "angle_deg": 0,
  "message": "Socket frames must coincide"
}
```

## Limits

Live checks wait about 350 ms after changes and defer during playback and rendering. They have a soft 160 ms budget per batch. Individual meshes above 100,000 vertices or 450,000 loops are deferred to explicit validation. Explicit spatial work has a soft 12-second budget per pose. Both modes cap assemblies at 100 meshes, overlapping broad-phase pairs at a triangle-count product of 25 million, and triangle candidates at 30,000 per object pair. Oversized or ambiguous tests return `UNTESTED`.

Spatial checks use world-space bounds, triangle candidates, plane and edge tests, and two-ray parity samples for closed surfaces. Near-coplanar surfaces separated by up to 0.1 mm can trigger a Z-fighting risk. Broad-phase bounds are only a filter. Closed-solid checks sample vertices and triangle centers. Near-degenerate contacts, open shells, coincident edges, distant world coordinates and intersecting non-manifold geometry can produce inconclusive or inaccurate results. For dense clothing or architecture, use simple dedicated test volumes with their own contracts, verify their alignment and inspect the high-resolution surfaces separately.
