"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Notice } from "@/components/data-workbench";
import { Badge, btn } from "@/components/ui";

type Group = { weight_group_id: string; name_en: string; name_bn: string; min_kg: number; max_kg?: number | null };
type Feed = { feed_type_id: string; name: string; name_bn: string; unit?: string };
type Rule = {
  ration_rule_id: string;
  weight_group_id: string;
  feed_type_id: string;
  daily_kg_per_cow: number;
  extra_kg_per_milk_litre: number;
  milk_threshold_litres: number;
  stage: string;
};

export function RationRulesManager() {
  const { tr, lang, num } = useI18n();
  const client = useQueryClient();
  const [groupId, setGroupId] = useState("");
  const [feedId, setFeedId] = useState("");
  const [stage, setStage] = useState("all");
  const [dailyKg, setDailyKg] = useState("0");
  const [milkTopup, setMilkTopup] = useState("0");
  const [threshold, setThreshold] = useState("0");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editDailyKg, setEditDailyKg] = useState("0");
  const [editMilkTopup, setEditMilkTopup] = useState("0");
  const [editThreshold, setEditThreshold] = useState("0");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const groups = useQuery({ queryKey: ["cow-weight-groups"], queryFn: () => apiRequest<Group[]>("/herd/cow-weight-groups") });
  const feeds = useQuery({ queryKey: ["ration-feed-types"], queryFn: () => apiRequest<Feed[]>("/feeding/feed-types") });
  const rules = useQuery({ queryKey: ["ration-rules"], queryFn: () => apiRequest<Rule[]>("/feeding/ration-rules") });

  async function save() {
    setError("");
    setBusy(true);
    try {
      await apiRequest("/feeding/ration-rules", {
        method: "POST",
        body: {
          weight_group_id: groupId,
          feed_type_id: feedId,
          daily_kg_per_cow: Number(dailyKg),
          extra_kg_per_milk_litre: Number(milkTopup),
          milk_threshold_litres: Number(threshold),
          stage,
        },
      });
      await Promise.all([
        client.invalidateQueries({ queryKey: ["ration-rules"] }),
        client.invalidateQueries({ queryKey: ["daily-feeding-plan"] }),
      ]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr("Could not save ration rule."));
    } finally {
      setBusy(false);
    }
  }

  async function saveEdit(ruleId: string) {
    setError("");
    setBusy(true);
    try {
      await apiRequest(`/feeding/ration-rules/${ruleId}`, {
        method: "PATCH",
        body: {
          daily_kg_per_cow: Number(editDailyKg),
          extra_kg_per_milk_litre: Number(editMilkTopup),
          milk_threshold_litres: Number(editThreshold),
        },
      });
      setEditingId(null);
      await Promise.all([
        client.invalidateQueries({ queryKey: ["ration-rules"] }),
        client.invalidateQueries({ queryKey: ["daily-feeding-plan"] }),
      ]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr("Could not update ration rule."));
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    try {
      await apiRequest(`/feeding/ration-rules/${id}`, { method: "DELETE" });
      await Promise.all([
        client.invalidateQueries({ queryKey: ["ration-rules"] }),
        client.invalidateQueries({ queryKey: ["daily-feeding-plan"] }),
      ]);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : tr("Could not remove ration rule."));
    }
  }

  const groupName = (id: string) => {
    const group = groups.data?.find((row) => row.weight_group_id === id);
    return group ? (lang === "bn" ? group.name_bn : group.name_en) : id;
  };
  const feedName = (id: string) => {
    const feed = feeds.data?.find((row) => row.feed_type_id === id);
    return feed ? (lang === "bn" ? feed.name_bn : feed.name) : id;
  };
  const stageLabel = (val: string) => {
    if (val === "lactating") return tr("Lactating", "দুগ্ধবতী");
    if (val === "dry") return tr("Dry", "শুষ্ক");
    if (val === "pregnant") return tr("Pregnant", "গর্ভবতী");
    return tr("All cows", "সব গরু");
  };

  return (
    <section className="rounded-[8px] border border-line bg-surface p-4 space-y-3">
      <div>
        <h2 className="text-[15px] font-semibold text-ink">{tr("Daily ration by weight group", "ওজনের দল অনুযায়ী দৈনিক রেশন")}</h2>
        <p className="text-[12px] text-muted">
          {tr(
            "Set as-fed kg per cow per day. Milk top-up and stage overrides are optional (default: all cows, 0 top-up).",
            "প্রতি গরুর দৈনিক কেজি নির্ধারণ করুন। দুধের অতিরিক্ত ও পর্যায়ভিত্তিক নিয়ম ঐচ্ছিক।"
          )}
        </p>
      </div>
      {error ? <Notice>{error}</Notice> : null}
      <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-6">
        <select className="h-10 rounded border border-line bg-white px-2 text-[13px]" value={groupId} onChange={(e) => setGroupId(e.target.value)}>
          <option value="">{tr("Weight group")}</option>
          {groups.data?.map((g) => (
            <option key={g.weight_group_id} value={g.weight_group_id}>
              {lang === "bn" ? g.name_bn : g.name_en}
            </option>
          ))}
        </select>
        <select className="h-10 rounded border border-line bg-white px-2 text-[13px]" value={feedId} onChange={(e) => setFeedId(e.target.value)}>
          <option value="">{tr("Feed item")}</option>
          {feeds.data?.map((f) => (
            <option key={f.feed_type_id} value={f.feed_type_id}>
              {lang === "bn" ? f.name_bn : f.name}
            </option>
          ))}
        </select>
        <select className="h-10 rounded border border-line bg-white px-2 text-[13px]" value={stage} onChange={(e) => setStage(e.target.value)}>
          <option value="all">{tr("All cows", "সব গরু")}</option>
          <option value="lactating">{tr("Lactating", "দুগ্ধবতী")}</option>
          <option value="dry">{tr("Dry", "শুষ্ক")}</option>
          <option value="pregnant">{tr("Pregnant", "গর্ভবতী")}</option>
        </select>
        <label className="text-[11px] text-muted">
          {tr("Base kg/cow/day")}
          <input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.001" value={dailyKg} onChange={(e) => setDailyKg(e.target.value)} />
        </label>
        <label className="text-[11px] text-muted">
          {tr("Extra kg/litre")}
          <input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.001" value={milkTopup} onChange={(e) => setMilkTopup(e.target.value)} />
        </label>
        <div className="flex items-end gap-2">
          <label className="flex-1 text-[11px] text-muted">
            {tr("Milk threshold (L)")}
            <input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.1" value={threshold} onChange={(e) => setThreshold(e.target.value)} />
          </label>
          <button type="button" className={btn("primary", "sm")} disabled={busy || !groupId || !feedId} onClick={() => void save()}>
            {tr("Save")}
          </button>
        </div>
      </div>

      <div className="divide-y divide-line">
        {(rules.data ?? []).map((rule) => (
          <div key={rule.ration_rule_id} className="flex flex-wrap items-center justify-between gap-3 py-2 text-[12px]">
            <div className="flex flex-wrap items-center gap-2 text-ink">
              <span className="font-medium">{groupName(rule.weight_group_id)}</span>
              <span>· {feedName(rule.feed_type_id)}</span>
              <Badge tone="neutral">{stageLabel(rule.stage)}</Badge>
              {editingId === rule.ration_rule_id ? (
                <div className="flex flex-wrap items-center gap-1.5">
                  <input className="h-7 w-20 rounded border border-line px-1.5 text-[12px]" type="number" min="0" step="0.001" value={editDailyKg} onChange={(e) => setEditDailyKg(e.target.value)} />
                  <span>kg</span>
                  <input className="h-7 w-20 rounded border border-line px-1.5 text-[12px]" type="number" min="0" step="0.001" value={editMilkTopup} onChange={(e) => setEditMilkTopup(e.target.value)} />
                  <span>kg/L</span>
                  <input className="h-7 w-16 rounded border border-line px-1.5 text-[12px]" type="number" min="0" step="0.1" value={editThreshold} onChange={(e) => setEditThreshold(e.target.value)} />
                  <span>L</span>
                </div>
              ) : (
                <span>
                  · {num(rule.daily_kg_per_cow)} kg/day
                  {Number(rule.extra_kg_per_milk_litre) > 0 ? ` + ${num(rule.extra_kg_per_milk_litre)} kg/L (> ${num(rule.milk_threshold_litres)} L)` : ""}
                </span>
              )}
            </div>
            <div className="flex items-center gap-3">
              {editingId === rule.ration_rule_id ? (
                <>
                  <button className="text-accent font-medium underline" type="button" disabled={busy} onClick={() => void saveEdit(rule.ration_rule_id)}>
                    {tr("Save")}
                  </button>
                  <button className="text-muted underline" type="button" onClick={() => setEditingId(null)}>
                    {tr("Cancel")}
                  </button>
                </>
              ) : (
                <button
                  className="text-accent underline"
                  type="button"
                  onClick={() => {
                    setEditingId(rule.ration_rule_id);
                    setEditDailyKg(String(rule.daily_kg_per_cow));
                    setEditMilkTopup(String(rule.extra_kg_per_milk_litre));
                    setEditThreshold(String(rule.milk_threshold_litres));
                  }}
                >
                  {tr("Edit")}
                </button>
              )}
              <button className="text-danger underline" type="button" onClick={() => void remove(rule.ration_rule_id)}>
                {tr("Delete")}
              </button>
            </div>
          </div>
        ))}
        {rules.data?.length === 0 ? <p className="py-2 text-[12px] text-muted">{tr("No ration rules yet.")}</p> : null}
      </div>
    </section>
  );
}
