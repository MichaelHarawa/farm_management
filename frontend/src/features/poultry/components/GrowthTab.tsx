"use client";

import { useState } from "react";
import { MobileRecordList } from "@/components/ui/MobileRecordList";
import { PaginatedTableBody } from "@/components/ui/PaginatedTableBody";
import { formatNumber } from "../utils/formatters";
import type {
  GrowthSeverity, PoultryBatch, WeightSamplesResponse, WeightSampleStatus, WeightSpread,
} from "../types";

type GrowthTabProps = {
  batch: PoultryBatch;
  weightSamplesResp: WeightSamplesResponse | null;
  onWeighIn: () => void;
  notice: string;
  refreshSamples: () => Promise<void>;
};

const farmTime = new Intl.DateTimeFormat("en-GB", {
  day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit",
  timeZone: "Africa/Blantyre",
});

function rangeText(spread: WeightSpread | null) {
  return spread ? `${formatNumber(spread.min_g)}–${formatNumber(spread.max_g)} g` : "—";
}

function percent(value: number | null | undefined) {
  return value == null ? "—" : `${formatNumber(value)}%`;
}

function Badge({ severity, spread }: { severity: GrowthSeverity; spread: WeightSpread | null }) {
  const limited = severity === "ok" && spread?.cv_percent == null;
  return (
    <span className={`inline-flex rounded-full px-3 py-1 text-xs font-extrabold uppercase tracking-wide ${
      limited ? "bg-slate-100 text-slate-700" : severityBadgeClass(severity)
    }`}>
      {limited ? "Limited data" : severity === "action" ? "Action needed" : severity}
    </span>
  );
}

function Readings({ weights, spread }: { weights?: number[] | null; spread: WeightSpread | null }) {
  const [open, setOpen] = useState(false);
  if (!weights?.length) return null;
  const sorted = open ? weights.map((grams, index) => ({ grams, position: index + 1 }))
    .sort((a, b) => a.grams - b.grams) : [];
  return (
    <details className="mt-2 text-sm" onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary className="cursor-pointer font-bold text-[var(--navy)]">Individual readings ({weights.length})</summary>
      <p className="mt-2 text-xs text-slate-600">Numbers refer to entry order. Light and heavy are relative to the sample average.</p>
      <ul className="mt-2 flex max-h-48 flex-wrap gap-1.5 overflow-auto text-xs tabular-nums">
        {sorted.map(({ grams, position }, index) => {
          const light = index < (spread?.below_count ?? 0);
          const heavy = index >= sorted.length - (spread?.above_count ?? 0);
          return (
            <li key={position} className={`rounded-md p-2 ${light ? "bg-amber-100 text-amber-950" :
              heavy ? "bg-blue-100 text-blue-950" : "bg-slate-100 text-slate-700"}`}>
              #{position} · <strong>{formatNumber(grams)} g</strong>{light ? " · Light" : heavy ? " · Heavy" : ""}
            </li>
          );
        })}
      </ul>
    </details>
  );
}

