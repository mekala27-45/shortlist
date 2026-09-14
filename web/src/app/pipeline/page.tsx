import Link from "next/link";
import { BandChip, Card, Empty, JobLink, SectionTitle } from "@/components/primitives";
import { ApiError, api } from "@/lib/api";
import { relativeDays, statusLabel } from "@/lib/format";
import type { JobSummary } from "@/lib/types";

export const dynamic = "force-dynamic";

/**
 * The board.
 *
 * Read only in Phase 1, deliberately. State moves forward when the Gmail
 * watcher classifies an inbound message or when the fill driver marks a posting
 * prepared, and neither exists yet. A column you can drag a card into that
 * silently fails to persist is worse than a column you cannot.
 */
const COLUMNS = [
  { key: "scored", title: "Scored", note: "waiting on a decision" },
  { key: "queued", title: "Queued", note: "chosen, not yet prepared" },
  { key: "prepared", title: "Prepared", note: "filled and waiting on your click" },
  { key: "submitted", title: "Submitted", note: "waiting on them" },
  { key: "screen", title: "Screen" },
  { key: "interviewing", title: "Interviewing" },
  { key: "offer", title: "Offer" },
] as const;

const CLOSED_STATES = ["rejected", "withdrawn", "ghosted", "closed"] as const;

// A posting that has sat in submitted this long is a posting that is going
// nowhere. The follow-up draft lands at day 10 and the ghosting sweep at 21.
const SUBMITTED_WARNING_DAYS = 14;

type Search = Record<string, string | string[] | undefined>;

export default async function PipelinePage({
  searchParams,
}: {
  searchParams: Promise<Search>;
}) {
  const params = await searchParams;
  const source = typeof params.source === "string" ? params.source : undefined;
  const band = typeof params.band === "string" ? params.band : undefined;
  const includeAgency = params.agency === "1";

  let page, stats;
  try {
    [page, stats] = await Promise.all([
      api.jobs({
        limit: 200,
        include_agency: includeAgency,
        ...(source ? { source } : {}),
        ...(band ? { band: [band] } : {}),
      }),
      api.stats(),
    ]);
  } catch (cause) {
    const message = cause instanceof ApiError ? cause.message : String(cause);
    return (
      <Card className="px-6 py-10">
        <div className="num text-sm text-bad">The API is not answering</div>
        <p className="mt-2 text-xs text-ink-2">{message}</p>
      </Card>
    );
  }

  const byStatus = new Map<string, JobSummary[]>();
  for (const job of page.items) {
    const bucket = byStatus.get(job.status) ?? [];
    bucket.push(job);
    byStatus.set(job.status, bucket);
  }
  const closedCount = CLOSED_STATES.reduce(
    (total, key) => total + (byStatus.get(key)?.length ?? 0),
    0,
  );

  const sources = Object.keys(stats.by_source).sort();

  return (
    <div className="space-y-6">
      <SectionTitle aside={`${page.total} shown of ${stats.open_postings} open`}>
        Pipeline
      </SectionTitle>

      <FilterRow
        sources={sources}
        activeSource={source}
        activeBand={band}
        includeAgency={includeAgency}
      />

      {page.items.length === 0 ? (
        <Empty
          title="No postings match these filters"
          detail="Clear the filters, or run an ingestion pass. Postings that a hard filter rejected are stored and never appear here; the run report names the rule that removed each one."
        />
      ) : (
        <div className="grid items-start gap-3 md:grid-cols-2 xl:grid-cols-4">
          {COLUMNS.map((column) => {
            const jobs = byStatus.get(column.key) ?? [];
            return (
              <section key={column.key} className="min-w-0">
                <div className="mb-2 flex items-baseline justify-between gap-2">
                  <h3 className="label text-ink-2">{column.title}</h3>
                  <span className="num text-xs text-ink-3">{jobs.length}</span>
                </div>
                <div
                  className="space-y-2 overflow-y-auto pr-1"
                  // An inline value rather than an arbitrary utility: a column
                  // that runs past the fold is a list, and the board stops
                  // being a board.
                  style={{ maxHeight: "calc(100vh - 17rem)" }}
                >
                  {jobs.length === 0 ? (
                    <div className="rounded-lg border border-dashed border-border px-3 py-6 text-center">
                      <span className="num text-[0.6875rem] text-ink-3">
                        {"note" in column ? column.note : "empty"}
                      </span>
                    </div>
                  ) : (
                    jobs.map((job) => (
                      <BoardCard key={job.id} job={job} status={column.key} />
                    ))
                  )}
                </div>
              </section>
            );
          })}
        </div>
      )}

      <p className="num text-[0.6875rem] leading-relaxed text-ink-3">
        {closedCount} posting{closedCount === 1 ? "" : "s"} in a terminal state are not shown.
        Cards do not drag yet: state moves forward when the Gmail watcher classifies a reply or
        the fill driver marks a posting prepared, and both arrive in Phase 3.
      </p>
    </div>
  );
}

