import { Card, Chip, SectionTitle } from "@/components/primitives";
import type { AnswerEntry, CoverLetter, PreparedDetail, TailoringDiff } from "@/lib/types";

/**
 * What the prepare step produced, laid out for the ten seconds of reading that
 * is the whole point of the design.
 *
 * The order is deliberate. What needs you comes first, because it is the only
 * part that stops the application from being ready. The resume comes second,
 * because it is what an employer sees. The reasoning comes last, because it is
 * how the tags in the master file get tuned and that is a weekend job rather
 * than a Tuesday evening one.
 */

export function PreparedPanel({ prepared }: { prepared: PreparedDetail }) {
  const attention = prepared.answer_sheet.answers.filter((a) => a.needs_attention);
  return (
    <div className="space-y-8">
      {attention.length > 0 ? <NeedsYou answers={attention} /> : null}
      <ResumePreview prepared={prepared} />
      <AnswerSheetTable answers={prepared.answer_sheet.answers} />
      <Letter letter={prepared.cover_letter} />
      <TailoringDiffView diff={prepared.tailoring_diff} />
    </div>
  );
}

function NeedsYou({ answers }: { answers: AnswerEntry[] }) {
  return (
    <section>
      <SectionTitle aside={`${answers.length} field${answers.length === 1 ? "" : "s"}`}>
        Needs you
      </SectionTitle>
      <Card className="divide-y divide-border">
        {answers.map((answer) => (
          <div key={answer.key} className="px-4 py-3">
            <div className="num text-sm text-warn">{answer.label}</div>
            <p className="mt-1 text-xs leading-relaxed text-ink-2">
              {answer.note || "no value in config/profile.yaml, so the form field is left blank"}
            </p>
          </div>
        ))}
      </Card>
    </section>
  );
}

function ResumePreview({ prepared }: { prepared: PreparedDetail }) {
  const coverage = prepared.tailoring_diff.body_coverage;
  const moved = coverage ? coverage.after - coverage.before : 0;
  return (
    <section>
      <SectionTitle
        aside={
          <span className="num">
            {prepared.resume_variant} · {prepared.resume_page_count}pp ·{" "}
            {prepared.bullets_selected.length} bullets
          </span>
        }
      >
        Tailored resume
      </SectionTitle>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <a
          href={`/api/resume/${prepared.job_id}`}
          target="_blank"
          rel="noreferrer"
          className="label rounded border border-accent-700 bg-accent/10 px-2 py-1 text-accent-300 hover:bg-accent/20"
        >
          open pdf
        </a>
        <a
          href={`/api/resume/${prepared.job_id}?format=docx`}
          className="label rounded border border-border bg-track px-2 py-1 text-ink-2 hover:text-ink"
        >
          download docx
        </a>
        {coverage ? (
          <Chip tone={moved > 0.001 ? "accent" : "muted"}>
            body keywords {pct(coverage.before)} to {pct(coverage.after)}
          </Chip>
        ) : null}
        {prepared.tailoring_diff.unmatched_posting_tags.length > 0 ? (
          <Chip
            tone="warn"
            title="Named in the posting and absent from the resume. This is the list worth reading."
          >
            {prepared.tailoring_diff.unmatched_posting_tags.length} unmatched
          </Chip>
        ) : null}
      </div>
      <Card className="overflow-hidden">
        <object
          data={`/api/resume/${prepared.job_id}#view=FitH`}
          type="application/pdf"
          className="h-[38rem] w-full"
          aria-label="the tailored resume"
        >
          <div className="px-4 py-6 text-xs text-ink-2">
            Your browser will not preview a PDF inline.{" "}
            <a className="text-accent" href={`/api/resume/${prepared.job_id}`}>
              Open it in a new tab
            </a>
            .
          </div>
        </object>
      </Card>
    </section>
  );
}

