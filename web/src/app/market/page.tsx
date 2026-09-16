/**
 * What the pipeline is finding, rather than what to do about it.
 *
 * Analytics measures outcomes and needs dozens of applications before it means
 * anything. This page works from the first run, because it measures the market
 * rather than his results in it, and it answers the four questions the lists
 * cannot: which sources are worth keeping, how much experience is being asked
 * for, what is arriving day to day, and what these roles are built out of.
 *
 * The sources chart is the one with a decision attached. A source that returns
 * four hundred postings and no tier A ones is costing time rather than saving
 * it, and this is where that shows up as a number instead of a hunch.
 */

import {
  Discovery,
  SourceQuality,
  TopSkills,
  YearsAsked,
} from "@/components/market-charts";
import type { DiscoveryDay, SkillRow, SourceRow, YearRow } from "@/components/market-charts";
import { Card, Empty, SectionTitle, Stat } from "@/components/primitives";
import { api } from "@/lib/api";

export const dynamic = "force-dynamic";

/** What his resume says. The same figure the scorer works from. */
const CANDIDATE_YEARS = 4;

type Market = {
  by_source_band: SourceRow[];
  by_years: YearRow[];
  discovery: DiscoveryDay[];
  top_skills: SkillRow[];
  window_days: number;
};

export default async function MarketPage() {
  let market: Market;
  let openPostings = 0;
  try {
    const [data, stats] = await Promise.all([api.market(), api.stats()]);
    market = data as Market;
    openPostings = stats.open_postings;
  } catch (cause) {
    return (
      <Empty
        title="The API is not answering"
        detail={
          cause instanceof Error
            ? cause.message
            : "start it with 'uv run shortlist up' in a second window"
        }
      />
    );
  }

  const stated = market.by_years.filter((row) => row.judged);
  const unstated = market.by_years.find((row) => !row.judged)?.count ?? 0;
  const judged = stated.reduce((sum, row) => sum + row.count, 0);
  const reachable = stated
    .filter((row) => Number(row.bucket.split(" ")[0]) <= CANDIDATE_YEARS)
    .reduce((sum, row) => sum + row.count, 0);

  const best = market.by_source_band[0];
  const foundRecently = market.discovery.reduce((sum, day) => sum + day.count, 0);

  return (
    <div className="space-y-8">
      <section>
        <SectionTitle aside={`last ${market.window_days} days`}>The market</SectionTitle>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat value={openPostings.toLocaleString()} label="open postings" tone="accent" />
          <Stat
            value={foundRecently.toLocaleString()}
            label="found in the window"
            hint={`over ${market.discovery.length} ${market.discovery.length === 1 ? "day" : "days"}`}
          />
          <Stat
            value={judged === 0 ? "n/a" : `${Math.round((reachable / judged) * 100)}%`}
            label="in reach on experience"
            hint={`of the ${judged} that named a number`}
          />
          <Stat
            value={best ? best.source : "n/a"}
            label="best source"
            hint={best ? `${best.tier_a} tier A of ${best.total}` : undefined}
          />
        </div>
      </section>

      <section>
        <SectionTitle aside="ranked by tier A produced">Where the good roles come from</SectionTitle>
        <SourceQuality rows={market.by_source_band} />
        <p className="mt-2 text-xs leading-relaxed text-ink-3">
          Counted over distinct postings, not sightings, so an aggregator that reposts the same
          job three times is credited once. A source near the bottom of this list is a candidate
          for removal from <span className="num text-ink-2">config/sources.yaml</span>: it is
          spending a request budget and a rate limit on postings that never reach you.
        </p>
      </section>

      <div className="grid gap-8 lg:grid-cols-2">
        <section>
          <SectionTitle aside={`${unstated} named no number`}>
            How much experience it asks for
          </SectionTitle>
          <YearsAsked rows={market.by_years} candidateYears={CANDIDATE_YEARS} />
          <p className="mt-2 text-xs leading-relaxed text-ink-3">
            The ceiling lives in{" "}
            <span className="num text-ink-2">config/filters.yaml</span>. Before moving it, run{" "}
            <span className="num text-ink-2">uv run shortlist refilter --sweep</span>, which prints
            what every value from two to ten would cost against exactly this data.
          </p>
        </section>

        <section>
          <SectionTitle aside="tier A and B only">What these roles run on</SectionTitle>
          <TopSkills rows={market.top_skills} />
          <p className="mt-2 text-xs leading-relaxed text-ink-3">
            Required skills on the postings that score well. Not the same as the skill gap on
            Analytics, which is what you are short of. This is what the corner of the market you
            are aiming at is built out of, and it is still true in six months.
          </p>
        </section>
      </div>

      <section>
        <SectionTitle aside={`last ${market.window_days} days`}>What arrived</SectionTitle>
        <Discovery days={market.discovery} />
      </section>

      <Card className="px-4 py-3">
        <p className="text-xs leading-relaxed text-ink-3">
          Everything on this page is about postings, not applications. Nothing here depends on an
          outcome, which is why it works from the first run while{" "}
          <span className="num text-ink-2">/analytics</span> needs dozens of applications before
          its numbers mean anything.
        </p>
      </Card>
    </div>
  );
}
