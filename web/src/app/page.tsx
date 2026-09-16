import Link from "next/link";
import { JobCard } from "@/components/job-card";
import { BandChip, Card, Chip, Empty, SectionTitle, Stat } from "@/components/primitives";
import { SubmittedButton } from "@/components/submitted-button";
import { ApiError, api } from "@/lib/api";
import { duration, shortDate } from "@/lib/format";
import type { PreparedSummary } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function TodayPage() {
  let batch, stats, runs;
  try {
    [batch, stats, runs] = await Promise.all([api.today(), api.stats(), api.runs(1)]);
  } catch (cause) {
    return <ApiDown error={cause} />;
  }

  // The prepared list is additive: a working pipeline with nothing prepared yet
  // is a normal state and the page still has to render.
  let prepared: PreparedSummary[] = [];
  try {
    prepared = await api.prepared(batch.cap);
  } catch {
    prepared = [];
  }

  const lastRun = runs[0] ?? stats.last_run;
  const failedAdapters = lastRun?.adapters.filter((a) => a.outcome === "failed") ?? [];

  return (
    <div className="space-y-8">
      <section>
        <SectionTitle
          aside={`generated ${new Date(batch.generated_at).toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" })}`}
        >
          Today
        </SectionTitle>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat value={batch.items.length} label="in the batch" tone="accent" />
          {/* Ordered newest first by the API, so this is the count at the top
              of the list rather than a number scattered through it. */}
          <Stat
            value={batch.new_count}
            label="new this run"
            hint={batch.new_count > 0 ? "at the top of the list" : "nothing new since the last run"}
            tone={batch.new_count > 0 ? "accent" : "ink"}
          />
          <Stat value={batch.submitted_today} label="submitted today" />
          <Stat
            value={batch.remaining}
            label="remaining"
            hint={`cap ${batch.cap}, configurable down only`}
          />
        </div>

        {/* The whole point of the batch is working through it, and a grid of
            cards is for deciding rather than doing. */}
        {batch.items.length > 0 ? (
          <Link
            href="/apply"
            className="mt-3 inline-flex items-center gap-2 rounded-lg border border-accent-700 bg-accent/10 px-4 py-2 text-sm text-accent transition-colors hover:bg-accent/20"
          >
            Work through them one at a time
            <span className="label text-accent-300">{batch.items.length} to go</span>
          </Link>
        ) : null}
      </section>

      {lastRun ? (
        <section>
          <SectionTitle aside={shortDate(lastRun.started_at)}>Last run</SectionTitle>
          <Card className="flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
            <RunFigure label="status" value={lastRun.status} tone={lastRun.status} />
            <RunFigure label="raw" value={lastRun.raw_postings} />
            <RunFigure label="new" value={lastRun.new_postings} />
            <RunFigure label="merged" value={lastRun.merged_postings} />
            <RunFigure label="filtered" value={lastRun.filtered_postings} />
            <RunFigure label="scored" value={lastRun.scored_postings} />
            <RunFigure label="closed" value={lastRun.closed_postings} />
            {lastRun.finished_at ? (
              <RunFigure
                label="took"
                value={duration(
                  (new Date(lastRun.finished_at).getTime() -
                    new Date(lastRun.started_at).getTime()) /
                    1000,
                )}
              />
            ) : null}
          </Card>
          {failedAdapters.length > 0 ? (
            <p className="num mt-2 text-xs text-warn">
              {failedAdapters.length} source
              {failedAdapters.length === 1 ? "" : "s"} failed this run:{" "}
              {failedAdapters.map((a) => a.adapter).join(", ")}. Nothing they own was closed.
            </p>
          ) : null}
        </section>
      ) : null}

      {prepared.length > 0 ? (
        <section>
          <SectionTitle
            aside={
              <span className="num">
                {prepared.filter((p) => p.needs_attention.length > 0).length} need a field from you
              </span>
            }
          >
            Prepared
          </SectionTitle>
          <Card className="divide-y divide-border">
            {prepared.map((item) => (
              <PreparedRow key={item.job_id} item={item} />
            ))}
          </Card>
          <p className="mt-2 text-xs leading-relaxed text-ink-3">
            Nothing here has been submitted, and nothing in this system can submit it. Open each
            one, read the resume and the letter, and click submit yourself.
          </p>
        </section>
      ) : null}

      <section>
        <SectionTitle aside={`${stats.open_postings} open, ${stats.filtered_postings} filtered out`}>
          The batch
        </SectionTitle>
        {batch.items.length === 0 ? (
          <Empty
            title="Nothing reached the batch"
            detail="Either the last run found nothing above the tier B threshold, or everything it found has already been handled. The pipeline board shows what is in flight and the filters that removed the rest."
          />
        ) : (
          <div className="grid gap-3 lg:grid-cols-2">
            {batch.items.map((job) => (
              <JobCard key={job.id} job={job} />
            ))}
          </div>
        )}
      </section>
    </div>
  );
}

function PreparedRow({ item }: { item: PreparedSummary }) {
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
      <span className="num w-8 shrink-0 text-sm text-accent">
        {item.score_total === null ? "n/a" : item.score_total.toFixed(0)}
      </span>
      <BandChip band={item.score_band} />
      <Link href={`/job/${item.job_id}`} className="min-w-0 flex-1 hover:text-accent">
        <div className="truncate text-sm">{item.title}</div>
        <div className="num truncate text-xs text-ink-3">{item.company}</div>
      </Link>
      <div className="flex flex-wrap items-center gap-1.5">
        <Chip tone="muted" title="the summary variant the posting selected">
          {item.resume_variant}
        </Chip>
        <Chip tone="muted">{item.resume_page_count}pp</Chip>
        {item.needs_attention.length > 0 ? (
          <Chip tone="warn" title={item.needs_attention.join(", ")}>
            {item.needs_attention.length} for you
          </Chip>
        ) : null}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <a
          href={`/api/resume/${item.job_id}`}
          target="_blank"
          rel="noreferrer"
          className="label rounded border border-border bg-track px-2 py-1 text-ink-2 hover:text-ink"
        >
          resume
        </a>
        <a
          href={item.apply_url}
          target="_blank"
          rel="noreferrer noopener"
          className="label rounded border border-accent-700 bg-accent/10 px-2 py-1 text-accent-300 hover:bg-accent/20"
        >
          open form
        </a>
        <SubmittedButton
          jobId={item.job_id}
          alreadySent={item.already_sent}
          status={item.status}
          compact
        />
      </div>
    </div>
  );
}

function RunFigure({
  label,
  value,
  tone,
}: {
  label: string;
  value: string | number;
  tone?: string;
}) {
  const colour =
    tone === "failed"
      ? "text-bad"
      : tone === "partial"
        ? "text-warn"
        : tone === "succeeded"
          ? "text-good"
          : "text-ink";
  return (
    <div>
      <div className={`num text-sm ${colour}`}>{value}</div>
      <div className="label">{label}</div>
    </div>
  );
}

function ApiDown({ error }: { error: unknown }) {
  const message = error instanceof ApiError ? error.message : String(error);
  return (
    <Card className="px-6 py-10">
      <div className="num text-sm text-bad">The API is not answering</div>
      <p className="mt-2 max-w-xl text-xs leading-relaxed text-ink-2">{message}</p>
      <p className="mt-3 max-w-xl text-xs leading-relaxed text-ink-3">
        Start it with <span className="num text-ink-2">uv run shortlist serve</span> and set{" "}
        <span className="num text-ink-2">SHORTLIST_API_URL</span> to where it is listening. The
        dashboard reads the API from the server, so the browser never needs to reach it.
      </p>
    </Card>
  );
}
