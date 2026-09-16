/**
 * The chart vocabulary for the market page.
 *
 * Same rules as the analytics charts next door: one accent hue throughout,
 * because every series here is the same quantity measured on a different slice,
 * and a categorical palette would imply the slices are different kinds of
 * thing. Thin marks, a 4px rounded data end anchored to a common baseline, a
 * track behind each bar so the part of the scale that was not earned stays
 * visible, and the figure printed at the end of its own bar rather than on an
 * axis nobody reads.
 *
 * Where a bar is split, the two parts are steps of that one hue, light for the
 * part that matters and dark for the remainder, separated by a 2px gap of the
 * surface so they never read as one mark. Every split bar carries its legend
 * and its numbers, so identity is never colour alone.
 */

import { Card } from "@/components/primitives";

export interface SourceRow {
  source: string;
  total: number;
  tier_a: number;
  tier_b: number;
  tier_c: number;
  archive: number;
  good_share: number;
}

export interface YearRow {
  bucket: string;
  count: number;
  judged: boolean;
}

export interface DiscoveryDay {
  day: string;
  count: number;
  tier_a: number;
}

export interface SkillRow {
  skill: string;
  postings: number;
}

/**
 * Where the good roles come from.
 *
 * Volume is the wrong question and the easy one to answer: an aggregator that
 * returns four hundred postings and no tier A ones is costing time, not saving
 * it. So the bar is total postings and the filled part is the tier A and B
 * share, which is the number that decides whether a source earns its place.
 */
