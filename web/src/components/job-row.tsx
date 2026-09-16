/**
 * One job on the Browse list.
 *
 * Denser than the Today card on purpose. This list is for scanning several
 * hundred roles, so the row carries only what decides "open this or move on".
 *
 * That used to include the three strongest score reasons as chips, which was a
 * mistake: they are sentences, not labels. Every row wore two lines of "no
 * requirements extracted, scored neutral" and "no years stated, seniority reads
 * as unspecified", which is true, is worth knowing once, and is unreadable
 * repeated fifty times down a page. The reasons now live on the score bar's
 * tooltip, where they are available and not in the way, and the row carries
 * facts instead: years, place, pay, age.
 *
 * Years leads because it is the question he opens this page asking.
 */

import { BandChip, Chip, JobLink } from "@/components/primitives";
import { ScoreBar } from "@/components/score-bar";
import { SkipButton } from "@/components/skip-button";
import { SubmittedButton } from "@/components/submitted-button";
import { relativeDays } from "@/lib/format";
import type { JobSummary } from "@/lib/types";

/** What he has. A posting above this is a stretch and the row should say so. */
const CANDIDATE_YEARS = 4;

function money(job: JobSummary): string | null {
  if (!job.salary_posted) return null;
  const unit = (n: number) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(Math.round(n)));
  if (job.salary_min && job.salary_max) return `${unit(job.salary_min)} to ${unit(job.salary_max)}`;
  const one = job.salary_max ?? job.salary_min;
  return one ? unit(one) : null;
}

function years(job: JobSummary): { text: string; tone: "accent" | "muted" | "warn" } {
  const min = job.min_years_experience;
  if (min === null) {
    // Two thirds of postings. Saying so plainly beats implying a requirement
    // that was never written down.
    return { text: "years not stated", tone: "muted" };
  }
  const range = job.max_years_experience === null ? `${min}+ yrs` : `${min} to ${job.max_years_experience} yrs`;
  return { text: range, tone: min > CANDIDATE_YEARS ? "warn" : "accent" };
}

export function JobRow({ job, rank }: { job: JobSummary; rank: number }) {
  const pay = money(job);
  const asks = years(job);
  const why = job.strongest_matches[0] ?? job.explanation ?? undefined;

  return (
    <div className="flex flex-col gap-2 px-4 py-3 transition-colors hover:bg-raised/40 sm:flex-row sm:items-center sm:gap-4">
      <span className="num w-8 shrink-0 text-xs text-ink-3">{rank}</span>

      <div className="shrink-0" title={why}>
        <ScoreBar score={job.score} band={job.band} />
      </div>

      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <JobLink id={job.id} className="truncate text-sm text-ink">
            {job.title}
          </JobLink>
          <span className="num text-xs text-ink-2">{job.company}</span>
          <BandChip band={job.band} />
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5">
          <Chip tone={asks.tone}>{asks.text}</Chip>
          <Chip tone="muted">{job.location || job.remote_type}</Chip>
          {pay ? <Chip tone="muted">{pay}</Chip> : null}
          {job.posted_at ? <Chip tone="muted">{relativeDays(job.posted_at)}</Chip> : null}
          {job.flags.map((flag) => (
            <Chip key={flag} tone="warn">
              {flag.replace(/_/g, " ")}
            </Chip>
          ))}
        </div>
      </div>

      <div className="flex shrink-0 items-center gap-2">
        <a
          href={job.apply_url}
          target="_blank"
          rel="noreferrer noopener"
          className="label rounded border border-accent-700 bg-accent/10 px-2 py-1 text-accent-300 transition-colors hover:bg-accent/20"
        >
          open
        </a>
        <SubmittedButton
          jobId={job.id}
          alreadySent={job.already_sent}
          status={job.status}
          compact
        />
        <SkipButton jobId={job.id} />
      </div>
    </div>
  );
}
