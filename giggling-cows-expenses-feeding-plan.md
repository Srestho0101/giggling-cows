# 🌾 giggling-cows — Expenses & weight-group feeding plan (13 Dec 2026)

Status: Draft plan v2, 13 December 2026. Built from the client requirement, Gemini adversarial review, competitor audit, and feeding-standard research. Not yet client-approved.

## 1. Client requirement

- Cows are divided into **5 groups by body weight** (for example 300–400 kg, 400–500 kg).
- Each weight group gets a **specific amount of food per day**. Heavier cows eat more, lighter cows eat less.
- This replaces the earlier age-based food distribution idea. Weight grouping also sidesteps the purchased-cow problem: purchased cows may have no date of birth, but their weight can be measured or estimated.
- Goal: correct daily feeding, feed inventory deduction, per-cow/group feed cost, and trustworthy profitability — without making daily entry hard for farm staff on a phone.

## 2. Design principles (after both attacks)

1. **Daily entry must take under a minute.** Feed-item-first screen, about 6 inputs, one-tap confirm. No 5×6 grid for the worker.
2. **Per-cow feed cost is an estimated allocation, not measured intake.** Label it estimated everywhere. Never present invented precision.
3. **Money entered once, where it belongs.** Buying feed is an inventory purchase. Feeding is consumption cost. Never both, or feed cost double-counts.
4. **History never rewrites itself.** Every confirmed feeding snapshots group, weight, ration, kg, unit cost, and cost per cow. Later weight/price/ration changes affect future days only.
5. **Warn, do not hard-block, on farm reality** — low stock, stale weight, backdated entry — but flag it visibly so reports stay honest.
6. **Pure weight is the base, not the whole truth.** A milking cow and a dry cow of equal weight do not eat equal concentrate. The design must allow a milk/stage adjustment from day one, even if the client sets it to zero.

## 3. Weight groups

- 5 groups, editable in Masters, **half-open intervals** so no cow falls into two groups or none: a 400.0 kg cow belongs to the 400–\<500 group, never both.
- Proposed seed boundaries, to confirm with client against actual herd distribution:
  - G1: under 200 kg (calves / young stock)
  - G2: 200–\<300 kg (heifers / small adults)
  - G3: 300–\<400 kg (medium cows)
  - G4: 400–\<500 kg (standard crossbreds)
  - G5: 500 kg and above (heavy cows, open upper bound)
- Client examples (300–400, 400–500) are respected. Boundaries are configuration, not code.
- **Group is required for every cow; exact weight is optional.** At cow creation, pick the group directly (farmer can eyeball calf/heifer/medium/standard/heavy) or enter weight and let the group derive.
- Store how the group/weight was set: **scale, tape, or estimate**, plus date. An estimate is a starting point, not truth.
- Entering or updating a weight re-derives the group automatically.
- Weight older than 60 days = stale warning on Herd and cow profile. Feeding is never blocked. For growing groups (G1/G2), show an actionable prompt to re-weigh or promote, not just a passive badge.
- No silent Unassigned = G3 fallback. A cow without a group cannot be saved; existing cows without weight get a one-time group-assignment task list at rollout.

## 4. Ration rules

- Ration table in Masters: rows = weight groups, columns = feed items (green grass ঘাস, straw খড়, silage, concentrate, molasses, mineral mix, and any item the farm adds).
- Each cell = **kg per cow per day, as-fed weight** (the weight the farmer buys and carries). Dry-matter percentage is optional metadata for later analytics; farmers never enter dry-matter kg.
- Simple current values, edited in place. No effective-dated rule tables in MVP.
- **Snapshot rule:** every confirmed feeding log copies the ration values it used. Backdated entry after a ration change must not silently use the new ration for an old date — the log records what was planned that day, and edits are audited.
- **Milk top-up (MVP, optional, default zero):** extra concentrate kg per litre of milk above a threshold, per cow, using milk already recorded in the system. Formula per feed item: target = group base kg + top-up kg per litre × max(0, milk litres − threshold). At zero, behaviour is exactly the client's pure weight-group plan.
- Stage layer later without rebuild: ration rules carry an optional stage field (all / lactating / dry / pregnant) so a milking-vs-dry split can be switched on when the client asks. Competitors ration by stage or shed; weight alone is unusual, so the schema must not paint us into a corner.
- Seed ration guidance for client discussion (not hard-coded): maintenance roughly 2.5% of body weight as dry matter; a 400–450 kg cow commonly gets about 20–25 kg green fodder + 4–5 kg straw daily, concentrate scaled to milk at roughly 0.4–0.5 kg per litre. Bangladeshi field averages: crossbred about 17 kg fresh grass + 6 kg straw + 6 kg concentrate; deshi about 11 + 3 + 2.4 kg. Client's own numbers override all of this.

