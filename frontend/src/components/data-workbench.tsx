"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { apiRequest, ApiError } from "@/lib/api";
import { ConfirmActionModal, type ConfirmModalConfig } from "@/components/confirm-modal";
import { Badge, btn, DateInput, statusTone, ui } from "@/components/ui";
import { SafeDataHistory } from "@/components/safe-data-history";
import { CowAvatar } from "@/components/cow-profile/cow-avatar";
import { isMoneyKey, isNumericKey } from "@/lib/format";
import { useI18n } from "@/lib/i18n";
import { todayInDhaka } from "@/components/workspace-date";

export { Notice } from "@/components/ui";

export type FormField = {
  name: string;
  label: string;
  type?: "text" | "date" | "number" | "select" | "textarea" | "weekdays";
  required?: boolean;
  requiredOnCreate?: boolean;
  createOnly?: boolean;
  editOnly?: boolean;
  placeholder?: string;
  min?: string;
  max?: string;
  options?: { value: string; label: string }[];
  sourcePath?: string;
  sourceValue?: string;
  sourceLabel?: string;
  step?: string;
  defaultValue?: string;
  showWhen?: { field: string; equals: string[] };
};

export type TableColumn = { key: string; label: string };
type RecordRow = Record<string, unknown>;
type LifecycleActions = {
  includeQuery: string;
  entityType: string;
  idKey: string;
  isInactive: (row: RecordRow) => boolean;
  archiveBody?: (row: RecordRow) => Record<string, unknown>;
  archiveLabel?: string;
  restoreBody: (row: RecordRow) => Record<string, unknown>;
  restoreLabel?: (row: RecordRow) => string;
};

type DataWorkbenchProps = {
  title: string;
  singularLabel?: string;
  description: string;
  path: string;
  columns: TableColumn[];
  fields: FormField[];
  query?: string;
  onRows?: (rows: RecordRow[]) => void;
  emptyMessage?: string;
  rowHref?: (row: RecordRow) => string | undefined;
  buildBody?: (values: Record<string, string>, editing: RecordRow | null) => Record<string, unknown>;
  hydrateEditValues?: (row: RecordRow) => Record<string, string>;
  validateForm?: (
    values: Record<string, string>,
    editing: RecordRow | null
  ) => { message?: string; fieldErrors?: Record<string, string> } | null;
  showCreate?: boolean;
  addLabel?: string;
  rowActions?: (row: RecordRow) => React.ReactNode;
  updatePath?: (row: RecordRow) => string;
  deletePath?: (row: RecordRow) => string;
  deleteLabel?: string;
  deleteConfirmMode?: "confirm" | "reason";
  deleteConfirmTitle?: string;
  deleteConfirmDescription?: string;
  onDelete?: (row: RecordRow, reason?: string) => void | Promise<void>;
  lifecycle?: LifecycleActions;
  refreshKey?: string | number;
  invalidateKeys?: readonly (readonly unknown[])[];
};

const weekdays = [
  { value: "0", label: "Monday", bn: "সোমবার" },
  { value: "1", label: "Tuesday", bn: "মঙ্গলবার" },
  { value: "2", label: "Wednesday", bn: "বুধবার" },
  { value: "3", label: "Thursday", bn: "বৃহস্পতিবার" },
  { value: "4", label: "Friday", bn: "শুক্রবার" },
  { value: "5", label: "Saturday", bn: "শনিবার" },
  { value: "6", label: "Sunday", bn: "রবিবার" },
];