function BoardCard({ job, status }: { job: JobSummary; status: string }) {
  const daysInState = Math.floor(
    (Date.now() - new Date(job.last_seen_at).getTime()) / 86_400_000,
  );
  const stalled = status === "submitted" && daysInState >= SUBMITTED_WARNING_DAYS;

  return (
    <Card
      className={`px-3 py-2.5 transition-colors hover:border-ink-3 ${
        stalled ? "border-warn/50" : ""
      }`}
    >
      <JobLink id={job.id} className="block truncate text-sm">
        {job.title}
      </JobLink>
      <div className="num mt-0.5 truncate text-[0.6875rem] text-ink-2">{job.company}</div>
      <div className="mt-2 flex flex-wrap items-center gap-1.5">
        <BandChip band={job.band} />
        <span className="num text-xs text-accent">
          {job.score === null ? "n/a" : job.score.toFixed(0)}
        </span>
        <span
          className={`num ml-auto text-[0.6875rem] ${stalled ? "text-warn" : "text-ink-3"}`}
          title={`Last seen ${relativeDays(job.last_seen_at)}`}
        >
          {daysInState}d
        </span>
      </div>
      {stalled ? (
        <div className="num mt-1.5 text-[0.6875rem] text-warn">
          {daysInState} days in {statusLabel(status)}
        </div>
      ) : null}
    </Card>
  );
}

function FilterRow({
  sources,
  activeSource,
  activeBand,
  includeAgency,
}: {
  sources: string[];
  activeSource?: string;
  activeBand?: string;
  includeAgency: boolean;
}) {
  const link = (next: Record<string, string | undefined>) => {
    const query = new URLSearchParams();
    const merged = {
      source: activeSource,
      band: activeBand,
      agency: includeAgency ? "1" : undefined,
      ...next,
    };
    for (const [key, value] of Object.entries(merged)) {
      if (value) query.set(key, value);
    }
    const suffix = query.toString();
    return (suffix ? `/pipeline?${suffix}` : "/pipeline") as never;
  };

  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-border bg-card px-4 py-2.5">
      <FilterGroup label="band">
        <FilterLink href={link({ band: undefined })} active={!activeBand}>
          all
        </FilterLink>
        {["tier_a", "tier_b", "tier_c"].map((value) => (
          <FilterLink key={value} href={link({ band: value })} active={activeBand === value}>
            {value.replace("tier_", "")}
          </FilterLink>
        ))}
      </FilterGroup>

      <FilterGroup label="source">
        <FilterLink href={link({ source: undefined })} active={!activeSource}>
          all
        </FilterLink>
        {sources.map((value) => (
          <FilterLink key={value} href={link({ source: value })} active={activeSource === value}>
            {value}
          </FilterLink>
        ))}
      </FilterGroup>

      <FilterGroup label="agency reposts">
        <FilterLink href={link({ agency: undefined })} active={!includeAgency}>
          hidden
        </FilterLink>
        <FilterLink href={link({ agency: "1" })} active={includeAgency}>
          shown
        </FilterLink>
      </FilterGroup>
    </div>
  );
}

function FilterGroup({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex items-center gap-1.5">
      <span className="label mr-0.5">{label}</span>
      {children}
    </div>
  );
}

function FilterLink({
  href,
  active,
  children,
}: {
  href: never;
  active: boolean;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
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

