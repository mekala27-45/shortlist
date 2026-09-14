import Link from "next/link";
import { notFound } from "next/navigation";
import {
  BandChip,
  Card,
  Chip,
  ComponentBar,
  SectionTitle,
  Stat,
} from "@/components/primitives";
import { PreparedPanel } from "@/components/prepared";
import { ApiError, api } from "@/lib/api";
import { relativeDays, roleLabel, salaryRange, shortDate, statusLabel } from "@/lib/format";
import type { JobDetail, PreparedDetail, Requirements } from "@/lib/types";

export const dynamic = "force-dynamic";

export default async function JobPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;

  let job: JobDetail;
  try {
    job = await api.job(id);
  } catch (cause) {
    // 422 is a malformed id, which is a bad link rather than a server fault.
    if (cause instanceof ApiError && (cause.status === 404 || cause.status === 422)) {
      notFound();
    }
    return (
      <Card className="px-6 py-10">
        <div className="num text-sm text-bad">Could not load this posting</div>
        <p className="mt-2 text-xs text-ink-2">
          {cause instanceof ApiError ? cause.message : String(cause)}
        </p>
      </Card>
    );
  }

  // A posting that has not been prepared is the normal case, not an error: the
  // batch is capped and most postings never reach it.
  let prepared: PreparedDetail | null = null;
  try {
    prepared = await api.preparedFor(id);
  } catch {
    prepared = null;
  }

  const salary = salaryRange(job.salary_min, job.salary_max, job.salary_currency);

  return (
    <div className="space-y-8">
      <header className="space-y-3">
        <Link href="/" className="label hover:text-ink">
          back to today
        </Link>
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="min-w-0">
            <h1 className="text-xl font-medium leading-tight">{job.title}</h1>
            <div className="num mt-1.5 text-sm text-ink-2">
              {job.company}
              <span className="text-ink-3">
                {" "}
                · {job.location} · {roleLabel(job.role)}
              </span>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <BandChip band={job.band} />
            <span className="num text-3xl leading-none text-accent">
              {job.score === null ? "n/a" : job.score.toFixed(0)}
            </span>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <Chip tone={job.salary_posted ? "accent" : "muted"}>{salary ?? "no salary posted"}</Chip>
          <Chip>{statusLabel(job.status)}</Chip>
          <Chip tone="muted">posted {relativeDays(job.posted_at)}</Chip>
          {job.days_live !== null ? <Chip tone="muted">{job.days_live}d live</Chip> : null}
          {job.source_confidence === "partial" ? <Chip tone="warn">partial description</Chip> : null}
          {job.is_agency_repost ? <Chip tone="warn">agency repost</Chip> : null}
          {job.extraction_method ? (
            <Chip tone="muted" title="Which extractor produced the requirements below">
              {job.extraction_method} extraction
            </Chip>
          ) : null}
        </div>
        <a
          href={job.apply_url}
          target="_blank"
          rel="noreferrer noopener"
          className="label inline-block rounded border border-accent-700 bg-accent/10 px-3 py-1.5 text-accent transition-colors hover:bg-accent/20"
        >
          Open posting
        </a>
      </header>

      {job.filter_rule ? (
        <Card className="border-warn/40 px-4 py-3">
          <div className="label text-warn">filtered out</div>
          <p className="num mt-1.5 text-xs leading-relaxed text-ink-2">{job.filter_reason}</p>
          <p className="mt-2 text-xs text-ink-3">
            Rule <span className="num text-ink-2">{job.filter_rule}</span> in
            config/filters.yaml. Nothing disappears silently: change the rule and the next run
            re-scores it.
          </p>
        </Card>
      ) : null}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-6">
          {job.components.length > 0 ? (
            <section>
              <SectionTitle aside={`scored ${shortDate(job.first_seen_at)}`}>
                Why this score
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
                <p className="mt-3 border-t border-border pt-3 text-xs leading-relaxed text-ink-2">
                  {job.band_reason}
                </p>
              </Card>
            </section>
          ) : null}

          <section>
            <SectionTitle aside={`${job.description.length.toLocaleString()} characters`}>
              Description
            </SectionTitle>
            <Card className="max-h-[32rem] overflow-y-auto px-4 py-3">
              <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-ink-2">
                {job.description || "No description was available from any source that saw this."}
              </pre>
            </Card>
          </section>
        </div>

        <div className="space-y-6">
          <section>
            <SectionTitle>Match</SectionTitle>
            <Card className="divide-y divide-border">
              <SkillList title="matched" items={job.matched_skills} tone="accent" />
              <SkillList title="missing" items={job.missing_skills} tone="muted" />
            </Card>
          </section>

          {job.requirements ? <RequirementsPanel requirements={job.requirements} /> : null}

          <section>
            <SectionTitle aside={`${job.sightings.length} source${job.sightings.length === 1 ? "" : "s"}`}>
              Where it was seen
            </SectionTitle>
            <Card className="divide-y divide-border">
              {job.sightings.map((sighting) => (
                <div key={`${sighting.adapter}-${sighting.url}`} className="px-4 py-2.5">
                  <div className="flex items-baseline justify-between gap-2">
                    <span className="num text-xs text-ink">{sighting.adapter}</span>
                    <span className="label">{sighting.source_confidence}</span>
                  </div>
                  <div className="num mt-1 text-[0.6875rem] text-ink-3">
                    first {relativeDays(sighting.first_seen_at)}, last{" "}
                    {relativeDays(sighting.last_seen_at)}
                    {sighting.missed_runs > 0 ? (
                      <span className="text-warn"> · missed {sighting.missed_runs} runs</span>
                    ) : null}
                  </div>
                  <a
                    href={sighting.url}
                    target="_blank"
                    rel="noreferrer noopener"
                    className="num mt-1 block truncate text-[0.6875rem] text-ink-3 hover:text-accent"
                  >
                    {sighting.url}
                  </a>
                </div>
              ))}
            </Card>
          </section>

          <div className="grid grid-cols-2 gap-3">
            <Stat
              value={job.age_days_when_seen ?? "n/a"}
              label="days old when seen"
              hint="time to apply matters"
            />
            <Stat value={job.sources.length} label="sources" />
          </div>
        </div>
      </div>

      {prepared ? (
        <PreparedPanel prepared={prepared} />
      ) : (
        <Card className="px-4 py-4">
          <div className="label">not prepared</div>
          <p className="mt-1.5 text-xs leading-relaxed text-ink-2">
            No resume, answer sheet or letter has been generated for this posting. The batch is
            capped and works down from the highest score, so most postings never reach it. Run{" "}
            <span className="num text-ink">uv run shortlist prepare</span> to prepare the current
            batch.
          </p>
        </Card>
      )}
    </div>
  );
}

