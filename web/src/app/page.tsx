import { JobCard } from "@/components/job-card";
import { Card, Empty, SectionTitle, Stat } from "@/components/primitives";
import { ApiError, api } from "@/lib/api";
import { duration, shortDate } from "@/lib/format";

export const dynamic = "force-dynamic";

export default async function TodayPage() {
  let batch, stats, runs;
  try {
    [batch, stats, runs] = await Promise.all([api.today(), api.stats(), api.runs(1)]);
  } catch (cause) {
    return <ApiDown error={cause} />;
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
          <Stat value={batch.prepared_today} label="prepared today" />
          <Stat value={batch.submitted_today} label="submitted today" />
          <Stat
            value={batch.remaining}
            label="remaining"
            hint={`cap ${batch.cap}, configurable down only`}
          />
        </div>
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