## 5. Daily feeding workflow

1. System auto-drafts today's plan: active cows × group ration (+ milk top-up if enabled), totalled per feed item, with group and shed breakdowns available.
2. Worker sees **one card per feed item**: item name (Bangla + English), stock remaining, suggested total kg, one big actual-kg input.
3. **Confirm All as Planned** for a normal day, or edit actual totals. Expanding a card shows per-group and per-shed totals for power users; group actuals can be overridden there.
4. Morning/evening shifts supported. Multiple logs per day allowed, with a soft duplicate warning for the same shift + feed item.
5. Planned kg and actual kg are both stored. Variance is reported, never silently overwritten.
6. Substitutions are logged against the item actually fed (stock deducts from that item), optionally linked to the item it replaced.
7. Leftovers/wastage can be recorded per item so consumption is not overstated (phase 2 if client does not track it).
8. Future-dated feeding is blocked. Backdated feeding is allowed; feeding date and entry date are stored separately.
9. Edits are allowed with a full audit trail (who, when, old vs new) and stock delta recomputed in one transaction. No 48-hour lock; month-end corrections are real.

## 6. Allocation to cows

- Actual kg for an item is distributed across groups in proportion to group target, then within a group **in proportion to each cow's body weight** when weights exist (a 395 kg cow should not get the same as a 305 kg cow), falling back to target/equal split when weights are missing. This split-by-weight method is what Lebnara and Khamar already do.
- One allocation row per cow per feed item per feeding: cow, date, shift, group snapshot, weight snapshot, allocated kg, unit cost snapshot, allocated cost.
- Sum of allocations for any period must equal total feed consumption cost for that period. This reconciliation is a test, not a hope.
- Cows sold, deceased, or archived stop receiving allocations from that date. A cow sold on the 10th carries feed cost for the 1st–10th only.
- Zero cows in a group = 0 kg planned for that group. No division by zero, no error.
- Cow profile shows daily/monthly **estimated** feed cost from allocations. Reports show feed cost by group, cost per litre of milk, income over feed cost, and planned-vs-actual variance.

## 7. Inventory and costing

- Feed purchases: item, quantity kg, total cost, unit cost, supplier, date. Purchases add stock and update **weighted-average unit cost**: new avg = ((stock × avg) + (qty × price)) / (stock + qty).
- **Negative-stock guard (critical):** feeding may exceed recorded stock (forgotten purchase entry is normal). Warn clearly, prompt for a quick purchase/opening-stock entry, and if the farmer proceeds, book consumption at last known price with a cost\_source = fallback flag. Never feed negative stock into the weighted-average formula — it corrupts prices above every purchase price and can divide by zero. When stock is zero or negative at purchase time, average cost resets to the incoming purchase price and the deficit is flagged for reconciliation.
- Append-only stock movement ledger: purchase, consumption, adjustment, wastage. Every kg change is auditable.
- Reorder level per item with low-stock warning on Today/Expenses. Opening-stock adjustment at rollout so existing stock and cost start truthful.
- Units: kg is the system unit; purchase entry can accept bags/bundles with a kg-per-unit conversion. Mineral mix quantities in grams convert to kg.

## 8. Expenses and profitability integration

- **Feed consumed cost** (from feeding allocations) is the feed expense in profitability.
- **Cash feed purchases** (money actually spent buying feed) shown as its own card beside consumed cost. Both numbers visible, clearly labelled, never added together. The owner thinks in cash; profitability thinks in consumption.
- Buying feed must not also create a Cow Food expense. Existing Cow Food expense entries need a migration/retirement decision at rollout to stop double counting.
- Non-feed expenses (labour, vet, electricity, rent) stay in Expenses as today.
- Profitability = milk revenue + animal sales − feed consumed cost − non-feed operating expenses. Per-cow profit uses estimated allocated feed cost and says so.

