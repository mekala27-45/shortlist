import {
  CoverageScatter,
  Funnel,
  Histogram,
  RateBars,
  VolumeBars,
} from "@/components/charts";
import { Card, Empty, SectionTitle, Stat } from "@/components/primitives";
import { ApiError, api } from "@/lib/api";
import type { Analytics } from "@/lib/types";

export const dynamic = "force-dynamic";

/**
 * The page the rest of the system exists to produce.
 *
 * Everything else makes applications easier to send. This is the only part that
 * can change what you do next, and the thing it has to do above all is refuse
 * to look more certain than it is. The caveats sit at the top rather than in a
 * footnote, and a rate from five applications renders as "1/5" rather than as
 * "20%".
 */
export default async function AnalyticsPage() {
  let data: Analytics;
  try {
    data = await api.analytics();
  } catch (cause) {
    return (
      <Card className="px-6 py-10">
        <div className="num text-sm text-bad">Could not load analytics</div>
        <p className="mt-2 text-xs text-ink-2">
          {cause instanceof ApiError ? cause.message : String(cause)}
        </p>
      </Card>
    );
  }

  const overall = data.response_rate.overall;
  const ttr = data.time_to_response;
  const submitted = data.funnel.find((s) => s.stage === "submitted")?.count ?? 0;

  return (
    <div className="space-y-8">
      <section>
        <SectionTitle
          aside={`sample floor ${data.min_sample} applications`}
        >
          Analytics
        </SectionTitle>
        <Card className="space-y-2 px-4 py-3">
          {data.caveats.map((caveat) => (
            <p key={caveat} className="text-xs leading-relaxed text-ink-2">
              {caveat}
            </p>
          ))}
        </Card>
      </section>

      <section>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat value={submitted} label="submitted" hint="by you, by hand" tone="accent" />
          <Stat
            value={
              overall.reliable && overall.response_rate !== null
                ? `${Math.round(overall.response_rate * 100)}%`
                : `${overall.responses}/${overall.applications}`
            }
            label="reply rate"
            hint={overall.reliable ? "a person replied" : "too few to read as a rate"}
          />
          <Stat
            value={ttr.median_days === null ? "n/a" : `${ttr.median_days}d`}
            label="median time to reply"
            hint={ttr.reliable ? `${ttr.count} replies` : "not enough replies yet"}
          />
          <Stat
            value={overall.positive}
            label="got past the first no"
            hint="assessment, screen or better"
          />
        </div>
      </section>

      <section>
        <SectionTitle aside="counted from the event log, not the current status">
          Funnel
        </SectionTitle>
        <Funnel stages={data.funnel} />
      </section>

      {submitted === 0 ? (
        <Empty
          title="Nothing has been submitted yet"
          detail="This system never submits an application, so nothing reaches this page until you click submit yourself and tell the dashboard. The charts below are built and waiting; they will start meaning something at around a dozen applications."
        />
      ) : null}

      <div className="grid gap-8 lg:grid-cols-2">
        <RateBars
          title="Reply rate by source"
          aside="which adapter found it"
          cohorts={data.response_rate.by_source}
          emptyNote="No applications have gone out yet."
        />
        <RateBars
          title="Reply rate by score band"
          aside="does the score track reality"
          cohorts={data.response_rate.by_band}
          emptyNote="No applications have gone out yet."
        />
        <RateBars
          title="Reply rate by how old the posting was"
          aside="the one lever that costs nothing"
          cohorts={data.response_rate.by_days_live_when_applied}
          emptyNote="No applications have gone out yet."
        />
        <RateBars
          title="Reply rate by salary transparency"
          cohorts={data.response_rate.by_salary_posted}
          emptyNote="No applications have gone out yet."
        />
      </div>

      <section>
        <SectionTitle aside="the resume A/B">Reply rate by summary variant</SectionTitle>
        <div className="mb-2 text-xs leading-relaxed text-ink-3">
          Which opening paragraph was on the resume. The variants are not randomised, they are
          chosen by the posting, so this compares postings as much as it compares resumes. It is
          still the only read you have on whether the tailoring is doing anything.
        </div>
        <RateBars
          title=""
          cohorts={data.response_rate.by_resume_variant}
          emptyNote="No applications have gone out yet."
        />
      </section>

      <div className="grid gap-8 lg:grid-cols-2">
        <section>
          <SectionTitle
            aside={
              ttr.median_days !== null ? (
                <span className="num">
                  p25 {ttr.p25_days}d · median {ttr.median_days}d · p75 {ttr.p75_days}d
                </span>
              ) : null
            }
          >
            Time to reply
          </SectionTitle>
          <Histogram
            buckets={ttr.distribution}
            emptyNote="Nobody has replied yet. Measured from when you submitted, not from when the posting was found."
          />
        </section>

        <section>
          <SectionTitle aside="is tailoring moving anything">Keyword coverage</SectionTitle>
          <CoverageScatter
            points={data.keyword_coverage.points}
            emptyNote="Nothing submitted yet, so there is nothing to plot coverage against."
          />
          <p className="mt-2 text-xs leading-relaxed text-ink-3">{data.keyword_coverage.note}</p>
        </section>
      </div>

      <section>
        <SectionTitle aside="applications against replies">Volume</SectionTitle>
        <VolumeBars
          weeks={data.volume}
          emptyNote="No applications in the last twelve weeks."
        />
      </section>

      <section>
        <SectionTitle aside="which ATS is worth using the driver on">
          Fill driver, by vendor
        </SectionTitle>
        {data.fill_reliability.length === 0 ? (
          <Card className="px-4 py-3">
            <p className="text-xs text-ink-3">The fill driver has not run yet.</p>
          </Card>
        ) : (
          <Card className="overflow-x-auto">
            <table className="w-full min-w-[34rem] text-left text-xs">
              <thead>
                <tr className="border-b border-border">
                  <th className="label px-4 py-2 font-normal">vendor</th>
                  <th className="label px-4 py-2 font-normal">runs</th>
                  <th className="label px-4 py-2 font-normal">filled</th>
                  <th className="label px-4 py-2 font-normal">left for you</th>
                  <th className="label px-4 py-2 font-normal">blocked</th>
                  <th className="label px-4 py-2 font-normal">submitted</th>
                </tr>
              </thead>
              <tbody>
                {data.fill_reliability.map((row) => (
                  <tr key={row.vendor} className="border-b border-border/60 last:border-0">
                    <td className="px-4 py-2 text-ink-2">{row.vendor}</td>
                    <td className="num px-4 py-2">{row.runs}</td>
                    <td className="num px-4 py-2 text-accent">{row.mean_fields_filled}</td>
                    <td className="num px-4 py-2 text-warn">{row.mean_left_for_you}</td>
                    <td className="num px-4 py-2">{row.blocked}</td>
                    <td className="num px-4 py-2 text-ink-3">{row.submitted}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </Card>
        )}
        <p className="mt-2 text-xs leading-relaxed text-ink-3">
          The submitted column is always zero and is here so the question has somewhere to look.
          Nothing in this system can submit an application.
        </p>
      </section>
    </div>
  );
}