function AnswerSheetTable({ answers }: { answers: AnswerEntry[] }) {
  const filled = answers.filter((a) => !a.needs_attention);
  return (
    <section>
      <SectionTitle aside={`${filled.length} of ${answers.length} answered`}>
        Answer sheet
      </SectionTitle>
      <Card className="overflow-x-auto">
        <table className="w-full min-w-[34rem] text-left text-xs">
          <thead>
            <tr className="border-b border-border">
              <th className="label px-4 py-2 font-normal">field</th>
              <th className="label px-4 py-2 font-normal">answer</th>
              <th className="label px-4 py-2 font-normal">from</th>
            </tr>
          </thead>
          <tbody>
            {answers.map((answer) => (
              <tr key={answer.key} className="border-b border-border/60 last:border-0">
                <td className="px-4 py-2 align-top text-ink-2">{answer.label}</td>
                <td className="num px-4 py-2 align-top">
                  {answer.value === null ? (
                    <span className="text-warn">left for you</span>
                  ) : answer.source === "eeo_lock" ? (
                    <span className="text-ink-3">{answer.value}</span>
                  ) : (
                    <span className="text-ink">{answer.value}</span>
                  )}
                </td>
                <td className="label px-4 py-2 align-top text-ink-3">
                  {answer.source.replace(/_/g, " ")}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>
      <p className="mt-2 text-xs leading-relaxed text-ink-3">
        Demographic questions are answered with a refusal and there is no setting here that
        changes it. Self identification is voluntary; if you want to answer one, write it in
        config/eeo_override.yaml.
      </p>
    </section>
  );
}

function Letter({ letter }: { letter: CoverLetter }) {
  if (!letter?.text) return null;
  return (
    <section>
      <SectionTitle aside={<Chip tone="warn">needs review</Chip>}>Cover letter</SectionTitle>
      <Card className="px-4 py-4">
        <pre className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-ink-2">
          {letter.text}
        </pre>
      </Card>
      <p className="mt-2 text-xs leading-relaxed text-ink-3">{letter.review_note}</p>
    </section>
  );
}

function TailoringDiffView({ diff }: { diff: TailoringDiff }) {
  return (
    <section>
      <SectionTitle aside={<span className="num">{diff.summary_variant}</span>}>
        Why this version
      </SectionTitle>
      <Card className="px-4 py-3">
        <p className="text-xs leading-relaxed text-ink-2">{diff.summary_reason}</p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {diff.variants_considered.map((variant) => (
            <Chip
              key={variant.id}
              tone={variant.id === diff.summary_variant ? "accent" : "muted"}
              title={variant.matched.join(", ") || "no tag overlap"}
            >
              {variant.id} {variant.score.toFixed(1)}
            </Chip>
          ))}
        </div>
      </Card>

      <div className="mt-3 space-y-3">
        {diff.roles.map((role) => (
          <Card key={role.role_id} className="px-4 py-3">
            <div className="num text-sm text-ink">{role.header}</div>
            <ul className="mt-2 space-y-2">
              {role.kept.map((bullet) => (
                <li key={bullet.id} className="flex gap-2">
                  <span className="mt-0.5 text-accent">+</span>
                  <div className="min-w-0">
                    <p className="text-xs leading-relaxed text-ink-2">{bullet.text}</p>
                    <p className="label mt-0.5 text-ink-3">
                      {bullet.id} · {bullet.reason}
                    </p>
                  </div>
                </li>
              ))}
              {role.dropped.map((bullet) => (
                <li key={bullet.id} className="flex gap-2 opacity-55">
                  <span className="mt-0.5 text-ink-3">-</span>
                  <div className="min-w-0">
                    <p className="text-xs leading-relaxed text-ink-3 line-through decoration-ink-3/40">
                      {bullet.text}
                    </p>
                    <p className="label mt-0.5 text-ink-3">
                      {bullet.id} · {bullet.reason}
                    </p>
                  </div>
                </li>
              ))}
            </ul>
          </Card>
        ))}
      </div>

      {diff.unmatched_posting_tags.length > 0 ? (
        <Card className="mt-3 px-4 py-3">
          <div className="label">asked for and not on the resume</div>
          <div className="mt-2 flex flex-wrap gap-1.5">
            {diff.unmatched_posting_tags.map((tag) => (
              <Chip key={tag} tone="warn">
                {tag}
              </Chip>
            ))}
          </div>
          <p className="mt-2 text-xs leading-relaxed text-ink-3">
            Nothing was added to cover these. If one keeps appearing across postings you score
            well on, that is the signal worth acting on, and the place to act is the master
            resume rather than this application.
          </p>
        </Card>
      ) : null}
    </section>
  );
}

function pct(value: number): string {
  return `${Math.round(value * 100)}%`;
}