function SkillList({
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

function RequirementsPanel({ requirements }: { requirements: Requirements }) {
  const years =
    requirements.min_years_experience === null
      ? null
      : requirements.max_years_experience === null
        ? `${requirements.min_years_experience}+`
        : `${requirements.min_years_experience} to ${requirements.max_years_experience}`;

  return (
    <section>
      <SectionTitle>What it asks for</SectionTitle>
      <Card className="divide-y divide-border">
        <dl className="grid grid-cols-2 gap-x-4 gap-y-2.5 px-4 py-3">
          <Field label="years" value={years ?? "not stated"} />
          <Field label="seniority" value={requirements.seniority.replace(/_/g, " ")} />
          <Field label="remote" value={requirements.remote_policy} />
          <Field
            label="days onsite"
            value={requirements.onsite_days_per_week?.toString() ?? "not stated"}
          />
          <Field label="degree" value={requirements.required_degree ?? "not stated"} />
          <Field
            label="sponsorship"
            value={requirements.sponsorship_statement.replace(/_/g, " ")}
            tone={
              requirements.sponsorship_statement === "will_not_sponsor" ? "warn" : undefined
            }
          />
        </dl>
        {(requirements.requires_clearance ||
          requirements.requires_citizenship ||
          requirements.red_flags.length > 0) && (
          <div className="flex flex-wrap gap-1.5 px-4 py-3">
            {requirements.requires_clearance ? <Chip tone="bad">clearance</Chip> : null}
            {requirements.requires_citizenship ? <Chip tone="bad">citizenship</Chip> : null}
            {requirements.red_flags.map((flag) => (
              <Chip key={flag} tone="bad">
                {flag.replace(/_/g, " ")}
              </Chip>
            ))}
          </div>
        )}
        {requirements.domain_tags.length > 0 ? (
          <div className="flex flex-wrap gap-1.5 px-4 py-3">
            <span className="label mr-1">domains</span>
            {requirements.domain_tags.map((tag) => (
              <Chip key={tag} tone="accent">
                {tag.replace(/_/g, " ")}
              </Chip>
            ))}
          </div>
        ) : null}
      </Card>
    </section>
  );
}

function Field({
  label,
  value,
  tone,
}: {
  label: string;
  value: string;
  tone?: "warn";
}) {
  return (
    <div>
      <dt className="label">{label}</dt>
      <dd className={`num mt-0.5 text-xs ${tone === "warn" ? "text-warn" : "text-ink-2"}`}>
        {value}
      </dd>
    </div>
  );
}