## 9. Screens

- **Masters:** Weight Groups (boundaries, names Bangla/English), Ration Table (group × feed item kg/day, milk top-up settings), Feed Items (stock, avg cost, reorder level).
- **Expenses → Daily Feeding:** feed-item cards, confirm-all, group/shed breakdown, shift selector, variance after save.
- **Expenses → Feed Inventory:** stock, avg cost, purchases, movements, low-stock warnings, cash purchases vs consumed cost cards.
- **Herd:** weight + group badge per cow, stale/estimate warnings, group filter.
- **Cow profile:** group, weight history with source, estimated feed cost daily/monthly.
- **Reports:** feed cost by group, cost per litre, income over feed cost, planned vs actual, cash vs consumed.
- Bangla labels everywhere, large tap targets, phone-first. The daily screen is for the rakhal, not only the owner.

## 10. Data model (PostgreSQL)

- weight\_groups: id, name\_en, name\_bn, min\_kg, max\_kg (nullable for top group), sort\_order, is\_active
- cows: add weight\_group\_id (required), current\_weight\_kg (nullable), weight\_source (scale/tape/estimate), weight\_recorded\_at
- cow\_weights: id, cow\_id, weight\_kg, measured\_at, source, notes
- feed\_items: id, name\_en, name\_bn, category (roughage/concentrate/supplement), stock\_kg, avg\_unit\_cost, reorder\_level\_kg, dry\_matter\_pct (nullable), is\_active
- ration\_rules: id, weight\_group\_id, feed\_item\_id, daily\_kg\_per\_cow, stage (all/lactating/dry/pregnant), extra\_kg\_per\_milk\_litre, milk\_threshold\_litres
- feed\_purchases: id, feed\_item\_id, qty\_kg, total\_cost, unit\_cost, supplier, purchased\_at
- feed\_stock\_movements: id, feed\_item\_id, type (purchase/consumption/adjustment/wastage), qty\_kg, unit\_cost, reference, created\_at
- feeding\_logs: id, feeding\_date, shift (morning/evening/all\_day), status, notes, created\_by, created\_at
- feeding\_log\_items: id, feeding\_log\_id, feed\_item\_id, planned\_kg, actual\_kg, leftover\_kg, unit\_cost\_snapshot, total\_cost, substituted\_for\_feed\_item\_id, ration\_snapshot
- cow\_feed\_allocations: id, feeding\_log\_id, cow\_id, feed\_item\_id, feeding\_date, shift, weight\_group\_snapshot, cow\_weight\_snapshot, allocated\_kg, unit\_cost\_snapshot, allocated\_cost, cost\_source (stock/fallback)
- audit entries for feeding log edits: who, when, field, old value, new value

## 11. Competitor audit — what we adopt, what we reject

- Lebnara: group feed split by body weight, per-head entry at that day's price, stage rations approved then one-click daily recording. **Adopt:** weight-proportional split, one-click confirm.
- Khamar (Bangladesh): feed allocated per animal/batch/by weight, overhead share in per-animal cost, manager picture-button screen. **Adopt:** Bangla-first simple daily screen, role separation.
- XpressFarm (Bangladesh): usage entered per shed, purchase batches with average cost, shared costs not split by guesswork. **Adopt:** shed totals, batch purchase costing, estimated-cost labelling. **Reject:** refusing per-cow allocation entirely — the client explicitly wants group-based distribution.
- DairyO: ration versions, daily group plan in as-fed kg, loads vs leftovers, income over feed cost by group. **Adopt:** planned vs actual + leftovers, IOFC report. **Later:** full ration versioning.
- VAS FeedComp: pen counts auto-update from herd data, inventory/shrink/substitution tracking. **Adopt:** plan always from current active cows, substitution link.
- Kilimo Dairy: ration from breed/weight/days-in-milk/yield, consumption by stage group. **Adopt:** stage/milk layer in schema from day one.
- Nobody rations by weight group alone. Our design keeps the client's weight groups as the base and layers milk/stage on top, so we match the client without painting into a corner.

