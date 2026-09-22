/**
 * One job, filling the screen, with the next one a keypress away.
 *
 * The Today page is a list, and a list is the right shape for deciding what to
 * work on. It is the wrong shape for doing the work: twenty five applications
 * read as a list means twenty five round trips between a row, a detail page and
 * the back button, and somewhere around the sixth one the session ends.
 *
 * This is the same information arranged for the other job. Everything needed to
 * decide and then act on one posting is on one screen, in the order it gets
 * used: what it is, whether it is worth it, what was prepared for it, and the
 * three things that can happen next.
 *
 * The index lives in the URL rather than in component state so that a reload,
 * a bookmark or a link back into the middle of a batch all land where they say
 * they will, and so each card is a server render with no client fetching.
 */

import Link from "next/link";
import { ApplyDeck } from "@/components/apply-deck";
import { PreparedPanel } from "@/components/prepared";
import { BandChip, Card, Chip, ComponentBar, Empty, SectionTitle } from "@/components/primitives";
import { ApiError, api } from "@/lib/api";
import { relativeDays, roleLabel, salaryRange } from "@/lib/format";
import type { JobDetail, PreparedDetail, RecruiterScore, TodayBatch } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function ApplyPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const params = await searchParams;
  const raw = typeof params.i === "string" ? Number.parseInt(params.i, 10) : 0;

  let batch: TodayBatch;
  try {
    batch = await api.today();
  } catch (cause) {
    return (
      <Card className="px-6 py-10">
        <div className="num text-sm text-bad">The API is not answering</div>
        <p className="mt-2 text-xs text-ink-2">
          {cause instanceof ApiError ? cause.message : String(cause)}
        </p>
      </Card>
    );
  }

  if (batch.items.length === 0) {
    return (
      <Empty
        title="Nothing in the batch"
        detail="No posting is currently scored tier A or B, open, and still ahead of you. Run an ingestion and a preparation and it will fill."
      />
    );
  }

  // An index past either end is a stale link, not an error. Clamping it beats a
  // 404 on a URL that was correct this morning.
  const index = Math.min(Math.max(Number.isFinite(raw) ? raw : 0, 0), batch.items.length - 1);
  const summary = batch.items[index];
  // Clamped against a non-empty list, so this cannot happen. The check is here
  // because the compiler is right that indexing can return undefined, and
  // asserting it away is how a real one gets through later.
  if (summary === undefined) {
    return (
      <Empty
        title="That position is no longer in the batch"
        detail="The batch changed since this link was made. Go back to Today and start again."
      />
    );
  }

  let job: JobDetail | null = null;
  try {
    job = await api.job(summary.id);
  } catch {
    job = null;
  }

  let prepared: PreparedDetail | null = null;
  try {
    prepared = await api.preparedFor(summary.id);
  } catch {
    prepared = null;
  }

  const isNew = batch.new_since !== null && summary.first_seen_at >= batch.new_since;
  const salary = salaryRange(summary.salary_min, summary.salary_max, summary.salary_currency);
  const years =
    summary.min_years_experience === null
      ? null
      : summary.max_years_experience === null
        ? `${summary.min_years_experience}+ years`
        : `${summary.min_years_experience} to ${summary.max_years_experience} years`;

  return (
    <ApplyDeck
      position={{
        index,
        total: batch.items.length,
        jobId: summary.id,
        applyUrl: summary.apply_url,
        alreadySent: summary.already_sent,
      }}
    >
      <article key={summary.id} className="fade-in space-y-6">
        <header className="space-y-3">
          <div className="flex flex-wrap items-start justify-between gap-4">
            <div className="min-w-0">
              <h1 className="text-2xl font-medium leading-tight">{summary.title}</h1>
              <div className="num mt-2 text-sm text-ink-2">
                {summary.company}
                <span className="text-ink-3">
                  {" "}
                  · {summary.location} · {roleLabel(summary.role)}
                </span>
              </div>
            </div>
            <div className="flex items-center gap-3">
              <BandChip band={summary.band} />
              <span className="num text-4xl leading-none text-accent">
                {summary.score === null ? "n/a" : summary.score.toFixed(0)}
              </span>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {isNew ? <Chip tone="accent">new this run</Chip> : null}
            {/* The figure that decides whether a job is reachable, on the card
                rather than three panels down. */}
            <Chip tone={years === null ? "muted" : "neutral"}>
              {years ?? "years not stated"}
            </Chip>
            <Chip tone={summary.salary_posted ? "accent" : "muted"}>
              {salary ?? "no salary posted"}
            </Chip>
            <Chip tone="muted">{summary.remote_type.replace(/_/g, " ")}</Chip>
            <Chip tone="muted">first seen {relativeDays(summary.first_seen_at)}</Chip>
            {summary.source_confidence === "partial" ? (
              <Chip tone="warn">partial description</Chip>
            ) : null}
            {summary.flags.map((flag) => (
              <Chip key={flag} tone="warn">
                {flag.replace(/_/g, " ")}
              </Chip>
            ))}
            <Link href={`/job/${summary.id}`} className="label ml-1 text-ink-3 hover:text-accent">
              full detail
            </Link>
          </div>
        </header>

        <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <div className="space-y-6">
            {summary.recruiter_score ? (
              <RecruiterView score={summary.recruiter_score} />
            ) : null}

            {job && job.components.length > 0 ? (
              <section>
                <SectionTitle aside={job.band_reason ? undefined : "no reason recorded"}>
                  Why it scored {summary.score?.toFixed(0)}
                </SectionTitle>
                <Card className="px-4 py-3">
                  <div className="divide-y divide-border">
                    {job.components.map((component) => (
                      <ComponentBar
                        key={component.name}
                        name={component.name}
                        points={component.points}
                        weight={component.weight}
                        detail={component.detail}
                      />
                    ))}
                  </div>
                </Card>
              </section>
            ) : null}

            <section>
              <SectionTitle
                aside={
                  job ? `${job.description.length.toLocaleString()} characters` : undefined
                }
              >
                Description
              </SectionTitle>
              <Card className="max-h-[36rem] overflow-y-auto px-4 py-3">
                <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-ink-2">
                  {job?.description || "No description was available from any source that saw this."}
                </pre>
              </Card>
            </section>
          </div>

          <div className="space-y-6">
            {/* What it asks for, before what he brings. This is the panel that
                answers "can I get this", and the years line is the reason it is
                at the top of the column rather than at the bottom of a detail
                page he was not going to open. */}
            <section>
              <SectionTitle>What it asks for</SectionTitle>
              <Card className="px-4 py-3">
                <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5">
                  <Field label="experience" value={years ?? "not stated"} />
                  <Field
                    label="seniority"
                    value={(summary.seniority ?? "unspecified").replace(/_/g, " ")}
                  />
                  <Field
                    label="degree"
                    value={job?.requirements?.required_degree ?? "not stated"}
                  />
                  <Field
                    label="sponsorship"
                    value={(job?.requirements?.sponsorship_statement ?? "unstated").replace(
                      /_/g,
                      " ",
                    )}
                  />
                </dl>
              </Card>
            </section>

            <section>
              <SectionTitle>Skills</SectionTitle>
              <Card className="divide-y divide-border">
                <SkillRow
                  title="you have"
                  items={job?.matched_skills ?? []}
                  tone="accent"
                />
                <SkillRow
                  title="they want, you have not"
                  items={job?.missing_skills ?? summary.missing_skills}
                  tone="muted"
                />
              </Card>
            </section>

            {summary.explanation ? (
              <Card className="px-4 py-3">
                <div className="label mb-1.5">in one line</div>
                <p className="text-xs leading-relaxed text-ink-2">{summary.explanation}</p>
              </Card>
            ) : null}
          </div>
        </div>

        {prepared ? (
          <PreparedPanel prepared={prepared} />
        ) : (
          <Card className="px-4 py-4">
            <div className="label">not prepared</div>
            <p className="mt-1.5 text-xs leading-relaxed text-ink-2">
              No resume, answer sheet or letter exists for this one yet. Run{" "}
              <span className="num text-ink">uv run shortlist prepare</span> and it will be here.
            </p>
          </Card>
        )}
      </article>
    </ApplyDeck>
  );
}

