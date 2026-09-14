/**
 * The small pieces every page is made of.
 *
 * All server components. Nothing here needs client JavaScript, including the
 * hover tooltips, which are CSS.
 */

import Link from "next/link";
import type { ReactNode } from "react";
import { bandLabel } from "@/lib/format";

export function Card({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <div className={`rounded-lg border border-border bg-card ${className}`}>{children}</div>
  );
}

export function SectionTitle({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <div className="mb-3 flex items-baseline justify-between gap-4">
      <h2 className="label text-ink-2">{children}</h2>
      {aside ? <span className="num text-xs text-ink-3">{aside}</span> : null}
    </div>
  );
}

/** A band chip. Always carries its text, so identity is never colour alone. */
export function BandChip({ band }: { band: string | null }) {
  const style =
    band === "tier_a"
      ? "border-accent/50 bg-accent/10 text-accent"
      : band === "tier_b"
        ? "border-accent-600/50 bg-accent-600/10 text-accent-300"
        : band === "tier_c"
          ? "border-border bg-track text-state-c"
          : "border-border bg-track text-state-archive";
  return (
    <span className={`label rounded border px-1.5 py-0.5 ${style}`}>{bandLabel(band)}</span>
  );
}

export function Chip({
  children,
  tone = "neutral",
  title,
}: {
  children: ReactNode;
  tone?: "neutral" | "accent" | "warn" | "bad" | "muted";
  title?: string;
}) {
  const style = {
    neutral: "border-border bg-track text-ink-2",
    accent: "border-accent-700 bg-accent/10 text-accent-300",
    warn: "border-warn/40 bg-warn/10 text-warn",
    bad: "border-bad/40 bg-bad/10 text-bad",
    muted: "border-border bg-transparent text-ink-3",
  }[tone];
  return (
    <span title={title} className={`label rounded border px-1.5 py-0.5 ${style}`}>
      {children}
    </span>
  );
}

/**
 * The headline number. A stat tile is not a chart and does not get a plot: the
 * value is the whole message and anything drawn around it is decoration.
 */
export function Stat({
  value,
  label,
  hint,
  tone = "ink",
}: {
  value: string | number;
  label: string;
  hint?: string;
  tone?: "ink" | "accent" | "warn";
}) {
  const colour =
    tone === "accent" ? "text-accent" : tone === "warn" ? "text-warn" : "text-ink";
  return (
    <Card className="px-4 py-3">
      <div className={`num text-2xl leading-none ${colour}`}>{value}</div>
      <div className="label mt-2">{label}</div>
      {hint ? <div className="num mt-1 text-[0.6875rem] text-ink-3">{hint}</div> : null}
    </Card>
  );
}

/**
 * One term of the score, as a horizontal bar.
 *
 * Thin mark, rounded data end, anchored to a common baseline, with a track
 * behind it so the unearned part of the weight is visible. Hovering gives the
 * detail line the scorer stored, which is the part worth reading.
 */
export function ComponentBar({
  name,
  points,
  weight,
  detail,
}: {
  name: string;
  points: number;
  weight: number;
  detail: string;
}) {
  const share = weight > 0 ? Math.max(0, Math.min(1, points / weight)) : 0;
  // Steps of the one accent hue, light to dark: a sequential scale, not four
  // arbitrary colours.
  const fill =
    share >= 0.85
      ? "bg-accent"
      : share >= 0.6
        ? "bg-accent-500"
        : share >= 0.35
          ? "bg-accent-600"
          : "bg-accent-700";

  return (
    <div className="mark py-1.5" tabIndex={0}>
      <div className="mb-1 flex items-baseline justify-between gap-3">
        <span className="label text-ink-2">{name.replace(/_/g, " ")}</span>
        <span className="num text-xs text-ink">
          {points.toFixed(1)}
          <span className="text-ink-3"> / {weight.toFixed(0)}</span>
        </span>
      </div>
      <div className="h-2 w-full overflow-hidden rounded-sm bg-track">
        <div
          className={`h-full rounded-r-[4px] ${fill}`}
          style={{ width: `${Math.max(share * 100, share > 0 ? 1.5 : 0)}%` }}
        />
      </div>
      <div className="tip">{detail || "no detail recorded"}</div>
    </div>
  );
}

export function JobLink({
  id,
  children,
  className = "",
}: {
  id: string;
  children: ReactNode;
  className?: string;
}) {
  return (
    <Link href={`/job/${id}`} className={`hover:text-accent ${className}`}>
      {children}
    </Link>
  );
}

export function Empty({ title, detail }: { title: string; detail: string }) {
  return (
    <Card className="px-6 py-10 text-center">
      <div className="num text-sm text-ink-2">{title}</div>
      <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-ink-3">{detail}</p>
    </Card>
  );
}
