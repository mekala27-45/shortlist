import { BandChip, Card, Chip, JobLink } from "@/components/primitives";
import { SkipButton } from "@/components/skip-button";
import { relativeDays, roleLabel, salaryRange } from "@/lib/format";
import type { JobSummary } from "@/lib/types";

/**
 * One card in the prepared batch.
 *
 * Everything on it is something you need in order to decide: the score and why,
 * what matched, what did not, whether they posted salary, how long the posting
 * has been live, and which sources saw it. The last one matters more than it
 * looks: a role only an alert email saw is a role with a truncated description.
 */
export function JobCard({ job }: { job: JobSummary }) {
  const salary = salaryRange(job.salary_min, job.salary_max, job.salary_currency);
  const stale = job.days_live !== null && job.days_live > 30;

  return (
    <Card className="fade-in flex flex-col gap-3 p-4">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <JobLink id={job.id} className="block truncate text-base font-medium">
            {job.title}
          </JobLink>
          <div className="num mt-1 truncate text-xs text-ink-2">
            {job.company}
            <span className="text-ink-3"> · {job.location}</span>
          </div>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <BandChip band={job.band} />
          <span className="num text-xl leading-none text-accent">
            {job.score === null ? "n/a" : job.score.toFixed(0)}
          </span>
        </div>
      </div>

      {job.strongest_matches.length > 0 ? (
        <ul className="space-y-1">
          {job.strongest_matches.slice(0, 3).map((line) => (
            <li key={line} className="flex gap-2 text-xs leading-relaxed text-ink-2">
              <span aria-hidden className="mt-[0.35rem] h-1 w-1 shrink-0 rounded-full bg-accent" />
              <span>{line}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {job.missing_skills.length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="label mr-1">missing</span>
          {job.missing_skills.slice(0, 6).map((skill) => (
            <Chip key={skill} tone="muted">
              {skill}
            </Chip>
          ))}
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-1.5 border-t border-border pt-3">
        <Chip tone={job.salary_posted ? "accent" : "muted"}>
          {salary ?? "no salary posted"}
        </Chip>
        <Chip tone={stale ? "warn" : "neutral"} title="Days since the posting went live">
          {job.days_live === null ? "age unknown" : `${job.days_live}d live`}
        </Chip>
        <Chip tone="muted" title={`First seen ${relativeDays(job.first_seen_at)}`}>
          {roleLabel(job.role)}
        </Chip>
        {job.source_confidence === "partial" ? (
          <Chip tone="warn" title="Only a truncated description is available for this posting">
            partial
          </Chip>
        ) : null}
        {job.is_agency_repost ? <Chip tone="warn">agency</Chip> : null}
        {job.flags.map((flag) => (
          <Chip key={flag} tone="warn">
            {flag.replace(/_/g, " ")}
          </Chip>
        ))}
        <span className="num ml-auto text-[0.6875rem] text-ink-3">
          {job.sources.join(" · ")}
        </span>
      </div>

      <div className="flex items-center gap-2">
        <a
          href={job.apply_url}
          target="_blank"
          rel="noreferrer noopener"
          className="label rounded border border-accent-700 bg-accent/10 px-3 py-1.5 text-accent transition-colors hover:bg-accent/20"
        >
          Open posting
        </a>
        <JobLink
          id={job.id}
          className="label rounded border border-border px-3 py-1.5 text-ink-2 transition-colors hover:border-ink-3 hover:text-ink"
        >
          Why this score
        </JobLink>
        <SkipButton jobId={job.id} />
      </div>
    </Card>
  );
}