function Distribution({ spread, count }: { spread: WeightSpread | null; count: number }) {
  if (!spread) {
    return <p className="mt-3 text-sm text-slate-600">
      {count === 1 ? "One bird was weighed. Spread cannot be measured." : "Only an average was recorded. The range and uniformity are unknown."}
    </p>;
  }
  const groups = [
    { name: "Light", count: spread.below_count, color: "bg-amber-500" },
    { name: "Within ±10%", count: spread.within_count, color: "bg-emerald-700" },
    { name: "Heavy", count: spread.above_count, color: "bg-blue-500" },
  ];
  return (
    <>
      <dl className="mt-3 flex flex-wrap gap-x-6 gap-y-3 text-sm">
        <div><dt>Range</dt><dd className="text-lg font-extrabold">{rangeText(spread)}</dd></div>
        <div><dt>Median</dt><dd className="text-lg font-extrabold">{spread.median_g == null ? "—" : `${formatNumber(spread.median_g)} g`}</dd></div>
        <div><dt>Variation (CV)</dt><dd className="text-lg font-extrabold">{percent(spread.cv_percent)}</dd></div>
      </dl>
      {spread.uniformity_percent == null ? (
        <p className="mt-3 text-sm text-slate-600">Only the average and limits were recorded. The number of light or heavy birds is unknown.</p>
      ) : (
        <div className="mt-4 border-t border-[var(--line)] pt-3 text-sm">
          <p><strong>{percent(spread.uniformity_percent)} uniformity</strong> · {spread.within_count} of {count} within 10% of the average</p>
          <div aria-hidden="true" className="my-3 flex h-3 overflow-hidden rounded-full">
            {groups.map((group) => (
              <div key={group.name} className={group.color} style={{ width: `${100 * (group.count ?? 0) / count}%` }} />
            ))}
          </div>
          <div className="flex flex-wrap justify-between gap-2 text-xs">
            {groups.map((group) => (
              <span key={group.name} className="inline-flex items-center gap-1.5">
                <span className={`size-2 rounded-full ${group.color}`} />
                {group.name} <strong>{group.count}</strong>
              </span>
            ))}
          </div>
          {spread.over_15_pct_below_target_count != null && (
            <p className="mt-3"><strong>{spread.over_15_pct_below_target_count} of {count}</strong> weighed more than 15% below the age target.</p>
          )}
        </div>
      )}
    </>
  );
}

function LatestSample({ status, weights }: {
  status: NonNullable<WeightSampleStatus>; weights?: number[] | null;
}) {
  return (
    <section className="grid gap-5 rounded-xl border border-[var(--line)] bg-white p-4 sm:p-5 lg:grid-cols-2">
      <div>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h4 className="font-extrabold">Latest weigh-in</h4>
          <Badge severity={status.severity} spread={status.spread} />
        </div>
        <p className="mt-1 text-sm text-slate-600">
          {farmTime.format(new Date(status.sampled_at))} · Day {status.age_in_days} · {status.sample_size} weighed
        </p>
        <p className="mt-3 text-sm">
          <strong className="text-2xl tracking-tight">{formatNumber(status.average_weight_g)} g</strong> average
          {status.target_weight_g != null && ` · Target ${formatNumber(status.target_weight_g)} g (${percent(status.deviation_percent)})`}
        </p>
        <p className="mt-3 text-sm font-bold">{status.message}</p>
        <ul className="mt-2 list-disc space-y-1 pl-5 text-sm leading-5 text-slate-600">
          {status.recommended_actions.map((action) => <li key={action}>{action}</li>)}
        </ul>
      </div>
      <div className="border-t border-[var(--line)] pt-4 lg:border-t-0 lg:border-l lg:pt-0 lg:pl-5">
        <h4 className="font-extrabold">Weight spread</h4>
        <Distribution spread={status.spread} count={status.sample_size} />
        <Readings weights={weights} spread={status.spread} />
      </div>
    </section>
  );
}