export function DataWorkbench({
  title,
  singularLabel,
  description,
  path,
  columns,
  fields,
  query = "",
  onRows,
  emptyMessage = "No records yet.",
  rowHref,
  buildBody,
  hydrateEditValues,
  validateForm,
  showCreate = true,
  addLabel,
  rowActions,
  updatePath,
  deletePath,
  deleteLabel,
  deleteConfirmMode,
  deleteConfirmTitle,
  deleteConfirmDescription,
  onDelete,
  lifecycle,
  refreshKey = 0,
  invalidateKeys,
}: DataWorkbenchProps) {
  const { lang, tr, money, num, integer, date: fmtDate, enumLabel, daysOnFarm, age: fmtAge } = useI18n();
  const [values, setValues] = useState<Record<string, string>>({});
  const [remoteOptions, setRemoteOptions] = useState<
    Record<string, { value: string; label: string }[]>
  >({});
  const [saving, setSaving] = useState(false);
  const [formOpen, setFormOpen] = useState(false);
  const [error, setError] = useState("");
  const [fieldErrors, setFieldErrors] = useState<Record<string, string>>({});
  const [notice, setNotice] = useState("");
  const [editing, setEditing] = useState<RecordRow | null>(null);
  const [showInactive, setShowInactive] = useState(false);
  const [confirmModal, setConfirmModal] = useState<ConfirmModalConfig | null>(null);
  const [todayMs] = useState(() => new Date(`${todayInDhaka()}T00:00:00Z`).getTime());
  const queryClient = useQueryClient();

  const sourceSignature = fields
    .filter((field) => field.sourcePath)
    .map((field) => `${field.sourcePath}:${field.sourceValue ?? "id"}:${field.sourceLabel ?? "name"}`)
    .join("|");

  const sourceFields = useMemo(
    () => fields.filter((field) => field.sourcePath),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [sourceSignature]
  );

  const effectiveQuery = [query, showInactive ? lifecycle?.includeQuery : ""].filter(Boolean).join("&");
  const queryKey = useMemo(
    () => ["data-workbench", path, effectiveQuery, refreshKey] as const,
    [path, effectiveQuery, refreshKey]
  );
  const rowsQuery = useQuery({
    queryKey,
    queryFn: async () => {
      const data = await apiRequest<unknown>(effectiveQuery ? `${path}?${effectiveQuery}` : path);
      return Array.isArray(data) ? (data as RecordRow[]) : [];
    },
    staleTime: 60_000,
    refetchOnWindowFocus: false,
  });

  const rows = useMemo(() => rowsQuery.data ?? [], [rowsQuery.data]);
  const loading = rowsQuery.isLoading;

  const visibleFields = fields.filter(
    (field) =>
      (!field.createOnly || editing === null) &&
      (!field.editOnly || editing !== null) &&
      (!field.showWhen ||
        field.showWhen.equals.includes(values[field.showWhen.field] ?? field.defaultValue ?? ""))
  );

  useEffect(() => {
    onRows?.(rows);
  }, [rows, onRows]);

  const loadRows = useCallback(async () => {
    setError("");
    try {
      await queryClient.invalidateQueries({ queryKey: ["data-workbench", path] });
      await queryClient.invalidateQueries({ queryKey: ["dashboard"] });
      if (invalidateKeys?.length) {
        await Promise.all(
          invalidateKeys.map((key) => queryClient.invalidateQueries({ queryKey: key }))
        );
      }
    } catch (cause) {
      setError(errorText(cause));
    }
  }, [queryClient, path, invalidateKeys]);

  useEffect(() => {
    const sources = [
      ...new Set(sourceFields.flatMap((field) => (field.sourcePath ? [field.sourcePath] : []))),
    ];
    if (sources.length === 0) return;
    let cancelled = false;
    async function loadOptions() {
      const entries = await Promise.all(
        sources.map(async (sourcePath) => {
          try {
            const list = await apiRequest<unknown>(sourcePath);
            const sourceField = sourceFields.find((field) => field.sourcePath === sourcePath);
            const valueKey = sourceField?.sourceValue ?? "id";
            const labelKey = sourceField?.sourceLabel ?? "name";
            const options = Array.isArray(list)
              ? list
                  .map((item) => {
                    const row = item as RecordRow;
                    const value = row[valueKey];
                    if (value === undefined || value === null) return null;
                    return { value: String(value), label: String(row[labelKey] ?? value) };
                  })
                  .filter((option): option is { value: string; label: string } => option !== null)
              : [];
            return [sourcePath, options] as const;
          } catch {
            return [sourcePath, []] as const;
          }
        })
      );
      if (!cancelled) setRemoteOptions(Object.fromEntries(entries));
    }
    void loadOptions();
    return () => {
      cancelled = true;
    };
  }, [sourceFields]);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaving(true);
    setError("");
    setFieldErrors({});
    setNotice("");

    const nextErrors: Record<string, string> = {};
    for (const field of visibleFields) {
      const value = (values[field.name] ?? field.defaultValue ?? "").trim();
      if (!value && (field.required || (field.requiredOnCreate && !editing))) {
        nextErrors[field.name] = `${tr(field.label)} ${tr("is required.", "প্রয়োজন।")}`;
      }
    }
    if (Object.keys(nextErrors).length > 0) {
      setFieldErrors(nextErrors);
      setError(tr("Please fill in all required fields highlighted below."));
      setSaving(false);
      return;
    }

    if (validateForm) {
      const customValidation = validateForm(values, editing);
      if (customValidation) {
        if (customValidation.fieldErrors) setFieldErrors(customValidation.fieldErrors);
        setError(
          customValidation.message ?? tr("Please fill in all required fields highlighted below.")
        );
        setSaving(false);
        return;
      }
    }

    let body: Record<string, unknown>;
    if (buildBody) {
      body = buildBody(values, editing);
    } else {
      body = {};
      for (const field of visibleFields) {
        const value = (values[field.name] ?? field.defaultValue ?? "").trim();
        if (field.type === "weekdays") {
          body[field.name] = value ? value.split(",").filter(Boolean).map(Number) : [];
          continue;
        }
        if (!value) continue;
        if (field.name === "is_archived" || field.name === "gives_milk") {
          body[field.name] = value === "true";
        } else {
          body[field.name] = field.type === "number" ? Number(value) : value;
        }
      }
    }

    try {
      await apiRequest(editing && updatePath ? updatePath(editing) : path, {
        method: editing ? "PATCH" : "POST",
        body,
      });
      setValues({});
      setFieldErrors({});
      setEditing(null);
      setNotice(editing ? tr("Changes saved.") : tr("Saved successfully."));
      setFormOpen(false);
      await loadRows();
    } catch (cause) {
      setError(errorText(cause));
    } finally {
      setSaving(false);
    }
  }

  function startEdit(row: RecordRow) {
    setEditing(row);
    const baseValues = Object.fromEntries(
      fields.map((field) => [field.name, row[field.name] == null ? "" : String(row[field.name])])
    );
    setValues(hydrateEditValues ? { ...baseValues, ...hydrateEditValues(row) } : baseValues);
    setNotice("");
    setError("");
    setFieldErrors({});
    setFormOpen(true);
  }

  const itemNoun = singularLabel ?? title;

  function requestDelete(row: RecordRow) {
    setError("");
    const mode = deleteConfirmMode ?? (deleteLabel === "Void" ? "reason" : "confirm");
    const labelText = deleteLabel ?? tr("Delete");
    setConfirmModal({
      title:
        deleteConfirmTitle ??
        (mode === "reason"
          ? tr(`Void ${itemNoun.toLowerCase()}?`, `${tr(itemNoun)} বাতিল করবেন?`)
          : deleteLabel === "Archive"
            ? tr(`Archive ${itemNoun.toLowerCase()}?`, `${tr(itemNoun)} আর্কাইভ করবেন?`)
            : tr(`Remove ${itemNoun.toLowerCase()}?`, `${tr(itemNoun)} অপসারণ করবেন?`)),
      description: deleteConfirmDescription,
      mode,
      confirmLabel: tr(labelText),
      tone: "danger",
      reasonLabel: tr("Reason for voiding"),
      onConfirm: async (reason) => {
        if (onDelete) {
          await onDelete(row, reason);
          setNotice(
            mode === "reason"
              ? tr("Record voided.", "রেকর্ড বাতিল করা হয়েছে।")
              : deleteLabel === "Archive"
                ? tr("Record archived.")
                : tr("Record removed.", "রেকর্ড অপসারণ করা হয়েছে।")
          );
          await loadRows();
          return;
        }
        if (deletePath) {
          await apiRequest(deletePath(row), { method: "DELETE" });
          setNotice(tr("Record removed.", "রেকর্ড অপসারণ করা হয়েছে।"));
          await loadRows();
        }
      },
    });
  }

  function requestArchive(row: RecordRow) {
    if (!lifecycle?.archiveBody || !updatePath) return;
    setConfirmModal({
      title: tr(`Archive ${itemNoun.toLowerCase()}?`, `${tr(itemNoun)} আর্কাইভ করবেন?`),
      mode: "confirm",
      confirmLabel: tr(lifecycle.archiveLabel ?? "Archive"),
      tone: "danger",
      onConfirm: async () => {
        await apiRequest(updatePath(row), {
          method: "PATCH",
          body: lifecycle.archiveBody!(row),
        });
        setNotice(tr("Record archived."));
        await loadRows();
      },
    });
  }

  async function restoreRow(row: RecordRow) {
    if (!lifecycle || !updatePath) return;
    setError("");
    setNotice("");
    try {
      await apiRequest(updatePath(row), { method: "PATCH", body: lifecycle.restoreBody(row) });
      setNotice(tr("Record restored."));
      await loadRows();
    } catch (cause) {
      setError(errorText(cause));
    }
  }

  function formatCell(value: unknown, key: string, row: RecordRow): string {
    if (key === "days_on_farm") {
      if (value !== null && value !== undefined && value !== "" && !Number.isNaN(Number(value))) {
        return daysOnFarm(value);
      }
      if (typeof row.acquisition_date === "string" && row.acquisition_date) {
        const acqMs = new Date(`${row.acquisition_date}T00:00:00Z`).getTime();
        if (!Number.isNaN(acqMs)) {
          return daysOnFarm(Math.max(0, Math.round((todayMs - acqMs) / 86_400_000)));
        }
      }
      return "—";
    }
    if (value === null || value === undefined || value === "") return "—";
    if (typeof value === "boolean") return value ? tr("Yes") : tr("No");
    if (key === "weekly_holidays" && Array.isArray(value)) {
      return value.length
        ? value
            .map((day) => {
              const wd = weekdays[Number(day)];
              return wd ? (lang === "bn" ? wd.bn : wd.label) : String(day);
            })
            .join(", ")
        : tr("None");
    }
    if (typeof value === "object") return Array.isArray(value) ? `${integer(value.length)} ${tr("items", "টি")}` : "—";
    if (key === "age") {
      return fmtAge(String(value));
    }
    if (/_date$/i.test(key) || key === "pay_month") {
      return fmtDate(String(value));
    }
    if (isMoneyKey(key) && !Number.isNaN(Number(value))) {
      return money(value);
    }
    if (isNumericKey(key) && !Number.isNaN(Number(value))) {
      return num(value);
    }
    if (
      /^(category|cow_type|age_group|breed|sex|status|outcome|decision|customer_type|charge_type|record_type|method|price_basis|housing_type|category_group|acquisition_type)$/i.test(
        key
      )
    ) {
      return enumLabel(value);
    }
    return String(value).replaceAll("_", " ");
  }

  const defaultAddLabel = tr(`+ Add ${itemNoun}`, `+ ${tr(itemNoun)} যোগ করুন`);
  const toggleLabel = formOpen ? tr("Close form") : addLabel ? tr(addLabel) : defaultAddLabel;
  const hasActionsCol = Boolean(rowActions || updatePath || deletePath || onDelete || lifecycle);

  return (
    <section className="rounded-[8px] border border-line bg-surface p-4 space-y-3.5">
      {/* Header Row */}
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-[15px] font-semibold text-ink">{tr(title)}</h2>
          <p className="mt-0.5 text-[12px] text-muted">{tr(description)}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {lifecycle ? (
            <label className="flex items-center gap-2 text-xs text-muted cursor-pointer">
              <input
                type="checkbox"
                checked={showInactive}
                onChange={(event) => setShowInactive(event.target.checked)}
              />
              {tr("Show archived and voided")}
            </label>
          ) : null}
          <button
            type="button"
            onClick={() => void loadRows()}
            className={btn("secondary", "sm")}
          >
            {tr("Refresh")}
          </button>
          {showCreate && (
            <button
              type="button"
              onClick={() => {
                setFormOpen((open) => !open);
                setEditing(null);
                setValues({});
                setError("");
                setFieldErrors({});
              }}
              className={btn("primary", "sm")}
            >
              {toggleLabel}
            </button>
          )}
        </div>
      </div>

      {error && (
        <div role="alert" className="rounded-[6px] border border-warn/30 bg-warn-soft p-3 text-[13px] text-warn">
          {error}
        </div>
      )}
      {notice && (
        <div role="status" className="rounded-[6px] border border-accent/30 bg-accent-soft p-3 text-[13px] text-accent">
          {notice}
        </div>
      )}

      {/* Inset Form Panel */}
      {formOpen && (
        <form
          onSubmit={submit}
          noValidate
          className="@container rounded-[6px] border border-line bg-subtle p-4 space-y-3.5"
        >
          <h3 className="text-[13px] font-semibold text-ink">
            {editing
              ? tr(`Edit ${itemNoun}`, `${tr(itemNoun)} সম্পাদনা`)
              : tr(`New ${itemNoun}`, `নতুন ${tr(itemNoun)}`)}
          </h3>
          <div className="grid gap-3 @lg:grid-cols-2 @3xl:grid-cols-3">
            {visibleFields.map((field) => {
              const fieldOptions =
                field.options ?? (field.sourcePath ? remoteOptions[field.sourcePath] ?? [] : []);
              const required = field.required || (field.requiredOnCreate && !editing);
              if (field.type === "weekdays") {
                const selectedDays = (values[field.name] ?? field.defaultValue ?? "")
                  .split(",")
                  .filter(Boolean);
                return (
                  <fieldset key={field.name} className="text-[12px] font-medium text-ink @lg:col-span-2 @3xl:col-span-3">
                    <legend className="mb-2">{tr(field.label)}</legend>
                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4 xl:grid-cols-7">
                      {weekdays.map((day) => (
                        <label key={day.value} className="flex items-center gap-2 rounded-[5px] border border-line bg-surface px-2.5 py-2 font-normal cursor-pointer">
                          <input
                            type="checkbox"
                            checked={selectedDays.includes(day.value)}
                            onChange={(event) =>
                              setValues((current) => {
                                const selected = new Set((current[field.name] ?? "").split(",").filter(Boolean));
                                if (event.target.checked) selected.add(day.value);
                                else selected.delete(day.value);
                                return {
                                  ...current,
                                  [field.name]: [...selected].sort((a, b) => Number(a) - Number(b)).join(","),
                                };
                              })
                            }
                          />
                          {lang === "bn" ? day.bn : day.label}
                        </label>
                      ))}
                    </div>
                    <p className="mt-1.5 text-[11px] font-normal text-muted">
                      {tr(
                        "Choose this worker’s regular weekly holidays. Holiday dates are excluded from attendance and salary deductions.",
                        "কর্মীর সাপ্তাহিক ছুটির দিন নির্বাচন করুন। ছুটির দিন উপস্থিতি ও বেতন কর্তন থেকে বাদ থাকবে।"
                      )}
                    </p>
                  </fieldset>
                );
              }
              return (
                <label
                  key={field.name}
                  className={`text-[12px] font-medium text-ink ${
                    field.type === "textarea" ? "@lg:col-span-2 @3xl:col-span-3" : ""
                  }`}
                >
                  <span className="block mb-1">
                    {tr(field.label)}
                    {required && <span className="ml-1 text-warn">*</span>}
                  </span>
                  {field.type === "select" ? (
                    <select
                      required={required}
                      aria-invalid={Boolean(fieldErrors[field.name])}
                      value={values[field.name] ?? field.defaultValue ?? ""}
                      onChange={(event) => {
                        setFieldErrors((prev) => {
                          if (!prev[field.name]) return prev;
                          const copy = { ...prev };
                          delete copy[field.name];
                          return copy;
                        });
                        setValues((current) => {
                          const next = { ...current, [field.name]: event.target.value };
                          if (field.name === "acquisition_type") {
                            next.supplier_id = "";
                            next.dam_id = "";
                            next.sire_id = "";
                            if (event.target.value === "born_on_farm") {
                              next.purchase_price = "";
                              if (current.birth_date) {
                                next.acquisition_date = current.birth_date;
                              }
                            }
                          }
                          if (field.name === "source_mode") {
                            if (event.target.value === "sire") {
                              next.semen_code = "";
                              next.semen_provider = "";
                            } else {
                              next.sire_id = "";
                            }
                          }
                          return next;
                        });
                      }}
                      className={`${ui.select} ${fieldErrors[field.name] ? "border-warn" : ""}`}
                    >
                      <option value="">
                        {tr(`Choose ${field.label.toLowerCase()}`, `${tr(field.label)} নির্বাচন করুন`)}
                      </option>
                      {fieldOptions.map((option) => (
                        <option key={option.value} value={option.value}>
                          {field.options ? tr(option.label) : option.label}
                        </option>
                      ))}
                    </select>
                  ) : field.type === "textarea" ? (
                    <textarea
                      rows={3}
                      required={required}
                      aria-invalid={Boolean(fieldErrors[field.name])}
                      placeholder={field.placeholder ? tr(field.placeholder) : undefined}
                      value={values[field.name] ?? field.defaultValue ?? ""}
                      onChange={(event) => {
                        setFieldErrors((prev) => {
                          if (!prev[field.name]) return prev;
                          const copy = { ...prev };
                          delete copy[field.name];
                          return copy;
                        });
                        setValues((current) => ({
                          ...current,
                          [field.name]: event.target.value,
                        }));
                      }}
                      className={`${ui.textarea} ${fieldErrors[field.name] ? "border-warn" : ""}`}
                    />
                  ) : field.type === "date" ? (
                    <DateInput
                      required={required}
                      min={field.min}
                      max={field.max}
                      ariaInvalid={Boolean(fieldErrors[field.name])}
                      value={values[field.name] ?? field.defaultValue ?? ""}
                      onChange={(nextIso) => {
                        setFieldErrors((prev) => {
                          if (!prev[field.name]) return prev;
                          const copy = { ...prev };
                          delete copy[field.name];
                          return copy;
                        });
                        setValues((current) => {
                          const next = { ...current, [field.name]: nextIso };
                          if (
                            field.name === "birth_date" &&
                            current.acquisition_type === "born_on_farm" &&
                            nextIso
                          ) {
                            next.acquisition_date = nextIso;
                          }
                          return next;
                        });
                      }}
                      className={fieldErrors[field.name] ? "border-warn" : ""}
                    />
                  ) : (
                    <input
                      type={field.type ?? "text"}
                      min={field.min ?? (field.type === "number" ? "0" : undefined)}
                      max={field.max}
                      step={field.step ?? (field.type === "number" ? "0.01" : undefined)}
                      required={required}
                      aria-invalid={Boolean(fieldErrors[field.name])}
                      placeholder={field.placeholder ? tr(field.placeholder) : undefined}
                      value={values[field.name] ?? field.defaultValue ?? ""}
                      onChange={(event) => {
                        setFieldErrors((prev) => {
                          if (!prev[field.name]) return prev;
                          const copy = { ...prev };
                          delete copy[field.name];
                          return copy;
                        });
                        setValues((current) => ({
                          ...current,
                          [field.name]: event.target.value,
                        }));
                      }}
                      className={`${ui.input} ${fieldErrors[field.name] ? "border-warn" : ""}`}
                    />
                  )}
                  {fieldErrors[field.name] && (
                    <span className="mt-1 block text-[11px] font-medium text-warn">
                      {fieldErrors[field.name]}
                    </span>
                  )}
                </label>
              );
            })}
          </div>
          <div className="flex justify-end gap-2 pt-1">
            <button
              type="button"
              onClick={() => {
                setFormOpen(false);
                setEditing(null);
                setValues({});
                setError("");
                setFieldErrors({});
              }}
              className={btn("secondary", "sm")}
            >
              {tr("Cancel")}
            </button>
            <button disabled={saving} className={btn("primary", "sm")}>
              {saving ? tr("Saving…") : editing ? tr("Save changes") : tr("Save record")}
            </button>
          </div>
        </form>
      )}

      {/* Table Container */}
      <div className="overflow-x-auto rounded-[6px] border border-line">
        <table className="w-full text-left border-collapse">
          <thead>
            <tr className="border-b border-line bg-subtle">
              {columns.map((column) => {
                const minWidthClass =
                  column.key === "status"
                    ? "min-w-[105px]"
                    : /^(void_reason|description|notes)$/i.test(column.key)
                      ? "min-w-[140px]"
                      : "";
                return (
                  <th
                    key={column.key}
                    className={`px-3.5 py-2.5 text-[12px] font-medium text-muted whitespace-nowrap ${minWidthClass} ${
                      isNumericKey(column.key) ? "text-right" : ""
                    }`}
                  >
                    {tr(column.label)}
                  </th>
                );
              })}
              {hasActionsCol && (
                <th className="sticky right-0 z-10 border-l border-line bg-subtle px-3.5 py-2.5 text-[12px] font-medium text-muted whitespace-nowrap text-right shadow-[-6px_0_10px_-8px_rgba(0,0,0,0.2)]">
                  {tr("Actions")}
                </th>
              )}
            </tr>
          </thead>
          <tbody className="divide-y divide-line text-[13.5px]">
            {loading ? (
              Array.from({ length: 4 }).map((_, index) => (
                <tr key={`skeleton-${index}`} className="animate-pulse">
                  {columns.map((column) => (
                    <td key={column.key} className="px-3.5 py-2.5 whitespace-nowrap">
                      <div className="h-4 w-20 rounded-[4px] bg-line/60" />
                    </td>
                  ))}
                  {hasActionsCol && (
                    <td className="px-3.5 py-2.5 whitespace-nowrap text-right">
                      <div className="ml-auto h-4 w-14 rounded-[4px] bg-line/60" />
                    </td>
                  )}
                </tr>
              ))
            ) : rows.length === 0 ? (
              <tr>
                <td
                  colSpan={columns.length + (hasActionsCol ? 1 : 0)}
                  className="px-4 py-10 text-center text-[13px] text-muted"
                >
                  {tr(emptyMessage)}
                </td>
              </tr>
            ) : (
              rows.map((row, index) => {
                const rowKey = String(
                  row.id ??
                    row.cow_id ??
                    row.expense_id ??
                    row.evaluation_id ??
                    row.health_id ??
                    row.breeding_id ??
                    row.milk_id ??
                    row.invoice_id ??
                    row.worker_id ??
                    row.payment_id ??
                    row.advance_id ??
                    row.feeding_id ??
                    row.stock_entry_id ??
                    index
                );
                return (
                  <tr key={rowKey} className="group hover:bg-wash transition-colors">
                    {columns.map((column, columnIndex) => {
                      const href = rowHref?.(row);
                      const rawValue = row[column.key];
                      const numeric = isNumericKey(column.key);
                      const isBadgeCol =
                        /^(status|outcome|decision)$/i.test(column.key) ||
                        column.key === "is_profitable";
                      const minWidthClass =
                        column.key === "status"
                          ? "min-w-[105px]"
                          : /^(void_reason|description|notes)$/i.test(column.key)
                            ? "min-w-[140px]"
                            : "";

                      let content: React.ReactNode;
                      if (column.key === "is_profitable") {
                        const profitable = Boolean(rawValue);
                        content = (
                          <Badge tone={profitable ? "good" : "bad"}>
                            {profitable ? tr("Profitable") : tr("Not profitable", "লাভজনক নয়")}
                          </Badge>
                        );
                      } else if (isBadgeCol && rawValue != null && rawValue !== "") {
                        content = (
                          <Badge tone={statusTone(rawValue)}>
                            {formatCell(rawValue, column.key, row)}
                          </Badge>
                        );
                      } else {
                        const formatted = formatCell(rawValue, column.key, row);
                        if (columnIndex === 0 && href) {
                          content = (
                            <Link href={href} className="inline-flex items-center gap-2.5 font-medium text-accent hover:underline">
                              {typeof row.cow_id === "string" && column.key === "current_tag_number" ? (
                                <CowAvatar
                                  cowId={row.cow_id}
                                  tag={String(rawValue ?? "")}
                                  profilePictureUrl={
                                    typeof row.profile_picture_url === "string"
                                      ? row.profile_picture_url
                                      : null
                                  }
                                  size="sm"
                                />
                              ) : null}
                              <span>{formatted}</span>
                            </Link>
                          );
                        } else {
                          content = formatted;
                        }
                      }

                      return (
                        <td
                          key={column.key}
                          className={`px-3.5 py-2.5 whitespace-nowrap text-ink ${minWidthClass} ${
                            numeric ? "text-right tabular-nums font-mono-normal" : ""
                          }`}
                        >
                          {content}
                        </td>
                      );
                    })}
                    {hasActionsCol && (
                      <td className="sticky right-0 z-10 border-l border-line bg-surface px-3.5 py-2.5 whitespace-nowrap text-right shadow-[-6px_0_10px_-8px_rgba(0,0,0,0.2)]">
                        <div className="flex items-center justify-end gap-2.5 text-[12px]">
                          {rowActions?.(row)}
                          {lifecycle && lifecycle.isInactive(row) && updatePath ? (
                            <button
                              type="button"
                              onClick={() => void restoreRow(row)}
                              className="font-medium text-accent hover:underline cursor-pointer"
                            >
                              {tr(lifecycle.restoreLabel?.(row) ?? "Restore")}
                            </button>
                          ) : null}
                          {lifecycle && lifecycle.archiveBody && !lifecycle.isInactive(row) && updatePath ? (
                            <button
                              type="button"
                              onClick={() => requestArchive(row)}
                              className="font-medium text-muted hover:underline cursor-pointer"
                            >
                              {tr(lifecycle.archiveLabel ?? "Archive")}
                            </button>
                          ) : null}
                          {updatePath && (
                            <button
                              type="button"
                              onClick={() => startEdit(row)}
                              className="font-medium text-accent hover:underline cursor-pointer"
                            >
                              {tr("Edit")}
                            </button>
                          )}
                          {(deletePath || (onDelete && !(lifecycle?.isInactive(row)))) && (
                            <button
                              type="button"
                              onClick={() => requestDelete(row)}
                              className="font-medium text-warn hover:underline cursor-pointer"
                            >
                              {tr(deleteLabel ?? "Delete")}
                            </button>
                          )}
                          {lifecycle ? (
                            <SafeDataHistory
                              entityType={lifecycle.entityType}
                              entityId={String(row[lifecycle.idKey] ?? "")}
                              entityLabel={
                                String(
                                  row.current_tag_number ??
                                    row.invoice_number ??
                                    row.name ??
                                    row.evaluation_date ??
                                    row.report_date ??
                                    row.seed_date ??
                                    row.record_date ??
                                    row.expense_date ??
                                    row.feeding_date ??
                                    row.advance_date ??
                                    ""
                                ).trim() || undefined
                              }
                            />
                          ) : null}
                        </div>
                      </td>
                    )}
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <ConfirmActionModal config={confirmModal} onClose={() => setConfirmModal(null)} />
    </section>
  );
}

function errorText(cause: unknown) {
  if (cause instanceof ApiError) return cause.message;
  if (cause instanceof TypeError)
    return "Could not reach the API. Check that the backend is running.";
  return "Something went wrong. Your form data is still here; please try again.";
}
