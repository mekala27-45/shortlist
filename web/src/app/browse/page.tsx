/**
 * Every job that survived the filters, best first.
 *
 * The page this dashboard was missing. Today shows the prepared batch, which is
 * capped at 25, and Pipeline is a board grouped by what stage each application
 * is at. Neither of them will show you the nine hundred and sixty other roles
 * that matched, which is most of what an ingestion run actually found.
 *
 * Ranked by score descending, because that is the order the question "what
 * should I do next" is asked in.
 */

import Link from "next/link";
import { Suspense } from "react";

import { JobRow } from "@/components/job-row";
import { Card, Chip, Empty, SectionTitle, Stat } from "@/components/primitives";
import { api } from "@/lib/api";
import type { JobSummary, Page } from "@/lib/types";

export const dynamic = "force-dynamic";

const PER_PAGE = 50;
const BANDS = ["tier_a", "tier_b", "tier_c", "archive"] as const;

type Params = Record<string, string | string[] | undefined>;

function one(params: Params, key: string): string | undefined {
  const value = params[key];
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

export default async function BrowsePage({
  searchParams,
}: {
  searchParams: Promise<Params>;
}) {
  const params = await searchParams;
  const band = one(params, "band");
  const source = one(params, "source");
  const within = one(params, "within");
  const hideSent = one(params, "sent") !== "1";
  const offset = Math.max(0, Number(one(params, "offset") ?? 0) || 0);

  const query: Record<string, string | number | boolean | string[]> = {
    limit: PER_PAGE,
    offset,
    sort: "score",
    direction: "desc",
  };
  if (band) query.band = [band];
  if (source) query.source = source;
  if (within) query.posted_within_days = Number(within);

  let page: Page<JobSummary>;
  let counts: Record<string, number> = {};
  try {
    const [listed, stats] = await Promise.all([api.jobs(query), api.stats()]);
    page = listed;
    counts = stats.by_band ?? {};
  } catch (cause) {
    return (
      <Empty
        title="The API is not answering"
        detail={
          cause instanceof Error
            ? cause.message
            : "start it with 'uv run shortlist serve' in a second window"
        }
      />
    );
  }

  const rows = hideSent ? page.items.filter((job) => !job.already_sent) : page.items;
  const sentOnPage = page.items.length - rows.length;

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat value={page.total.toLocaleString()} label="matching roles" tone="accent" />
        <Stat value={counts.tier_a ?? 0} label="tier a" hint="apply to these first" />
        <Stat value={counts.tier_b ?? 0} label="tier b" />
        <Stat value={counts.tier_c ?? 0} label="tier c" hint="read before deciding" />
      </div>

      <Filters band={band} source={source} within={within} hideSent={hideSent} />

      <Card className="divide-y divide-border">
        <SectionTitle
          aside={
            <span className="num text-xs text-ink-3">
              {offset + 1} to {Math.min(offset + page.items.length, page.total)} of{" "}
              {page.total.toLocaleString()}
              {sentOnPage > 0 ? `, ${sentOnPage} sent hidden` : ""}
            </span>
          }
        >
          ranked best first
        </SectionTitle>

        {rows.length === 0 ? (
          <div className="px-4 py-10 text-center text-xs text-ink-3">
            Nothing on this page. Widen the filters, or run an ingest.
          </div>
        ) : (
          <Suspense>
            {rows.map((job, index) => (
              <JobRow key={job.id} job={job} rank={offset + index + 1} />
            ))}
          </Suspense>
        )}
      </Card>

      <Pager
        offset={offset}
        total={page.total}
        shown={page.items.length}
        params={{ band, source, within, sent: hideSent ? undefined : "1" }}
      />
    </div>
  );
}

function href(base: string, params: Record<string, string | undefined>): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value) query.set(key, value);
  }
  const suffix = query.toString();
  return suffix ? `${base}?${suffix}` : base;
}

function Filters({
  band,
  source,
  within,
  hideSent,
}: {
  band?: string;
  source?: string;
  within?: string;
  hideSent: boolean;
}) {
  // Every filter resets the offset, because page 12 of one filter is nothing in
  // particular under another.
  const link = (next: Record<string, string | undefined>) =>
    href("/browse", {
      band,
      source,
      within,
      sent: hideSent ? undefined : "1",
      ...next,
    });

  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg border border-border bg-card px-4 py-2.5">
      <Group label="band">
        <Pill href={link({ band: undefined })} active={!band}>
          all
        </Pill>
        {BANDS.map((value) => (
          <Pill key={value} href={link({ band: value })} active={band === value}>
            {value.replace("tier_", "")}
          </Pill>
        ))}
      </Group>

      <Group label="posted">
        <Pill href={link({ within: undefined })} active={!within}>
          any
        </Pill>
        {["3", "7", "30"].map((days) => (
          <Pill key={days} href={link({ within: days })} active={within === days}>
            {days}d
          </Pill>
        ))}
      </Group>

      <Group label="already sent">
        <Pill href={link({ sent: undefined })} active={hideSent}>
          hidden
        </Pill>
        <Pill href={link({ sent: "1" })} active={!hideSent}>
          shown
        </Pill>
      </Group>

      {source ? (
        <Group label="source">
          <Pill href={link({ source: undefined })} active={false}>
            {source} x
          </Pill>
        </Group>
      ) : null}
    </div>
  );
}

function Group({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="label mr-0.5">{label}</span>
      {children}
    </div>
  );
}

function Pill({
  href: to,
  active,
  children,
}: {
  href: string;
  active: boolean;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={to as never}
      className={`label rounded border px-1.5 py-0.5 transition-colors ${
        active
          ? "border-accent-700 bg-accent/10 text-accent"
          : "border-border text-ink-3 hover:text-ink-2"
      }`}
    >
      {children}
    </Link>
  );
}

function Pager({
  offset,
  total,
  shown,
  params,
}: {
  offset: number;
  total: number;
  shown: number;
  params: Record<string, string | undefined>;
}) {
  const back = Math.max(0, offset - PER_PAGE);
  const forward = offset + PER_PAGE;
  const hasBack = offset > 0;
  const hasForward = offset + shown < total;

  if (!hasBack && !hasForward) return null;

  return (
    <div className="flex items-center justify-between">
      {hasBack ? (
        <Link
          href={href("/browse", { ...params, offset: back > 0 ? String(back) : undefined }) as never}
          className="label rounded border border-border bg-card px-3 py-1.5 text-ink-2 hover:text-ink"
        >
          back
        </Link>
      ) : (
        <span />
      )}
      <Chip tone="muted">
        page {Math.floor(offset / PER_PAGE) + 1} of {Math.max(1, Math.ceil(total / PER_PAGE))}
      </Chip>
      {hasForward ? (
        <Link
          href={href("/browse", { ...params, offset: String(forward) }) as never}
          className="label rounded border border-border bg-card px-3 py-1.5 text-ink-2 hover:text-ink"
        >
          next
        </Link>
      ) : (
        <span />
      )}
    </div>
  );
}
