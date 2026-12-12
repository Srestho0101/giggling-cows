"use client";

import React, { useMemo, useState } from "react";
import Link from "next/link";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { apiRequest, apiRoutes } from "@/lib/api";
import { btn, Notice, ui } from "@/components/ui";
import { useI18n } from "@/lib/i18n";

type SimpleCowFieldKey =
  | "purchase_date"
  | "description"
  | "weight"
  | "birth_date"
  | "color"
  | "marking"
  | "breed"
  | "ownership"
  | "insemination"
  | "child_birth"
  | "notes";

type SimpleCowFormState = Record<SimpleCowFieldKey, string>;

type SimpleCowRecord = {
  simple_cow_id: string;
  created_at: string;
  updated_at: string;
} & Record<SimpleCowFieldKey, string | null>;

type FieldConfig = {
  key: SimpleCowFieldKey;
  label: string;
  placeholder: string;
  multiline?: boolean;
  fullWidth?: boolean;
};

const SIMPLE_COW_FIELDS: readonly FieldConfig[] = [
  { key: "purchase_date", label: "Purchase Date", placeholder: "e.g. 15/03/2026" },
  { key: "birth_date", label: "Birth Date", placeholder: "e.g. 10/01/2024" },
  { key: "weight", label: "Weight", placeholder: "e.g. 280 kg" },
  { key: "color", label: "Color", placeholder: "e.g. Black & White" },
  { key: "marking", label: "Marking", placeholder: "e.g. White spot on forehead" },
  { key: "breed", label: "Breed", placeholder: "e.g. Friesian / Deshi" },
  { key: "ownership", label: "Ownership", placeholder: "Who owns the cow (e.g. Farm / Rahim)" },
  { key: "insemination", label: "Insemination", placeholder: "Insemination details or date" },
  { key: "child_birth", label: "Child Birth", placeholder: "Calving / child birth details" },
  { key: "description", label: "Description", placeholder: "Short description of the cow", multiline: true, fullWidth: true },
  { key: "notes", label: "Anything Else", placeholder: "Write anything else here...", multiline: true, fullWidth: true },
];

const EMPTY_FORM: SimpleCowFormState = {
  purchase_date: "",
  description: "",
  weight: "",
  birth_date: "",
  color: "",
  marking: "",
  breed: "",
  ownership: "",
  insemination: "",
  child_birth: "",
  notes: "",
};