## 12. Phases

- **MVP:** weight groups + required group per cow, ration table, milk top-up field (default zero), feed-item-first daily plan/confirm with shifts, weight-proportional allocation with snapshots, inventory purchases + guarded weighted-average cost + movement ledger, cash-vs-consumed cards, estimated per-cow/group feed cost, cost per litre.
- **Phase 2:** leftovers/wastage tracking, variance analytics and alerts, reorder alerts, stage-specific rations (lactating/dry/pregnant), shed-level plan totals, re-weigh/promote prompts.
- **Phase 3 (only on client demand):** dry-matter analytics and substitution warnings, FIFO lot costing, calf milk/starter logic, least-cost ration suggestions, ration version comparison.

## 13. Acceptance tests

- [ ] Boundary: 399.9 kg → G3, 400.0 kg → G4, no overlap or gap.
- [ ] Cow without group cannot be saved; weight entry auto-derives group.
- [ ] Daily plan totals equal sum over active cows of group ration (+ top-up); sold/deceased/archived cows excluded.
- [ ] Confirm-as-planned deducts stock exactly; edited actual deducts actual, variance stored.
- [ ] Allocation sum equals consumption cost for day/week/month; per-cow rows snapshot group/weight/cost.
- [ ] Weight change today does not change yesterday's allocations or costs.
- [ ] Ration change today does not change yesterday's log; backdated log records its ration snapshot.
- [ ] Feeding beyond stock warns, prompts purchase entry, fallback cost flagged; weighted-average never divides by zero or exceeds sane bounds after negative stock.
- [ ] Purchase updates weighted-average correctly; cash purchases card and consumed cost card never double-count in profitability.
- [ ] Duplicate shift + item warns; morning and evening logs both save.
- [ ] Future-dated feeding blocked; backdated feeding keeps feeding date separate from entry date.
- [ ] Zero-cow group plans 0 kg without error.
- [ ] Edit of a confirmed log recomputes stock delta and allocations, audit entry written.

## 14. Open questions for the client

1. Exact 5 weight boundaries — confirm seed bands against the real herd. How is weight measured: scale, tape, or estimate?
2. Ration kg per group per feed item — client's own numbers. Is concentrate part of the group ration, or scaled by milk yield?
3. Feeding frequency: once daily, or morning/evening? Fed by group, by shed, or per cow at milking?
4. Dry/pregnant cows: same group ration, or separate amount?
5. Calves: milk/starter handled inside this system or separately?
6. Stock rule: warn-and-allow when stock is short, or block until purchase is entered?
7. Existing feed stock and Cow Food expense entries: opening balances and migration at rollout?
8. Who enters daily feeding — owner or worker? Bangla screen required for workers?

## 15. Risks and honest limits

- Per-cow feed cost is estimated allocation. Dominant cows at a shared pile eat more than their share; the system cannot know. Reports must say estimated.
- If weights/groups are never updated, allocation drifts from reality. Stale warnings and promote prompts mitigate, not eliminate.
- If rations are never configured, the plan screen is fiction. Rollout must include sitting with the client to set real ration numbers.
- Roughage supply is weather-driven; actuals will vary daily. The system records variance; it cannot create grass.

## Appendix A. Current production state (inspected 13 Dec 2026, read-only)

