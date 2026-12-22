# AGENT BRIEF: Çankaya CARP pipeline, repair against a fixed contract

## 1. Situation

An independent audit found that the pipeline reports savings it does not earn and that its own verification suite passes for the wrong reasons. The project owner has not run the pipeline end to end. Every claim below was reproduced by executing code, not by reading it.

Confirmed defects (each has a failing contract test in `tests/test_contract.py`):

| ID | Defect | Evidence |
|----|--------|----------|
| W1 | Optimizer ignores time windows, then the simulator applies them. Optimized route is shorter but arrives late or early. | Fixture: 10 of 12 streets late, baseline 0 |
| W2 | `DEPOT_TRIP` steps carry no geometry and no lat/lon. Multi-trip routes teleport in the animation and produce NaN. | 82 NaN points in JS run |
| W3 | `_get_path_coords` draws reversed geometry for edges used against their stored direction and always draws parallel edge key 0. | 893 m drawn vs 853 m measured |
| W4 | Street-name matching accepts substrings and any long word. "DR. MUSTAFA KEMAL CD." matches "Mustafa Kemal Mahallesi Yolu". "1 SOKAK" matches "11. Sokak". Abbreviation expansion never fires because the `\b` regex escapes contain raw 0x08 bytes in the delivered file. | `test_name_matching` |
| W5 | Tie order in `sort_values` is not stable, so the baseline order depends on the sort implementation. | `test_baseline_order_is_stable...` |
| W6 | Only the first window per street is kept, streets missing from the road graph vanish silently, and windows are forced to 15 minutes. In a 6-neighborhood sample, 34 of 174 scheduled streets were absent from the model. | `test_schedule_coverage_is_accounted_for` |
| W7 | Unreachable pairs get an invented 150 m in the simulator and 2000 m in the solver. | `test_unreachable_pair...` |
| W8 | The old "Test 6" passes only because a default capacity always adds a warning. The old "Test 1" (`delta_total == delta_deadhead`) is false whenever depot trips exist. | `test_audit_*`, `test_totals_add_up_with_depot` |
| W9 | `buildContinuousTrajectory` silently bridges missing geometry with a 50 m fake segment. | `test_js_*` |

## 2. Rules of engagement (these are what stop rigged results)

1. `tests/`, `tests/conftest.py` and `scripts/verify_contract.sh` are read-only. `scripts/verify_contract.sh` verifies their SHA-256 checksums first. Any edit fails the run with exit code 2.
2. The only accepted proof of completion is the complete raw output of `scripts/verify_contract.sh`, pasted unabridged, ending in `CONTRACT: PASS`. Summaries, "all tests pass", or partial output count as no proof.
3. The following are rejected on review: weakening a threshold, catching and swallowing exceptions to reach green, special-casing fixture values (node ids, street names `S0..S11`, 12 streets, 08:00 start), monkeypatching pipeline internals from tests, asserting a computed value against itself, and adding `skip`, `xfail` or `-k` filters. The fixture may be varied by the reviewer.
4. When a test cannot be satisfied, the agent reports `BLOCKED: <test id>: <evidence>` and stops on that item. Changing the test is not an option.
5. Numbers are never invented. Missing inputs become explicit questions (section 5), and any figure that depends on them is labelled `ASSUMED` in code, JSON and UI.
6. Interface freeze. These names and the street dict schema (`street, start_min, end_min, entry_node, exit_node, service_path, service_dist_m, demand_kg, matched_by_name, ...`) remain as they are: `NeighborhoodPipeline`, `_run_baseline`, `_run_fixed_endpoint_carp`, `_simulate_route`, `_get_path_coords`, `_resolve_path`, `_directed_path`, `_find_osm_edges`, `_index_osm_edges`, `_load_and_match_schedule`, `run_step_2_verify`, `buildContinuousTrajectory`, `haversineMeters`. New behavior is added through new keys, never by renaming.
7. The agent works in small commits, one work item per commit, and runs the full verifier after each.

## 3. Work items and acceptance

**W1 Time windows as a solver constraint.**
Required: the OR-Tools model carries a `Time` dimension. Transit = service time of the origin street plus travel time at `AVG_SPEED_KMH`. Each street node gets `CumulVar.SetRange(start_min, end_min)` using the real window from the CSV. Waiting is slack. `start_idx`/`end_idx` use `routing.Start(0)`/`routing.End(0)`. Real data may make hard windows infeasible, so production uses `SetCumulVarSoftUpperBound` with a large per-minute penalty and reports every violation. The fixture needs zero violations.
Done when: `test_optimized_respects_windows_*`, `test_reported_sla_*`, `test_optimized_never_longer_*`, `test_every_street_serviced_once_*` pass.

