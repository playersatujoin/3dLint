# Staged development

This document separates working capabilities from proposed work. Later stages are design goals with no scheduled release date.

## Stage 1 — released in v0.1

- Versioned JSON contracts, stable IDs, dependency expansion, project-defined kinds and sample blueprints.
- Evaluated topology and production checks, spatial rules, typed sockets, one-time snap, hinges, rails, frame sampling and basic rig checks.
- A Blender panel, automatic change checks, explicit MCP validation, JSON diagnostics, issue comparisons and a reproducible add-on build.

## Stage 2 — authoring and placement

- Visual contract editor, named presets per asset category and socket placement helpers.
- Candidate ranking for compatible point, surface, edge, grid, bone and curve placements with reversible previews.
- More scalable collision proxies, multiple attachment frames, spatial indexing, local tolerances and continuous motion checks.
- Mesh self-intersection, near-coincident internal faces, island overlap, UV padding, stretch and density checks.

## Stage 3 — character and equipment workflows

- Body measurements, size families and automatic compatibility matrices across hair, headwear, clothes, armor, boots and accessories.
- Outfit visibility masks, cloth clearance through pose libraries, weight normalization, joint-loop checks and deformation review.
- Artist-controlled fitting and correction previews with backups. Layer tags in v0.1 only enforce socket compatibility.

## Stage 4 — buildings, furniture, props and vehicles

- Multi-point support, openings, swept door volumes, stairs, corridor widths and reachable controls.
- Assembly-specific tests for wheels, cables, moving parts and connected functional systems.
- Optional game-engine adapters to exercise player routes, collision and interaction during Play. Blender checks alone cannot verify a playable scene.

## Stage 5 — release and review

- Project budgets for LODs, texture memory, estimated draw calls, shaders, collider complexity and exports.
- Saved multi-angle render comparisons for silhouette, proportions, symmetry, reference match, shading and visual style.
- Versioned baselines, measured regression thresholds, review decisions, reversible fixes and configurable export gates.

Every new rule should ship with a passing fixture, a failing fixture, a known limit and a documented remedy. Validation stays read-only by default.