export function SimpleCowsWorkspace() {
  const { tr, integer } = useI18n();
  const queryClient = useQueryClient();
  const [form, setForm] = useState<SimpleCowFormState>(EMPTY_FORM);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const cowsQuery = useQuery({
    queryKey: ["simple-cows"],
    queryFn: () => apiRequest<SimpleCowRecord[]>(apiRoutes.simpleCows.root),
  });

  const filteredRows = useMemo(() => {
    const rows = cowsQuery.data ?? [];
    const q = search.trim().toLowerCase();
    if (!q) return rows;
    return rows.filter((row) =>
      SIMPLE_COW_FIELDS.some((field) => (row[field.key] ?? "").toLowerCase().includes(q)),
    );
  }, [cowsQuery.data, search]);

  function updateField(key: SimpleCowFieldKey, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  function startEdit(row: SimpleCowRecord) {
    const next: SimpleCowFormState = { ...EMPTY_FORM };
    for (const field of SIMPLE_COW_FIELDS) {
      next[field.key] = row[field.key] ?? "";
    }
    setForm(next);
    setEditingId(row.simple_cow_id);
    setConfirmDeleteId(null);
    setError(null);
    setSuccess(null);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function cancelEdit() {
    setForm(EMPTY_FORM);
    setEditingId(null);
    setError(null);
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setSuccess(null);

    const hasValue = SIMPLE_COW_FIELDS.some((field) => form[field.key].trim().length > 0);
    if (!hasValue) {
      setError(tr("Please fill in at least one field before saving."));
      return;
    }

    setSubmitting(true);
    try {
      if (editingId) {
        await apiRequest<SimpleCowRecord>(apiRoutes.simpleCows.item(editingId), {
          method: "PATCH",
          body: form,
        });
        setSuccess(tr("Cow record updated."));
      } else {
        await apiRequest<SimpleCowRecord>(apiRoutes.simpleCows.root, {
          method: "POST",
          body: form,
        });
        setSuccess(tr("Cow record saved."));
      }
      setForm(EMPTY_FORM);
      setEditingId(null);
      await queryClient.invalidateQueries({ queryKey: ["simple-cows"] });
    } catch (err) {
      setError(err instanceof Error ? err.message : tr("Failed to save record."));
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDelete(id: string) {
    setError(null);
    setSuccess(null);
    setDeletingId(id);
    try {
      await apiRequest<void>(apiRoutes.simpleCows.item(id), {
        method: "DELETE",
      });
      if (editingId === id) {
        setForm(EMPTY_FORM);
        setEditingId(null);
      }
      setConfirmDeleteId(null);
      setSuccess(tr("Cow record deleted."));
      await queryClient.invalidateQueries({ queryKey: ["simple-cows"] });
    } catch (err) {
      setError(err instanceof Error ? err.message : tr("Failed to delete record."));
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2 rounded-[8px] border border-line bg-subtle/60 px-4 py-2.5 text-[12.5px] text-muted">
        <span>
          {tr("Standalone quick register — records here are separate from the main Herd module.")}
        </span>
        <Link href="/herd" className="font-medium text-accent hover:underline">
          {tr("Open Herd module →")}
        </Link>
      </div>
      <form onSubmit={handleSubmit} className={`${ui.card} space-y-4`}>
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3">
          <h2 className="text-[15px] font-semibold text-ink">
            {editingId ? tr("Edit Cow Information") : tr("Add Cow Information")}
          </h2>
          {editingId && (
            <button type="button" onClick={cancelEdit} className={btn("secondary", "sm")}>
              {tr("Cancel Edit")}
            </button>
          )}
        </div>

        {error && <Notice tone="error">{error}</Notice>}
        {success && <Notice tone="success">{success}</Notice>}

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {SIMPLE_COW_FIELDS.map((field) => (
            <label
              key={field.key}
              className={`${ui.label} ${field.fullWidth ? "sm:col-span-2 lg:col-span-3" : ""}`}
            >
              <span>{tr(field.label)}</span>
              {field.multiline ? (
                <textarea
                  rows={2}
                  value={form[field.key]}
                  onChange={(e) => updateField(field.key, e.target.value)}
                  placeholder={tr(field.placeholder)}
                  className={ui.textarea}
                />
              ) : (
                <input
                  type="text"
                  value={form[field.key]}
                  onChange={(e) => updateField(field.key, e.target.value)}
                  placeholder={tr(field.placeholder)}
                  className={ui.input}
                />
              )}
            </label>
          ))}
        </div>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <button type="submit" disabled={submitting} className={btn("primary", "md")}>
            {submitting ? tr("Saving…") : editingId ? tr("Update Cow") : tr("Save Cow")}
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => {
              setForm(EMPTY_FORM);
              setEditingId(null);
              setError(null);
              setSuccess(null);
            }}
            className={btn("quiet", "md")}
          >
            {tr("Clear")}
          </button>
        </div>
      </form>

      <section className="overflow-hidden rounded-[8px] border border-line bg-surface">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-line px-4 py-3">
          <div className="flex items-center gap-2">
            <h2 className="text-[14px] font-semibold text-ink">{tr("Saved Cows")}</h2>
            <span className="inline-flex items-center rounded-[4px] border border-line bg-subtle px-1.5 py-0.5 text-[11px] font-medium text-muted tabular-nums">
              {integer(filteredRows.length)}
            </span>
          </div>
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={tr("Search any field...")}
            aria-label={tr("Search saved cows")}
            className={`${ui.input} max-w-xs`}
          />
        </div>

        {cowsQuery.isLoading ? (
          <p className="p-4 text-[13px] text-muted">{tr("Loading...")}</p>
        ) : cowsQuery.isError ? (
          <div className="p-4">
            <Notice tone="error">
              {cowsQuery.error instanceof Error ? cowsQuery.error.message : tr("Could not load records.")}
            </Notice>
          </div>
        ) : filteredRows.length === 0 ? (
          <p className="p-4 text-[13px] text-muted">{tr("No cow records yet.")}</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13px]">
              <thead>
                <tr className="border-b border-line bg-subtle text-[12px] font-medium text-muted">
                  {SIMPLE_COW_FIELDS.map((field) => (
                    <th key={field.key} className="whitespace-nowrap px-3 py-2.5">
                      {tr(field.label)}
                    </th>
                  ))}
                  <th className="whitespace-nowrap px-3 py-2.5 text-right">{tr("Actions")}</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {filteredRows.map((row) => (
                  <tr key={row.simple_cow_id} className="hover:bg-wash/60 align-top">
                    {SIMPLE_COW_FIELDS.map((field) => (
                      <td key={field.key} className="max-w-[220px] whitespace-pre-wrap break-words px-3 py-2.5 text-ink">
                        {row[field.key] || "—"}
                      </td>
                    ))}
                    <td className="whitespace-nowrap px-3 py-2.5 text-right">
                      <div className="inline-flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={() => startEdit(row)}
                          className={btn("secondary", "sm")}
                        >
                          {tr("Edit")}
                        </button>
                        {confirmDeleteId === row.simple_cow_id ? (
                          <>
                            <button
                              type="button"
                              disabled={deletingId === row.simple_cow_id}
                              onClick={() => handleDelete(row.simple_cow_id)}
                              className={btn("danger", "sm")}
                            >
                              {deletingId === row.simple_cow_id ? "..." : tr("Confirm")}
                            </button>
                            <button
                              type="button"
                              onClick={() => setConfirmDeleteId(null)}
                              className={btn("quiet", "sm")}
                            >
                              {tr("Cancel")}
                            </button>
                          </>
                        ) : (
                          <button
                            type="button"
                            onClick={() => setConfirmDeleteId(row.simple_cow_id)}
                            className={btn("danger", "sm")}
                          >
                            {tr("Delete")}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
