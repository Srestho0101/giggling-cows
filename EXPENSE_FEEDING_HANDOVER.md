# Expenses & Weight-Group Feeding Plan — Handover

## Objective

Implement the MVP in [giggling-cows-expenses-feeding-plan.md](./giggling-cows-expenses-feeding-plan.md): weight-group rations, daily feed-item-first planning and confirmation, auditable snapshots, inventory costing, cow/group feed-cost allocation, and profitability integration.

## Work completed so far

### Feeding-record audit history

- Added `FeedingRecordChangeEvent` and response schema.
- `PATCH` of existing feeding records records changed fields with old/new values, actor, and timestamp.
- Added `GET /safe-data-operations/feeding-records/{feeding_id}/changes` (route prefix depends on router registration; verify in OpenAPI).
- Migration: `a1b2c3d4e5f6_feeding_record_change_audit.py`. User reported applying this migration.

### Weight-group foundation

- Added `CowWeightGroup` and nullable `Cow.weight_group_id` ORM field.
- Added migration `b2c3d4e5f6a7_add_cow_weight_groups.py`, seeded with five bands: 0–<200, 200–<300, 300–<400, 400–<500, and 500+ kg. Labels are stored in English and Bangla.
- Added group fields to cow schemas, a `GET /cow-weight-groups` endpoint, and an internal weight-to-group helper.
- Cow detail includes English/Bangla group labels when a group is assigned.
- User reported applying the group migration. Existing cows remain unassigned intentionally.

### Ration foundation

- Added `RationRule` model with daily kg per cow, milk top-up kg/litre, threshold, and stage.
- Added list/create/update endpoints for ration rules and corresponding request/response schemas.
- Migration: `c3d4e5f6a7b8_add_ration_rules.py` (not confirmed applied).

### Daily plan and confirmation foundation

- `GET /daily-plan` totals base ration by feed item and group for active cows, includes milk top-up from that date’s recorded milk production, and reports active cows without a group.
- Added feeding-log, log-item, and cow-allocation models.
- Added `POST /daily-feeding/confirm` to persist planned/actual quantities and ration/unit-cost snapshots, deduct feed stock, and create estimated cow allocations weighted by group ration and latest cow weight.
- Migration: `d4e5f6a7b8c9_add_feeding_log_allocations.py` (not confirmed applied).
- A `FeedStockMovement` ORM model was started but has no migration or write-path integration.

## Important known gaps and risks

This is not production-ready or a complete implementation of the plan.

1. **Cow group assignment is not wired into creation or weight changes.** New cows are not yet required to have a group; recorded weights do not derive/update the group. The list endpoint and helper alone do not complete this behavior.
2. **Feeding confirmation is incomplete.** No low-stock prompt/fallback-cost source is implemented; stock can go negative. The endpoint does not create stock movements, enforce a duplicate shift warning, validate submitted planned quantities against ration rules, handle group overrides, or support edits/reversal with atomic stock deltas.
3. **Allocation calculation needs correction and verification.** Current code uses ration × weight as a single allocation weight, does not snapshot exact milk/group rule inputs per cow, and rounds per-cow costs independently, so totals may not reconcile with item cost. It also only considers active cows that have groups, while separately omitting unassigned animals from allocations.
4. **Inventory costing is not implemented as planned.** Existing purchase flow increments stock and changes `unit_cost` to incoming price; weighted-average cost, movement ledger, opening stock, fallback pricing, purchase cash cards, and reconciliation are absent.
5. **Ration APIs lack delete/archive controls and full management UI.** Daily plan should be tested against missing groups/rules, zero animals, milk records, backdated dates, and item substitutions.
6. **No end-to-end frontend or profitability work is complete.** Daily feeding/inventory phone-first screens, estimated per-cow/group cost, cost per litre, cash-vs-consumed display, and report integration remain.
7. **Migrations need review.** Confirm the graph/head merge migration in the worktree, validate every migration against the current base, apply ration and feeding-log migrations, and inspect the actual DB revision. The group migration’s seed names were changed after its initial version; if the DB was migrated before that edit, add a follow-up data migration to update English labels.
8. **Validation is incomplete.** No test suite has been run. Editor diagnostics were checked on some changed files only. Add acceptance tests from section 13 of the plan before treating the workflow as usable.

## Suggested continuation order

1. Inspect migration graph and actual database revision; fix/merge heads cleanly.
2. Complete cow weight-group behavior end to end: group-list response, create-time group-or-weight requirement, update validation, automatic derivation on weight create/edit, and explicit unassigned-cow rollout listing.
3. Repair daily-plan and confirmation calculations; add transaction locking, duplicate warnings, no-future date rule, ration validation, milk formula, group actual overrides, and tests.
4. Implement weighted-average purchase costing and append-only movement ledger for purchase, consumption, adjustment, and wastage; safely handle stock deficits and zero/negative stock.
5. Implement feeding-log edit/reversal with append-only before/after audit, recomputed allocations, and stock deltas in one transaction.
6. Make allocation kg/cost reconcile exactly (including rounding remainder); snapshot per-cow group, weight, ration, milk, cost source, and unit cost.
7. Build bilingual phone-first daily feeding and feed inventory UI, then integrate consumed costs and cash purchases into reports/profitability without double-counting.
8. Run migration checks, focused backend tests, frontend lint/build, and the plan’s acceptance tests; report any client decisions still needed.

## Files touched in this workstream

Backend changes include `app/api/v1/endpoints/{audit,cows,feeding}.py`, `app/models/{__init__,feeding,herd,safe_data_operations}.py`, `app/schemas/{common,feeding,herd}.py`, and migrations under `backend/alembic/versions/`. Review the live `git status` before committing because the workspace also contains unrelated or generated changes.
