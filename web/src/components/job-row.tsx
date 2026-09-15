/**
 * One job on the Browse list.
 *
 * Denser than the Today card on purpose. This list is for scanning several
 * hundred roles, so the row carries only what decides "open this or move on":
 * the score as a bar you can rank by eye, the band, who and what, and the two
 * or three skills that earned the score. Everything else is one click away on
 * the job page.
 */

import { BandChip, Chip, JobLink } from "@/components/primitives";
import { ScoreBar } from "@/components/score-bar";
import { SkipButton } from "@/components/skip-button";
import { SubmittedButton } from "@/components/submitted-button";
import { relativeDays } from "@/lib/format";
import type { JobSummary } from "@/lib/types";

function money(job: JobSummary): string | null {
  if (!job.salary_posted) return null;
  const unit = (n: number) => (n >= 1000 ? `${Math.round(n / 1000)}k` : String(Math.round(n)));
  if (job.salary_min && job.salary_max) return `${unit(job.salary_min)} to ${unit(job.salary_max)}`;
  const one = job.salary_max ?? job.salary_min;
  return one ? unit(one) : null;
}

export function JobRow({ job, rank }: { job: JobSummary; rank: number }) {
  const pay = money(job);

  return (
    <div className="flex flex-col gap-2 px-4 py-3 hover:bg-raised/40 sm:flex-row sm:items-center sm:gap-4">
      <span className="num w-8 shrink-0 text-xs text-ink-3">{rank}</span>

      <div className="shrink-0">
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
          <Chip tone="muted">{job.location || job.remote_type}</Chip>
          {pay ? <Chip tone="muted">{pay}</Chip> : null}
          {job.posted_at ? <Chip tone="muted">{relativeDays(job.posted_at)}</Chip> : null}
          {job.strongest_matches.slice(0, 3).map((skill) => (
            <Chip key={skill} tone="accent">
              {skill.replace(/_/g, " ")}
            </Chip>
          ))}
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
          className="label rounded border border-accent-700 bg-accent/10 px-2 py-1 text-accent-300 hover:bg-accent/20"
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
