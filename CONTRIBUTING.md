# Contributing

Small, reproducible scenes make geometric issues much easier to diagnose. Include Blender version, scale, contract JSON, expected behavior and observed issue codes. Share only assets and reports you can distribute. Synthetic examples are preferred.

## Checks

Use Python 3.11 or later for development. Blender supplies NumPy and mathutils for integration tests.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/package.py
python3 -m zipfile -t dist/asset_contracts-0.2.0.zip
```

If Ruff is installed, run `ruff check .` and `ruff format --check .`. GitHub Actions exercises the portable tests and archive check.

For the Blender suite, use Blender MCP's `headless_run` with an absolute script path and **no blend file**. Run each script in its own disposable factory-startup process.

1. `tests/blender_checks.py` creates synthetic fixtures and removes objects in the temporary scene. It checks topology, contacts, failure handling, dependencies, rig bindings, snap rollback and movement. Require the success marker and exit code zero.
2. `tests/package_check.py` extracts the single trusted ZIP built in dist, enables it, inspects the factory cube and verifies cleanup.

Keep the package independent of any particular MCP server. Use `core.py` for schema and portable logic, `geometry.py` for mesh data, `collision.py` for automatic discovery, `spatial.py` for specialized distance checks, `engine.py` for scene relationships and `addon.py` for Blender UI and events. Prefer stable issue codes and include measurement units. Add regression tests for false positives and false negatives.

Contributions are distributed under GPL-3.0-or-later.
