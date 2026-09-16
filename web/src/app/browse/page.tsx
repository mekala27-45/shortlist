/**
 * Every job that survived the filters, with the controls to find one.
 *
 * Today shows the prepared batch, capped at twenty five. Pipeline is a board
 * grouped by stage. Neither of them will show you the nine hundred and sixty
 * other roles that matched, which is most of what an ingestion run found, and
 * neither will answer "what have I seen that mentions feature stores" or "what
 * is here that only wants three years".
 *
 * Every control writes to the URL and nothing else. That makes each view a link
 * he can keep, makes the back button mean what it looks like it means, and
 * keeps the whole page a server render with one client component in it, the
 * search box, which is a form and would work with JavaScript off.
 */

import Link from "next/link";
import { Suspense } from "react";

import { JobRow } from "@/components/job-row";
import { Card, Empty, SectionTitle, Stat } from "@/components/primitives";
import { api } from "@/lib/api";
import type { JobSummary, Page } from "@/lib/types";

export const dynamic = "force-dynamic";

const PER_PAGE = 50;
const BANDS = ["tier_a", "tier_b", "tier_c", "archive"] as const;
const REMOTE = ["remote", "hybrid", "onsite"] as const;
const YEARS = ["2", "3", "4", "6"] as const;

type Params = Record<string, string | string[] | undefined>;

/** Every filter this page understands, in one place so nothing gets dropped. */
type Filters = {
  q?: string;
  band?: string;
  source?: string;
  within?: string;
  years?: string;
  remote?: string;
  sort?: string;
  sent?: string;
  offset?: string;
};

function one(params: Params, key: string): string | undefined {
  const value = params[key];
  return typeof value === "string" && value.length > 0 ? value : undefined;
}

function href(filters: Filters): string {
  const query = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value) query.set(key, value);
  }
  const suffix = query.toString();
  return suffix ? `/browse?${suffix}` : "/browse";
}

export default async function BrowsePage({
  searchParams,
}: {
  searchParams: Promise<Params>;
}) {
  const params = await searchParams;
  const filters: Filters = {
    q: one(params, "q"),
    band: one(params, "band"),
    source: one(params, "source"),
    within: one(params, "within"),
    years: one(params, "years"),
    remote: one(params, "remote"),
    sort: one(params, "sort"),
    sent: one(params, "sent"),
  };
  const hideSent = filters.sent !== "1";
  const offset = Math.max(0, Number(one(params, "offset") ?? 0) || 0);
  const newestFirst = filters.sort === "new";

  const query: Record<string, string | number | boolean | string[]> = {
    limit: PER_PAGE,
    offset,
    sort: newestFirst ? "first_seen_at" : "score",
    direction: "desc",
  };
  if (filters.q) query.q = filters.q;
  if (filters.band) query.band = [filters.band];
  if (filters.source) query.source = filters.source;
  if (filters.within) query.posted_within_days = Number(filters.within);
  if (filters.years) query.max_years = Number(filters.years);
  if (filters.remote) query.remote = filters.remote;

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
            : "start it with 'uv run shortlist up' in a second window"
        }
      />
    );
  }

  const rows = hideSent ? page.items.filter((job) => !job.already_sent) : page.items;
  const sentOnPage = page.items.length - rows.length;
  const narrowed = Boolean(
    filters.q || filters.band || filters.source || filters.within || filters.years || filters.remote,
  );

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
        <Stat
          value={page.total.toLocaleString()}
          label={narrowed ? "matching this search" : "open roles"}
          tone="accent"
        />
        <Stat value={counts.tier_a ?? 0} label="tier a" hint="apply to these first" />
        <Stat value={counts.tier_b ?? 0} label="tier b" />
        <Stat value={counts.tier_c ?? 0} label="tier c" hint="read before deciding" />
      </div>

      <SearchBox filters={filters} />
      <FilterBar filters={filters} hideSent={hideSent} newestFirst={newestFirst} />

      <Card className="divide-y divide-border">
        <SectionTitle
          aside={
            <span className="num text-xs text-ink-3">
              {page.total === 0
                ? "nothing"
                : `${offset + 1} to ${Math.min(offset + page.items.length, page.total)} of ${page.total.toLocaleString()}`}
              {sentOnPage > 0 ? `, ${sentOnPage} sent hidden` : ""}
            </span>
          }
        >
          {newestFirst ? "newest first" : "best first"}
        </SectionTitle>

        {rows.length === 0 ? (
          <div className="px-4 py-10 text-center">
            <p className="num text-xs text-ink-3">
              {narrowed
                ? "Nothing matches. Widen a filter."
                : "Nothing here yet. Run an ingest."}
            </p>
            {narrowed ? (
              <Link href="/browse" className="label mt-3 inline-block text-accent hover:underline">
                clear everything
              </Link>
            ) : null}
          </div>
        ) : (
          <Suspense>
            {rows.map((job, index) => (
              <JobRow key={job.id} job={job} rank={offset + index + 1} />
            ))}
          </Suspense>
        )}
      </Card>

      <Pager filters={filters} offset={offset} total={page.total} shown={page.items.length} />
    </div>
  );
}

