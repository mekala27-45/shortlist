import type { ReactNode } from "react";
import { Card, SectionTitle } from "@/components/primitives";

/**
 * The chart vocabulary for the analytics page.
 *
 * One accent hue throughout, because every series here is the same quantity
 * measured on a different slice, and a categorical palette would imply the
 * slices are different kinds of thing. Thin marks, a track behind each bar so
 * the unearned part of the scale is visible, and the number printed at the end
 * of the bar rather than on an axis nobody reads.
 *
 * The rule that shapes all of it: a rate computed from four applications is not
 * a rate. Anything below the sample floor renders as a count with a note rather
 * than as a bar, so the page cannot invite a decision the data cannot support.
 */

export interface Cohort {
  label: string;
  applications: number;
  responses: number;
  positive: number;
  response_rate: number | null;
  positive_rate: number | null;
  reliable: boolean;
  note: string;
}

export function RateBars({
  title,
  aside,
  cohorts,
  emptyNote,
}: {
  title: string;
  aside?: ReactNode;
  cohorts: Cohort[];
  emptyNote?: string;
}) {
  const shown = cohorts.filter((c) => c.applications > 0);
  const max = Math.max(0.0001, ...shown.filter((c) => c.reliable).map((c) => c.response_rate ?? 0));

  return (
    <section>
      <SectionTitle aside={aside}>{title}</SectionTitle>
      <Card className="px-4 py-3">
        {shown.length === 0 ? (
          <p className="text-xs leading-relaxed text-ink-3">
            {emptyNote ?? "Nothing to measure yet."}
          </p>
        ) : (
          <div className="space-y-2.5">
            {shown.map((cohort) => (
              <RateRow key={cohort.label} cohort={cohort} max={max} />
            ))}
          </div>
        )}
      </Card>
    </section>
  );
}

function RateRow({ cohort, max }: { cohort: Cohort; max: number }) {
  const rate = cohort.response_rate ?? 0;
  const width = cohort.reliable ? Math.max(1.5, (rate / max) * 100) : 0;
  return (
    <div className="grid grid-cols-[minmax(7rem,11rem)_1fr_auto] items-center gap-3">
      <div className="truncate text-xs text-ink-2" title={cohort.label}>
        {cohort.label.replace(/_/g, " ")}
      </div>
      <div className="h-2 rounded-sm bg-track">
        {cohort.reliable ? (
          <div
            className="h-2 rounded-r-sm bg-accent"
            style={{ width: `${width}%` }}
            aria-hidden
          />
        ) : null}
      </div>
      <div className="num w-32 text-right text-xs">
        {cohort.reliable ? (
          <span className="text-ink">{Math.round(rate * 100)}%</span>
        ) : (
          <span className="text-ink-3" title={cohort.note}>
            {cohort.responses}/{cohort.applications}
          </span>
        )}
        <span className="ml-1.5 text-ink-3">n={cohort.applications}</span>
      </div>
    </div>
  );
}

export interface FunnelStage {
  stage: string;
  count: number;
  from_previous: number | null;
  from_top: number | null;
}

