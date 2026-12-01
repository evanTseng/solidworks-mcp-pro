---
status: active
tier: 3
target: SolidWorks 2024 SP05
---

# Tier 3 Modeling and Assembly Specification

## Scope

Tier 3 contains 40 tools for:

- Sketch creation, listing, trim, offset, fillet, chamfer, convert entities, fully define.
- Extrude, revolve, cut, model feature listing.
- Model fillet, chamfer, shell, edge/face listing.
- Linear/circular pattern and mirror.
- Reference planes, axes, points, coordinate systems.
- Components, fix/unfix, mates, exploded-view visualization/restoration.
- Interference checks.

Exact signatures are in `docs/tool-reference.md`.

## Units and selection

- Public modeling lengths are millimetres; COM lengths are metres.
- Public angles are degrees; COM angles use radians where required.
- Named front/top/right planes accept documented aliases.
- Edge/face selection accepts explicit indexes or bounded box filters.
- Empty or out-of-range selections raise `SWError`.

## Success determination

- `InsertSketch(None)`, shell, fillet, and other insert APIs may return `None` on success.
- Success uses active-sketch state, feature-count delta, body-count delta, or API-specific counters.
- Every topology-changing operation reacquires bodies/faces/edges before subsequent work.
- Feature traversals stop on cycles and enforce limits.

## Sketch modification

- All sketch modification tools require an active sketch.
- Segment/edge indexes are validated before COM calls.
- Offset distance cannot be zero; fillet/chamfer distances must be positive.
- Fully define returns the SolidWorks status and does not claim success when no status is returned.

## Assembly behavior

- Components must exist and are opened before `AddComponent5`.
- Tools close a part only when they opened it solely for insertion.
- Mate creation validates exactly two references before feature-tree traversal.
- Interference arrays use raw IDispatch VARIANT arrays.

## Exploded visualization

- Native empty exploded views may be created and shown.
- Native explode-step creation is unavailable in the validated environment.
- `explode_demo_by_transform` returns each original 4×4 transform.
- `restore_explode_demo` restores those exact transforms; callers must retain the returned component state.
- Never call `IConfiguration::DeleteExplodeStep`.

## Pattern limitation

`FeatureLinearPattern5` and `FeatureCircularPattern5` do not create features in SW 2024 SP05 COM automation. A `CreateDefinition` fallback was tested and made SolidWorks unresponsive; it is prohibited. The tools fail quickly with `created=false` and warnings. Use mirror or explicit repeated features.

## Mutation safety

- Tools modify the open in-memory document but do not save automatically.
- Real verification uses newly created `%TEMP%` files only.
- Failures return warnings/errors; callers can close without save to discard changes.

## Acceptance

- `tests/test_tier3_modeling.py`
- `python -X utf8 tools/tier3_verify.py`

The 20-item real chain covers sketch modification, boss/cut/fillet/chamfer/shell, geometry listing, reference geometry, safe pattern failure, mirror, feature listing, assembly insertion, interference, exploded view, transform movement, and exact restoration.