export function GrowthTab({ batch, weightSamplesResp, onWeighIn, notice, refreshSamples }: GrowthTabProps) {
  const status = weightSamplesResp?.latest_status;
  const series = [...(weightSamplesResp?.series ?? [])].reverse();
  const weights = new Map(weightSamplesResp?.samples.map((sample) => [sample.id, sample.individual_weights_g]));
  const strain = weightSamplesResp?.strain ?? batch.broiler_strain;
  const canRecord = ["active", "mature", "selling"].includes(batch.status);

  return (
    <div className="mt-6 grid gap-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-xl font-extrabold tracking-tight">
          Weigh-ins {batch.bird_type === "broilers" && `· ${formatLabelStrain(strain || "ross308")}`}
        </h3>
        {canRecord && (
          <button type="button" onClick={onWeighIn}
            className="min-h-11 rounded-xl bg-[#151f36] px-4 py-2 text-xs font-extrabold uppercase tracking-wider text-white hover:bg-[#22345f]">
            Record weigh-in
          </button>
        )}
      </div>
      {notice && <p role="status" className="text-sm">{notice}</p>}
      {!weightSamplesResp ? (
        <div className="text-sm">
          {!notice && "Weigh-ins are unavailable. "}
          <button type="button" className="font-bold underline" onClick={refreshSamples}>Reload weigh-ins</button>
        </div>
      ) : !status ? (
        <p className="rounded-lg border border-dashed border-[var(--line)] bg-white/60 p-5 text-sm">
          No weigh-ins yet. Record individual weights to check how evenly the birds are growing.
        </p>
      ) : (
        <>
          <LatestSample key={status.sample_id} status={status} weights={weights.get(status.sample_id)} />
          <div>
            <h4 className="mb-3 font-extrabold">Weigh-in history</h4>
            <MobileRecordList
              pageSize={8}
              itemLabel="weight samples"
              emptyMessage="No weight samples have been recorded."
              records={series.map((point) => ({
                key: point.sample_id,
                title: `Day ${point.age_in_days} · ${point.sample_size} weighed`,
                subtitle: farmTime.format(new Date(point.sampled_at)),
                badge: <Badge severity={point.severity} spread={point.spread} />,
                fields: [
                  { label: "Average", value: `${formatNumber(point.actual_g)} g` },
                  { label: "Range", value: rangeText(point.spread) },
                  { label: "Target", value: point.target_g ? `${formatNumber(point.target_g)} g` : "—" },
                  { label: "Deviation", value: percent(point.deviation_pct) },
                  { label: "CV", value: percent(point.spread?.cv_percent) },
                  { label: "Uniformity", value: percent(point.spread?.uniformity_percent) },
                ],
                actions: <Readings weights={weights.get(point.sample_id)} spread={point.spread} />,
              }))}
            />
            <div className="hidden overflow-auto rounded-xl border border-[var(--line)] bg-white px-4 md:block">
              <table className="w-full min-w-[800px] text-right text-sm tabular-nums">
                <thead>
                  <tr className="border-b text-slate-600">
                    <th className="py-3 text-left">Weigh-in</th>
                    <th>Birds</th><th>Average</th><th>Range</th><th>Target</th>
                    <th>Deviation</th><th>CV</th><th>Uniformity</th><th>Status</th>
                  </tr>
                </thead>
                <PaginatedTableBody columnCount={9} itemLabel="weight samples">
                  {series.map((point) => (
                    <tr key={point.sample_id} className="border-b last:border-0">
                      <td className="max-w-52 py-3 text-left">
                        <strong>Day {point.age_in_days}</strong> · {farmTime.format(new Date(point.sampled_at))}
                        <Readings weights={weights.get(point.sample_id)} spread={point.spread} />
                      </td>
                      <td>{point.sample_size}</td>
                      <td className="font-bold">{formatNumber(point.actual_g)} g</td>
                      <td>{rangeText(point.spread)}</td>
                      <td>{point.target_g ? `${formatNumber(point.target_g)} g` : "—"}</td>
                      <td>{percent(point.deviation_pct)}</td>
                      <td>{percent(point.spread?.cv_percent)}</td>
                      <td>{percent(point.spread?.uniformity_percent)}</td>
                      <td><Badge severity={point.severity} spread={point.spread} /></td>
                    </tr>
                  ))}
                </PaginatedTableBody>
              </table>
            </div>
          </div>
        </>
      )}
      <p className="text-xs leading-5 text-slate-600">
        Times use Africa/Blantyre. CV is the sample standard deviation divided by the mean, expressed as a percentage. Higher values mean more variation.
        {batch.bird_type === "broilers" && " Targets use 2022 as-hatched weights for days 0–42."}
      </p>
    </div>
  );
}

function formatLabelStrain(s: string) {
  if (!s || s === "n/a") return "N/A";
  if (s === "ross308") return "Ross 308";
  if (s === "cobb500") return "Cobb 500";
  return s;
}

function severityBadgeClass(severity: string) {
  if (severity === "urgent") return "bg-red-100 text-red-700";
  if (severity === "action") return "bg-amber-100 text-amber-800";
  if (severity === "watch") return "bg-yellow-100 text-yellow-800";
  return "bg-emerald-100 text-emerald-700";
}
