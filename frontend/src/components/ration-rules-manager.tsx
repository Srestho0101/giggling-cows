"use client";

import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest } from "@/lib/api";
import { useI18n } from "@/lib/i18n";
import { Notice } from "@/components/data-workbench";
import { btn } from "@/components/ui";

type Group = { weight_group_id: string; name_en: string; name_bn: string };
type Feed = { feed_type_id: string; name: string; name_bn: string };
type Rule = { ration_rule_id: string; weight_group_id: string; feed_type_id: string; daily_kg_per_cow: number; extra_kg_per_milk_litre: number; milk_threshold_litres: number; stage: string };

export function RationRulesManager() {
  const { tr, lang, num } = useI18n();
  const client = useQueryClient();
  const [groupId, setGroupId] = useState("");
  const [feedId, setFeedId] = useState("");
  const [dailyKg, setDailyKg] = useState("0");
  const [milkTopup, setMilkTopup] = useState("0");
  const [threshold, setThreshold] = useState("0");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const groups = useQuery({ queryKey: ["cow-weight-groups"], queryFn: () => apiRequest<Group[]>("/herd/cow-weight-groups") });
  const feeds = useQuery({ queryKey: ["ration-feed-types"], queryFn: () => apiRequest<Feed[]>("/feeding/feed-types") });
  const rules = useQuery({ queryKey: ["ration-rules"], queryFn: () => apiRequest<Rule[]>("/feeding/ration-rules") });
  async function save() {
    setError(""); setBusy(true);
    try {
      await apiRequest("/feeding/ration-rules", { method: "POST", body: {
        weight_group_id: groupId, feed_type_id: feedId, daily_kg_per_cow: Number(dailyKg),
        extra_kg_per_milk_litre: Number(milkTopup), milk_threshold_litres: Number(threshold), stage: "all",
      } });
      await client.invalidateQueries({ queryKey: ["ration-rules"] });
    } catch (cause) { setError(cause instanceof Error ? cause.message : tr("Could not save ration rule.")); }
    finally { setBusy(false); }
  }
  async function remove(id: string) {
    try { await apiRequest(`/feeding/ration-rules/${id}`, { method: "DELETE" }); await client.invalidateQueries({ queryKey: ["ration-rules"] }); }
    catch (cause) { setError(cause instanceof Error ? cause.message : tr("Could not remove ration rule.")); }
  }
  const groupName = (id: string) => { const group = groups.data?.find((row) => row.weight_group_id === id); return group ? (lang === "bn" ? group.name_bn : group.name_en) : id; };
  const feedName = (id: string) => { const feed = feeds.data?.find((row) => row.feed_type_id === id); return feed ? (lang === "bn" ? feed.name_bn : feed.name) : id; };
  return <section className="rounded-[8px] border border-line bg-surface p-4 space-y-3">
    <div><h2 className="text-[15px] font-semibold text-ink">{tr("Daily ration by weight group", "ওজনের দল অনুযায়ী দৈনিক রেশন")}</h2><p className="text-[12px] text-muted">{tr("Set kilograms per cow. Milk top-up is optional and applies above the threshold.", "প্রতি গরুর কেজি নির্ধারণ করুন। নির্ধারিত দুধের বেশি হলে ঐচ্ছিক অতিরিক্ত খাবার যোগ হয়।")}</p></div>
    {error ? <Notice>{error}</Notice> : null}
    <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-5">
      <select className="h-10 rounded border border-line bg-white px-2" value={groupId} onChange={(e) => setGroupId(e.target.value)}><option value="">{tr("Weight group")}</option>{groups.data?.map((g) => <option key={g.weight_group_id} value={g.weight_group_id}>{lang === "bn" ? g.name_bn : g.name_en}</option>)}</select>
      <select className="h-10 rounded border border-line bg-white px-2" value={feedId} onChange={(e) => setFeedId(e.target.value)}><option value="">{tr("Feed item")}</option>{feeds.data?.map((f) => <option key={f.feed_type_id} value={f.feed_type_id}>{lang === "bn" ? f.name_bn : f.name}</option>)}</select>
      <label className="text-[11px] text-muted">{tr("Base kg/cow/day")}<input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.001" value={dailyKg} onChange={(e) => setDailyKg(e.target.value)} /></label>
      <label className="text-[11px] text-muted">{tr("Extra kg/litre") }<input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.001" value={milkTopup} onChange={(e) => setMilkTopup(e.target.value)} /></label>
      <div className="flex items-end gap-2"><label className="flex-1 text-[11px] text-muted">{tr("Milk threshold (L)")}<input className="h-9 w-full rounded border border-line px-2 text-[13px] text-ink" type="number" min="0" step="0.1" value={threshold} onChange={(e) => setThreshold(e.target.value)} /></label><button type="button" className={btn("primary", "sm")} disabled={busy || !groupId || !feedId} onClick={() => void save()}>{tr("Save")}</button></div>
    </div>
    <div className="divide-y divide-line">{(rules.data ?? []).map((rule) => <div key={rule.ration_rule_id} className="flex items-center justify-between gap-3 py-2 text-[12px]"><span className="text-ink">{groupName(rule.weight_group_id)} · {feedName(rule.feed_type_id)} · {num(rule.daily_kg_per_cow)} kg{Number(rule.extra_kg_per_milk_litre) > 0 ? ` + ${num(rule.extra_kg_per_milk_litre)} kg/L` : ""}</span><button className="text-danger underline" type="button" onClick={() => void remove(rule.ration_rule_id)}>{tr("Delete")}</button></div>)}{rules.data?.length === 0 ? <p className="py-2 text-[12px] text-muted">{tr("No ration rules yet.")}</p> : null}</div>
  </section>;
}