/**
 * Free text over title, company and description.
 *
 * A plain GET form. Every other filter rides along as a hidden field so that
 * searching inside a narrowed view keeps the narrowing, which is the behaviour
 * people expect and almost never get.
 */
function SearchBox({ filters }: { filters: Filters }) {
  const carried = Object.entries(filters).filter(
    ([key, value]) => key !== "q" && Boolean(value),
  );
  return (
    <form action="/browse" method="get" className="flex gap-2">
      {carried.map(([key, value]) => (
        <input key={key} type="hidden" name={key} value={value} />
      ))}
      <input
        type="search"
        name="q"
        defaultValue={filters.q ?? ""}
        placeholder="company, title, or anything in the description"
        aria-label="Search postings"
        className="num flex-1 rounded-lg border border-border bg-card px-3 py-2 text-sm text-ink placeholder:text-ink-3 focus:border-accent-700 focus:outline-none"
      />
      <button
        type="submit"
        className="label rounded-lg border border-accent-700 bg-accent/10 px-4 text-accent transition-colors hover:bg-accent/20"
      >
        search
      </button>
      {filters.q ? (
        <Link
          href={href({ ...filters, q: undefined }) as never}
          className="label flex items-center rounded-lg border border-border px-3 text-ink-3 hover:text-ink-2"
        >
          clear
        </Link>
      ) : null}
    </form>
  );
}

function FilterBar({
  filters,
  hideSent,
  newestFirst,
}: {
  filters: Filters;
  hideSent: boolean;
  newestFirst: boolean;
}) {
  // Every filter resets the offset, because page twelve of one filter is
  // nothing in particular under another.
  const link = (next: Filters) => href({ ...filters, offset: undefined, ...next });

  return (
    <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-lg border border-border bg-card px-4 py-2.5">
      <Group label="order">
        <Pill href={link({ sort: undefined })} active={!newestFirst}>
          best
        </Pill>
        <Pill href={link({ sort: "new" })} active={newestFirst}>
          newest
        </Pill>
      </Group>

      <Group label="band">
        <Pill href={link({ band: undefined })} active={!filters.band}>
          all
        </Pill>
        {BANDS.map((value) => (
          <Pill key={value} href={link({ band: value })} active={filters.band === value}>
            {value.replace("tier_", "")}
          </Pill>
        ))}
      </Group>

      {/* The filter he asked for by name. A posting that states no number is
          kept by this, not cut, because silence is not a requirement and two
          thirds of postings are silent. */}
      <Group label="asks for at most">
        <Pill href={link({ years: undefined })} active={!filters.years}>
          any
        </Pill>
        {YEARS.map((value) => (
          <Pill key={value} href={link({ years: value })} active={filters.years === value}>
            {value}y
          </Pill>
        ))}
      </Group>

      <Group label="where">
        <Pill href={link({ remote: undefined })} active={!filters.remote}>
          any
        </Pill>
        {REMOTE.map((value) => (
          <Pill key={value} href={link({ remote: value })} active={filters.remote === value}>
            {value}
          </Pill>
        ))}
      </Group>

      <Group label="posted">
        <Pill href={link({ within: undefined })} active={!filters.within}>
          any
        </Pill>
        {["3", "7", "30"].map((days) => (
          <Pill key={days} href={link({ within: days })} active={filters.within === days}>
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

      {filters.source ? (
        <Group label="source">
          <Pill href={link({ source: undefined })} active={false}>
            {filters.source} x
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
  filters,
  offset,
  total,
  shown,
}: {
  filters: Filters;
  offset: number;
  total: number;
  shown: number;
}) {
  const back = Math.max(0, offset - PER_PAGE);
  const forward = offset + PER_PAGE;
  const hasBack = offset > 0;
  const hasForward = forward < total && shown === PER_PAGE;
  if (!hasBack && !hasForward) return null;

  return (
    <div className="flex items-center justify-between">
      {hasBack ? (
        <Link
          href={href({ ...filters, offset: back > 0 ? String(back) : undefined }) as never}
          className="label rounded border border-border px-3 py-1.5 text-ink-2 hover:text-ink"
        >
          previous
        </Link>
      ) : (
        <span />
      )}
      <span className="label text-ink-3">
        page {Math.floor(offset / PER_PAGE) + 1} of {Math.max(1, Math.ceil(total / PER_PAGE))}
      </span>
      {hasForward ? (
        <Link
          href={href({ ...filters, offset: String(forward) }) as never}
          className="label rounded border border-border px-3 py-1.5 text-ink-2 hover:text-ink"
        >
          next
        </Link>
      ) : (
        <span />
      )}
    </div>
  );
}