export function SourceQuality({ rows }: { rows: SourceRow[] }) {
  if (rows.length === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs text-ink-3">No sources have produced anything yet.</p>
      </Card>
    );
  }
  const max = Math.max(...rows.map((row) => row.total), 1);

  return (
    <Card className="px-4 py-4">
      <div className="mb-3 flex flex-wrap items-center gap-4">
        <Legend className="bg-accent" label="tier a" />
        <Legend className="bg-accent-600" label="tier b" />
        <Legend className="bg-track" label="everything else" />
      </div>
      <div className="space-y-2.5">
        {rows.map((row) => {
          const width = (value: number) => `${(value / max) * 100}%`;
          return (
            <div key={row.source} className="mark" tabIndex={0}>
              <div className="mb-1 flex items-baseline justify-between gap-3">
                <span className="num text-xs text-ink">{row.source}</span>
                <span className="num text-xs text-ink-3">
                  <span className="text-accent">{row.tier_a + row.tier_b}</span> of {row.total}
                  <span className="text-ink-3"> · {(row.good_share * 100).toFixed(0)}% worth it</span>
                </span>
              </div>
              {/* A 2px surface gap between segments, so two fills never read as
                  one longer mark. */}
              <div className="flex h-2 w-full gap-[2px] overflow-hidden rounded-sm">
                <div className="rounded-l-sm bg-accent" style={{ width: width(row.tier_a) }} />
                <div className="bg-accent-600" style={{ width: width(row.tier_b) }} />
                <div
                  className="rounded-r-[4px] bg-track"
                  style={{ width: width(row.tier_c + row.archive) }}
                />
              </div>
              <div className="tip">
                {row.source}: {row.total} postings, {row.tier_a} tier A, {row.tier_b} tier B,{" "}
                {row.tier_c} tier C, {row.archive} archived.
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/**
 * How much experience the market is asking for.
 *
 * "Not stated" sits apart above the rule rather than as another bar, because it
 * is not a point on the same scale. It is the share of the market the
 * experience filter cannot judge at all, which is the fact most likely to
 * explain a filter that looks like it is not working.
 */
export function YearsAsked({
  rows,
  candidateYears,
}: {
  rows: YearRow[];
  candidateYears: number;
}) {
  const stated = rows.filter((row) => row.judged);
  const unstated = rows.find((row) => !row.judged);
  const total = rows.reduce((sum, row) => sum + row.count, 0);
  const max = Math.max(...stated.map((row) => row.count), 1);

  return (
    <Card className="px-4 py-4">
      {unstated ? (
        <div className="mb-3 border-b border-border pb-3">
          <div className="flex items-baseline justify-between gap-3">
            <span className="num text-xs text-ink-2">named no number</span>
            <span className="num text-xs text-ink">
              {unstated.count}
              <span className="text-ink-3">
                {" "}
                of {total} ({total ? Math.round((unstated.count / total) * 100) : 0}%)
              </span>
            </span>
          </div>
          <p className="mt-1.5 text-[0.6875rem] leading-relaxed text-ink-3">
            The experience filter never judges these, because silence is not a requirement.
            Seniority in the title is the only signal they carry.
          </p>
        </div>
      ) : null}

      <div className="space-y-2.5">
        {stated.map((row) => {
          // Reachable at his experience, or a stretch. Two steps of the one
          // hue, and the label says which, so the meaning is not in the colour.
          const low = Number(row.bucket.split(" ")[0]);
          const reachable = low <= candidateYears;
          return (
            <div key={row.bucket} className="mark" tabIndex={0}>
              <div className="mb-1 flex items-baseline justify-between gap-3">
                <span className="num text-xs text-ink-2">{row.bucket} years</span>
                <span className="num text-xs text-ink">
                  {row.count}
                  <span className="text-ink-3">{reachable ? " · in reach" : " · a stretch"}</span>
                </span>
              </div>
              <div className="h-2 w-full overflow-hidden rounded-sm bg-track">
                <div
                  className={`h-full rounded-r-[4px] ${reachable ? "bg-accent" : "bg-accent-700"}`}
                  style={{ width: `${Math.max((row.count / max) * 100, row.count > 0 ? 1.5 : 0)}%` }}
                />
              </div>
              <div className="tip">
                {row.count} postings ask for {row.bucket} years.{" "}
                {reachable
                  ? `At or below the ${candidateYears} on your resume.`
                  : `Above the ${candidateYears} on your resume. The ceiling in filters.yaml decides whether these reach you.`}
              </div>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

/** What arrived, day by day, and how much of it was worth having. */
export function Discovery({ days }: { days: DiscoveryDay[] }) {
  if (days.length === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs text-ink-3">
          Nothing was found in this window. Run an ingest and it will fill.
        </p>
      </Card>
    );
  }
  const max = Math.max(...days.map((day) => day.count), 1);

  return (
    <Card className="px-4 py-4">
      <div className="mb-3 flex flex-wrap items-center gap-4">
        <Legend className="bg-accent" label="tier a" />
        <Legend className="bg-accent-700" label="everything found" />
      </div>
      {/* Fixed column width rather than flex-1. With one day of data a flexible
          column stretches to the width of the page and a bar chart of a single
          value reads as a progress bar for something. */}
      <div className="flex items-end gap-1 overflow-x-auto pb-1">
        {days.map((day) => (
          <div key={day.day} className="mark flex w-9 shrink-0 flex-col items-center gap-1" tabIndex={0}>
            <div className="flex h-24 w-full items-end gap-[2px]">
              <div
                className="flex-1 rounded-t-[4px] bg-accent-700"
                style={{ height: `${Math.max((day.count / max) * 100, 2)}%` }}
              />
              <div
                className="flex-1 rounded-t-[4px] bg-accent"
                style={{ height: `${Math.max((day.tier_a / max) * 100, day.tier_a > 0 ? 2 : 0)}%` }}
              />
            </div>
            <span className="label whitespace-nowrap text-[0.625rem]">
              {day.day.slice(5).replace("-", "/")}
            </span>
            <div className="tip">
              {day.day}: {day.count} found, {day.tier_a} of them tier A.
            </div>
          </div>
        ))}
      </div>
    </Card>
  );
}

/**
 * What the roles that score well actually run on.
 *
 * Required skills rather than missing ones. The skill gap panel already answers
 * "what am I short of"; this answers the different question of what this corner
 * of the market is built out of, which is the one that is still true in six
 * months.
 */
export function TopSkills({ rows }: { rows: SkillRow[] }) {
  if (rows.length === 0) {
    return (
      <Card className="px-4 py-3">
        <p className="text-xs text-ink-3">
          No requirements have been extracted from a tier A or B posting yet.
        </p>
      </Card>
    );
  }
  const max = Math.max(...rows.map((row) => row.postings), 1);

  return (
    <Card className="px-4 py-4">
      <div className="space-y-2">
        {rows.map((row) => {
          const share = row.postings / max;
          // Steps of the one hue, light to dark: a sequential scale, not four
          // arbitrary colours.
          const fill =
            share >= 0.75
              ? "bg-accent"
              : share >= 0.5
                ? "bg-accent-500"
                : share >= 0.25
                  ? "bg-accent-600"
                  : "bg-accent-700";
          return (
            <div key={row.skill} className="flex items-center gap-3">
              <span className="num w-28 shrink-0 truncate text-xs text-ink-2" title={row.skill}>
                {row.skill}
              </span>
              <div className="h-2 flex-1 overflow-hidden rounded-sm bg-track">
                <div
                  className={`h-full rounded-r-[4px] ${fill}`}
                  style={{ width: `${Math.max(share * 100, 1.5)}%` }}
                />
              </div>
              <span className="num w-8 shrink-0 text-right text-xs text-ink">{row.postings}</span>
            </div>
          );
        })}
      </div>
    </Card>
  );
}

function Legend({ className, label }: { className: string; label: string }) {
  return (
    <span className="label flex items-center gap-1.5">
      <span className={`inline-block h-2 w-3 rounded-sm ${className}`} /> {label}
    </span>
  );
}