export function Funnel({ stages }: { stages: FunnelStage[] }) {
  const top = Math.max(1, stages[0]?.count ?? 1);
  return (
    <Card className="px-4 py-3">
      <div className="space-y-2">
        {stages.map((stage) => (
          <div
            key={stage.stage}
            className="grid grid-cols-[minmax(6rem,8rem)_1fr_auto] items-center gap-3"
          >
            <div className="label">{stage.stage.replace(/_/g, " ")}</div>
            <div className="h-2.5 rounded-sm bg-track">
              <div
                className="h-2.5 rounded-r-sm bg-accent-600"
                style={{ width: `${Math.max(stage.count ? 1.5 : 0, (stage.count / top) * 100)}%` }}
                aria-hidden
              />
            </div>
            <div className="num w-28 text-right text-xs">
              <span className="text-ink">{stage.count}</span>
              {stage.from_previous !== null ? (
                <span
                  className="ml-2 text-ink-3"
                  title="share of the stage above that reached this one"
                >
                  {Math.round(stage.from_previous * 100)}%
                </span>
              ) : null}
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

export function Histogram({
  buckets,
  emptyNote,
}: {
  buckets: { bucket: string; count: number }[];
  emptyNote: string;
}) {
  const total = buckets.reduce((sum, b) => sum + b.count, 0);
  if (total === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs leading-relaxed text-ink-3">{emptyNote}</p>
      </Card>
    );
  }
  const max = Math.max(...buckets.map((b) => b.count), 1);
  return (
    <Card className="px-4 py-3">
      <div className="space-y-2">
        {buckets.map((bucket) => (
          <div
            key={bucket.bucket}
            className="grid grid-cols-[minmax(6rem,8rem)_1fr_auto] items-center gap-3"
          >
            <div className="text-xs text-ink-2">{bucket.bucket}</div>
            <div className="h-2 rounded-sm bg-track">
              <div
                className="h-2 rounded-r-sm bg-accent"
                style={{ width: `${Math.max(bucket.count ? 1.5 : 0, (bucket.count / max) * 100)}%` }}
                aria-hidden
              />
            </div>
            <div className="num w-10 text-right text-xs text-ink">{bucket.count}</div>
          </div>
        ))}
      </div>
    </Card>
  );
}

export interface CoveragePoint {
  job_id: string;
  company: string;
  coverage_after: number;
  responded: boolean;
  score: number | null;
}

/**
 * Coverage against whether anyone replied.
 *
 * A scatter rather than a correlation coefficient, because the honest answer is
 * probably that tailoring did not move much and a single number would hide
 * that behind a decimal point. Two marks, one shape, distinguished by fill as
 * well as by hue so it survives a colourblind reader and a printer.
 */
export function CoverageScatter({
  points,
  emptyNote,
}: {
  points: CoveragePoint[];
  emptyNote: string;
}) {
  if (points.length === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs leading-relaxed text-ink-3">{emptyNote}</p>
      </Card>
    );
  }
  const width = 100;
  const height = 60;
  return (
    <Card className="px-4 py-4">
      <div className="mb-2 flex items-center gap-4">
        <LegendSwatch filled label="replied" />
        <LegendSwatch filled={false} label="no reply" />
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-48 w-full"
        role="img"
        aria-label="keyword coverage against whether the application got a reply"
      >
        <line x1="0" y1={height - 8} x2={width} y2={height - 8} stroke="#232a2c" strokeWidth="0.4" />
        {points.map((point, index) => {
          const x = Math.min(width - 2, Math.max(2, point.coverage_after * (width - 4) + 2));
          const y = point.responded ? 18 : height - 22;
          return (
            <circle
              key={`${point.job_id}-${index}`}
              cx={x}
              cy={y}
              r="1.6"
              fill={point.responded ? "#22d3ee" : "none"}
              stroke="#22d3ee"
              strokeWidth="0.5"
              opacity={point.responded ? 0.95 : 0.55}
            >
              <title>
                {point.company}: {Math.round(point.coverage_after * 100)}% coverage,{" "}
                {point.responded ? "replied" : "no reply"}
              </title>
            </circle>
          );
        })}
        <text x="1" y={height - 2} fontSize="3" fill="#78828c">
          0% coverage
        </text>
        <text x={width - 22} y={height - 2} fontSize="3" fill="#78828c">
          100% coverage
        </text>
      </svg>
    </Card>
  );
}

function LegendSwatch({ filled, label }: { filled: boolean; label: string }) {
  return (
    <span className="label flex items-center gap-1.5">
      <svg width="10" height="10" aria-hidden>
        <circle
          cx="5"
          cy="5"
          r="3.2"
          fill={filled ? "#22d3ee" : "none"}
          stroke="#22d3ee"
          strokeWidth="1"
        />
      </svg>
      {label}
    </span>
  );
}

export function VolumeBars({
  weeks,
  emptyNote,
}: {
  weeks: { week: string; applications: number; responses: number }[];
  emptyNote: string;
}) {
  if (weeks.length === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs leading-relaxed text-ink-3">{emptyNote}</p>
      </Card>
    );
  }
  const max = Math.max(...weeks.map((w) => w.applications), 1);
  return (
    <Card className="px-4 py-4">
      <div className="mb-3 flex items-center gap-4">
        <span className="label flex items-center gap-1.5">
          <span className="inline-block h-2 w-3 rounded-sm bg-accent-700" /> applications
        </span>
        <span className="label flex items-center gap-1.5">
          <span className="inline-block h-2 w-3 rounded-sm bg-accent" /> replies
        </span>
      </div>
      <div className="flex items-end gap-1.5 overflow-x-auto">
        {weeks.map((week) => (
          <div key={week.week} className="flex min-w-[2rem] flex-1 flex-col items-center gap-1">
            <div className="flex h-24 w-full items-end gap-0.5">
              <div
                className="flex-1 rounded-t-sm bg-accent-700"
                style={{ height: `${(week.applications / max) * 100}%` }}
                title={`${week.applications} applications`}
              />
              <div
                className="flex-1 rounded-t-sm bg-accent"
                style={{ height: `${(week.responses / max) * 100}%` }}
                title={`${week.responses} replies`}
              />
            </div>
            <span className="label whitespace-nowrap text-[0.625rem]">
              {week.week.split("-")[1]}
            </span>
          </div>
        ))}
      </div>
    </Card>
  );
}