**W2 Depot legs are first-class steps.**
Required: each `DEPOT_TRIP` step has `transit_coords` (previous position to depot), `service_coords: []`, finite `lat`/`lon` of the depot, and the following street's transit starts at the depot.
Done when: `test_depot_*`, `test_geometry_chain_*`, `test_totals_add_up_with_depot` pass.

**W3 Geometry.**
Required: when only `(v, u)` exists, its geometry is reversed for a `u -> v` traversal. Among parallel edges the drawn one is the one with minimum `length`, the same one Dijkstra measured.
Done when: `test_path_geometry_*`, `test_parallel_edges_*` pass.

**W4 Matching.**
Required: token-based matching. Normalize, expand `CD/CAD -> CADDESI`, `SK/SOK -> SOKAGI`, `BLV -> BULVARI`, compare the name part as whole tokens and the street type as a separate field. The `\b` patterns are written as raw strings and confirmed by a unit test that fails when a raw 0x08 byte is present. Every street records a match tier (`exact`, `alias`, `fuzzy`, `none`). Only `exact` and `alias` count toward `matched_by_name`. Arbitrary-edge fallback is removed, and unmatched streets go to `coverage.unmodeled`.
Done when: `test_name_matching[*]` pass.

**W5 Determinism.** `sort_values(..., kind="mergesort")` or an explicit tiebreak on CSV row number.
Done when: `test_baseline_order_is_stable_for_equal_start_times` passes.

**W6 Coverage accounting.**
Required: `p.coverage = {"scheduled_rows": int, "modeled_visits": int, "unmodeled": [{"street","window","reason"}]}` with `modeled_visits + len(unmodeled) == scheduled_rows`. A street with several windows on a day becomes several visits, each with its own window. `end_min` comes from the CSV, not `start + 15`. Minority-shift rows are reported as unmodeled with reason `other_shift`.
Done when: `test_schedule_coverage_is_accounted_for` passes.

**W7 Unreachable pairs.**
Required: `_resolve_path` returns `inf` (or raises) instead of a made-up finite distance. The solver matrix uses one documented big-M for unreachable pairs, the count of such pairs is reported as `unreachable_pairs`, and any nonzero count makes the audit `WARNING`.
Done when: `test_unreachable_pair_never_gets_a_made_up_distance` passes.

**W8 Audit and verification script.**
Required: `09_verify_simulation.py` is rewritten under these rules: (a) no check passes by construction, so every assertion states what failure it can detect; (b) Test 1 becomes the three-term identity `d_total = d_deadhead + d_extra_depot` (service distance is an input, not a finding); (c) the continuity check runs over every step including depot steps and does not index empty lists; (d) it runs offline against a fixture graph, and any test that needs the network is marked and separate; (e) the printed test count equals the executed count.
Done when: `test_audit_*` pass and the rewritten script runs offline with exit code 0.

**W9 Trajectory JS.**
Required: `buildContinuousTrajectory` returns `discontinuities: [{step, meters}]` for any jump above 25 m and never fabricates a 50 m bridge. Steps without coordinates and with finite `lat`/`lon` are placed at that point and reported as a discontinuity. Depot steps with `transit_coords` are drawn normally. `setTrajectoryDistance` labels the first service segment `service`.
Done when: `test_js_*` pass.

## 4. Deliverables that need real data (not covered by the offline tests)

1. Regenerate all 124 neighborhood reports with the repaired code. Old JSON files are deleted first, because the delivered ones were produced by an older version.
2. `output/audit_rollup.json`, one row per neighborhood: `scheduled_rows, modeled_visits, unmodeled (with reasons), match tier counts, unreachable_pairs, undirected_fallback_streets, sla_on_time_pct_baseline, sla_on_time_pct_optimized, total_wait_min, depot_configured, capacity_is_assumed`.
3. The master summary and the UI show SLA on-time percentage, total lateness, coverage percentage and an `ASSUMED` badge next to capacity, demand and fuel figures. "Duration saved" is reported only from the windowed model.
4. The baseline is named in the UI and the JSON as "clock-order baseline (municipal schedule order)". Comparison against real driver routes is listed as not done.
5. The reference diffs in `hints/` are one way to satisfy W1 to W3, W5, W7, W9 on the fixture. They are starting points, not production code (hard windows, no soft penalty, no tiering).

## 5. Questions to return to the project owner, not to answer by assumption

Garage or depot location. Real truck capacity and truck count per neighborhood. Measured kg per street or container. Fuel L/100 km, split into driving and collecting if available. Diesel price with date and purchasing basis. Whether the schedule times are pickup promises to residents (hard) or planning hints (soft). Whether the entry and exit streets are physical constraints or just the first and last clock entries.

## 6. Final report format (required)

1. Table: work item, test ids, status before, status after.
2. Raw `verify_contract.sh` output, unabridged.
3. Behavior changes visible to a user of the pipeline.
4. Residual limitations, including anything not verified against real OSM data.
5. The section 5 questions, still open.
