"use client";

import { useState, type FormEvent } from "react";

import { getApiErrorMessage } from "@/lib/errors";
import { createWeightSample } from "../api/weight-sample-mutations";
import type { PoultryWeightSample } from "../types";
import { formatNumber } from "../utils/formatters";
import { readBirdWeights } from "../utils/weigh-in";

type AddWeightSampleFormProps = {
  batchId: number;
  onSuccess: (created: PoultryWeightSample) => void;
};

function toDateTimeLocal(date: Date): string {
  const localDate = new Date(date);
  localDate.setMinutes(localDate.getMinutes() - localDate.getTimezoneOffset());
  return localDate.toISOString().slice(0, 16);
}

const numberProps = { type: "number", min: 1, max: 2147483647, step: 1, className: "form-input" };
const labelClass = "grid min-w-0 gap-1 text-sm font-bold text-[var(--navy)]";

function RangeCheck({ low, high }: { low: number; high: number }) {
  if (!(low > 0 && high > 0)) return null;
  if (low > high) return <p className="mt-1 text-sm text-red-700">The lightest weight exceeds the heaviest.</p>;
  if (high < 2 * low) return null;
  return (
    <p className="mt-2 rounded-md bg-amber-50 p-2 text-sm text-amber-950">
      <strong>{formatNumber(high - low)} g apart.</strong> The heaviest reading is at least twice the lightest.
      Check both readings and the scale units before saving.
    </p>
  );
}

export function AddWeightSampleForm({ batchId, onSuccess }: AddWeightSampleFormProps) {
  const [individual, setIndividual] = useState(true);
  const [text, setText] = useState("");
  const [low, setLow] = useState(0);
  const [high, setHigh] = useState(0);
  const [serverError, setServerError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const readings = readBirdWeights(text);

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving || (individual && !readings.weights)) return;
    const form = new FormData(event.currentTarget);
    if (!individual && Boolean(low) !== Boolean(high)) {
      setServerError("Enter both lightest and heaviest weights, or leave both blank.");
      return;
    }
    const measurements = individual && readings.weights
      ? { individual_weights_g: readings.weights }
      : {
          sample_size: Number(form.get("sample_size")),
          average_weight_g: Number(form.get("average_weight_g")),
          ...(low && high ? { min_weight_g: low, max_weight_g: high } : {}),
        };
    setServerError(null);
    setSaving(true);
    try {
      const created = await createWeightSample(batchId, {
        sampled_at: new Date(String(form.get("sampled_at"))).toISOString(),
        reported_by_name: String(form.get("reported_by_name")).trim(),
        notes: String(form.get("notes")).trim(),
        ...measurements,
      });
      onSuccess(created);
    } catch (error) {
      setServerError(getApiErrorMessage(error));
      setSaving(false);
    }
  }

  return (
    <form onSubmit={onSubmit} className="grid gap-5" onChange={() => setServerError(null)}>
      <label className={labelClass}>
        Weigh time (local)
        <input type="datetime-local" name="sampled_at" required className="form-input"
          defaultValue={toDateTimeLocal(new Date())} />
        <span className="text-xs font-normal text-[var(--navy-muted)]">Age is calculated from the placement date.</span>
      </label>

      <fieldset className="grid min-w-0 gap-2">
        <legend className="mb-2 text-sm font-bold">How did you weigh the birds?</legend>
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <label className="flex items-center gap-2">
            <input type="radio" name="mode" checked={individual} onChange={() => setIndividual(true)} />
            Individual weights
          </label>
          <label className="flex items-center gap-2">
            <input type="radio" name="mode" checked={!individual} onChange={() => setIndividual(false)} />
            Average and count
          </label>
        </div>
      </fieldset>

      <fieldset hidden={!individual} disabled={!individual} className="min-w-0">
        <label className={labelClass}>
          Individual weights (g)
          <span className="text-xs font-normal text-[var(--navy-muted)]">
            Enter one reading per bird, separated by spaces or new lines. Write 1266 without a comma.
          </span>
          <textarea value={text} onChange={(event) => setText(event.target.value)} required
            className="form-input min-h-24 resize-y" placeholder="e.g. 765 810 790 825" />
        </label>
        <div aria-live="polite" className="mt-2 text-sm">
          {readings.weights ? (
            <div className="rounded-lg bg-slate-50 p-3">
              <p className="font-bold">
                {readings.weights.length} weighed · Average {formatNumber(readings.average)} g
                {readings.weights.length > 1 && ` · Range ${formatNumber(readings.low)}–${formatNumber(readings.high)} g`}
              </p>
              {readings.weights.length === 1 ? (
                <p>Enter another bird to measure spread.</p>
              ) : <RangeCheck low={readings.low} high={readings.high} />}
            </div>
          ) : text ? <p className="text-red-700">{readings.error}</p> : null}
        </div>
      </fieldset>

      <fieldset hidden={individual} disabled={individual} className="min-w-0">
        <div className="grid grid-cols-2 gap-3">
          <label className={labelClass}>Birds weighed
            <input {...numberProps} name="sample_size" required />
          </label>
          <label className={labelClass}>Average (g)
            <input {...numberProps} name="average_weight_g" required />
          </label>
          <label className={labelClass}>Lightest (g)
            <input {...numberProps} name="min_weight_g" placeholder="Optional"
              onChange={(event) => setLow(Number(event.target.value))} />
          </label>
          <label className={labelClass}>Heaviest (g)
            <input {...numberProps} name="max_weight_g" placeholder="Optional"
              onChange={(event) => setHigh(Number(event.target.value))} />
          </label>
        </div>
        <div aria-live="polite"><RangeCheck low={low} high={high} /></div>
        <p className="mt-2 text-xs text-[var(--navy-muted)]">
          Add both limits to flag a wide range. Use the measured average. The midpoint of the range can be misleading.
          Only individual readings show how many birds fall outside the usual band.
        </p>
      </fieldset>

      <label className={labelClass}>
        Reported by
        <input type="text" name="reported_by_name" className="form-input" required maxLength={200}
          placeholder="Name of person who weighed" />
      </label>
      <label className={labelClass}>
        Notes (optional)
        <textarea name="notes" className="form-input min-h-[72px] resize-y"
          placeholder="Pen, sampling areas or readings checked again" />
      </label>
      {serverError && <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-800">{serverError}</p>}
      <div className="flex justify-end border-t border-[var(--line)] pt-4">
        <button type="submit" disabled={saving || (individual && !readings.weights)}
          className="finance-button disabled:cursor-not-allowed disabled:opacity-60">
          {saving ? "Recording..." : "Record weight sample"}
        </button>
      </div>
    </form>
  );
}