function SkillRow({
  title,
  items,
  tone,
}: {
  title: string;
  items: string[];
  tone: "accent" | "muted";
}) {
  return (
    <div className="px-4 py-3">
      <div className="label mb-2">
        {title} <span className="text-ink-2">{items.length}</span>
      </div>
      {items.length === 0 ? (
        <span className="num text-xs text-ink-3">none</span>
      ) : (
        <div className="flex flex-wrap gap-1.5">
          {items.map((item) => (
            <Chip key={item} tone={tone}>
              {item}
            </Chip>
          ))}
        </div>
      )}
    </div>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="label">{label}</dt>
      <dd className="num mt-0.5 text-xs text-ink">{value}</dd>
    </div>
  );
}

/**
 * The score as a recruiter reads it: four dimensions and the five keywords
 * this posting wants that the resume does not carry.
 *
 * The six component bars below it are the evidence; this is the verdict, in
 * the shape a hiring manager would write it in. Points against points
 * available rather than a percentage, because "domain fit 12 of 15" says what
 * it is and "domain fit 12%" says something false.
 */
function RecruiterView({ score }: { score: RecruiterScore }) {
  return (
    <section>
      <SectionTitle aside={`${score.total.toFixed(0)} of 100`}>Recruiter match</SectionTitle>
      <Card className="px-4 py-3">
        <div className="divide-y divide-border">
          {score.dimensions.map((dimension) => (
            <ComponentBar
              key={dimension.key}
              name={dimension.label}
              points={dimension.points}
              weight={dimension.available}
              detail={dimension.detail}
            />
          ))}
        </div>
        <div className="mt-3 border-t border-border pt-3">
          <div className="label mb-1.5">
            top missing keywords{" "}
            <span className="text-ink-2">{score.missing_keywords.length}</span>
          </div>
          {score.missing_keywords.length === 0 ? (
            <span className="num text-xs text-ink-3">
              nothing this posting names is missing from the resume
            </span>
          ) : (
            <div className="flex flex-wrap gap-1.5">
              {score.missing_keywords.map((keyword) => (
                <Chip key={keyword} tone="warn">
                  {keyword.replace(/_/g, " ")}
                </Chip>
              ))}
            </div>
          )}
        </div>
      </Card>
    </section>
  );
}