- Herd: 11 cows, 8 active. Active weights: 1005 = 522 kg, 205 = 450, 398 = 425, 1003 = 361, 301 = 280, 399 = 109, 322 = 45, TEST-1002 = no weight. Seed bands therefore hold 2 / 1 / 1 / 2 / 1 cows (under 200, 200–\<300, 300–\<400, 400–\<500, 500+) plus 1 unweighed — every group is populated, so the proposed boundaries fit the current herd. TEST-1002 needs a group assigned at rollout.
- Weight history already exists per cow with dates. Latest weight shows in Herd list; no group, source, or stale indicator yet.
- Milking roster: 205 and 322 only. 398 is confirmed pregnant (expected calving 03/09/2027) and not milking — a live example of why pure weight allocation needs the milk/stage layer.
- Feed types today: only 3 — Grass (Bangla name still romanised Ghash, not ঘাস), Molasses চিটাগুড়, Straw খড়. No silage, concentrate, or mineral mix items yet; ration table columns start from these 3.
- Inventory: Grass 20 kg at ৳32/kg, Molasses 100 kg at ৳400/kg, Straw 440 kg at ৳98/kg; stock value ৳83,760; all reorder levels 0. Straw and Molasses purchases reconcile with feeding; Grass does not visibly reconcile (100 kg bought at ৳10, no grass feeding rows, stock 20 kg at ৳32) — opening-stock cleanup needed at rollout.
- Daily Feeding Log: 4 rows, all whole-herd unallocated (Cow blank), total feed cost ৳105,880. No per-cow or per-group allocation exists; cow 205 profile Feeding cost is ৳0 and explicitly excludes unallocated feed.
- Expenses tab still carries Cow Food entries (Rice bran ৳400, Grass ৳3,000 for cow 301) alongside feeding-log consumption — the double-counting path the plan closes.
- Profitability (1–13 Dec): feed consumption ৳100,000 as one aggregate line, no per-cow table; Today shows expenses this month ৳100,901 vs Profitability total costs ৳100,900.
- Sheds: Dairy Farm (6 active, capacity 150), Fattening Farm (2 active, capacity 100). Shed totals on the feeding screen map to these.
- Nothing resembling weight groups, ration rules, or feeding plans exists yet. Primitives to build on: dated weight history, feeding log with optional cow, inventory with unit cost and reorder level, feed purchases, shed grouping.

Let’s imagine a small farm using this plan for **one day**. To keep the maths simple, we’ll track just one feed item: grass.

The weights, ration amounts and prices below are made up—not feeding recommendations.

### 1. The farm sets its daily rations

| Group | Cows today | Planned grass per cow | Group total |
| --- | --- | --- | --- |
| Under 200 kg | 1 | 6 kg | 6 kg |
| 200–\<300 kg | 0 | 8 kg | 0 kg |
| 300–\<400 kg | 2 | 10 kg | 20 kg |
| 400–\<500 kg | 1 | 15 kg | 15 kg |
| 500 kg and above | 0 | 18 kg | 0 kg |
| **Total** | **4** |  | **41 kg** |

The system drafts a plan for **41 kg of grass**. Groups without cows contribute zero.

### 2. The worker records what was actually fed

The worker sees a grass card suggesting **41 kg**, but the farm only feeds **36.9 kg**. They enter 36.9 and confirm.

- **Planned:** 41 kg
- **Actual:** 36.9 kg
- **Variance:** 4.1 kg less than planned

If the inventory had 100 kg, it now shows **63.1 kg**. The worker only had to enter the total—not calculate each cow’s share.

### 3. The system estimates each cow’s share

The actual amount is 90% of the planned amount, so each group receives 90% of its planned total. Within the 300–\<400 kg group, the system then splits that group’s share by the cows’ weights. [\[1\]](https://app.notion.com/p/435107eba57f8172a0b3efeb911b35e3)

Assume grass costs **৳20/kg**:

| Cow | Weight | Estimated grass allocated | Estimated cost |
| --- | --- | --- | --- |
| A | 150 kg | 5.40 kg | ৳108.00 |
| B | 305 kg | 7.84 kg | ৳156.86 |
| C | 395 kg | 10.16 kg | ৳203.14 |
| D | 450 kg | 13.50 kg | ৳270.00 |
| **Total** |  | **36.90 kg** | **৳738.00** |

Cows B and C were each *planned* 10 kg because they’re in the same group. But their group’s **actual 18 kg** was allocated by weight, so the heavier cow gets a larger estimated share.

These are accounting estimates, not proof of what each cow ate.

### 4. The owner sees costs without counting a purchase twice

The profitability report records **৳738 as grass consumed**. If the owner also buys a new bag of grass that day, the purchase appears separately as **cash spent** and adds to inventory—it is not added again as feed consumption.

Tomorrow, if a cow is reweighed or grass becomes more expensive, today’s confirmed allocation and cost remain unchanged. That’s the purpose of the snapshots.
