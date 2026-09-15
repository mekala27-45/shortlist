import Link from "next/link";
import { Card, Chip, Empty, SectionTitle, Stat } from "@/components/primitives";
import { ApiError, api } from "@/lib/api";
import { relativeDays } from "@/lib/format";
import type { DigestPayload, FollowUp, ReviewMessage } from "@/lib/types";

export const dynamic = "force-dynamic";

/**
 * What came back, and what is about to expire.
 *
 * Deadlines lead, because they are the only thing on this page that stops being
 * actionable if it is read a day late. Then the follow ups, which have a copy
 * button and no send button, because the Gmail scope is read only and this
 * system cannot send mail. Then the review queue: mail the matcher could not
 * place, kept rather than dropped.
 */
export default async function InboxPage() {
  let digest: DigestPayload;
  let followUps: FollowUp[];
  let review: ReviewMessage[];
  try {
    [digest, followUps, review] = await Promise.all([
      api.digest(24 * 7),
      api.followUps(),
      api.reviewQueue(),
    ]);
  } catch (cause) {
    return (
      <Card className="px-6 py-10">
        <div className="num text-sm text-bad">Could not load the inbox</div>
        <p className="mt-2 text-xs text-ink-2">
          {cause instanceof ApiError ? cause.message : String(cause)}
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-8">
      <section>
        <SectionTitle aside={`last 7 days`}>Inbox</SectionTitle>
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Stat
            value={digest.assessment_deadlines.length}
            label="assessments due"
            tone={digest.assessment_deadlines.length > 0 ? "warn" : "ink"}
            hint="the most avoidable loss there is"
          />
          <Stat value={followUps.length} label="follow ups drafted" hint="never sent for you" />
          <Stat value={digest.stale_applications.length} label="gone quiet" hint="14 days or more" />
          <Stat value={review.length} label="need a look" hint="could not be matched" />
        </div>
      </section>

      {digest.assessment_deadlines.length > 0 ? (
        <section>
          <SectionTitle aside="these expire">Assessments due</SectionTitle>
          <Card className="divide-y divide-border">
            {digest.assessment_deadlines.map((item) => (
              <div key={item.job_id} className="flex flex-wrap items-center gap-3 px-4 py-3">
                <Chip tone={(item.due_in_days ?? 0) <= 1 ? "bad" : "warn"}>
                  {(item.due_in_days ?? 0) <= 0
                    ? "due today"
                    : `${item.due_in_days} day${item.due_in_days === 1 ? "" : "s"}`}
                </Chip>
                <Link href={`/job/${item.job_id}`} className="min-w-0 flex-1 hover:text-accent">
                  <div className="truncate text-sm">{item.title}</div>
                  <div className="num truncate text-xs text-ink-3">
                    {item.company}
                    {item.platform ? ` · ${item.platform}` : ""}
                  </div>
                </Link>
              </div>
            ))}
          </Card>
        </section>
      ) : null}

      <section>
        <SectionTitle aside="drafted, not sent">Follow ups</SectionTitle>
        {followUps.length === 0 ? (
          <Empty
            title="Nothing waiting on a follow up"
            detail="A draft appears here ten days after you submit an application that has had no reply. It is text with a copy button: the Gmail scope this system uses is read only, so it cannot send mail, which is why a follow up is always something you decided to send."
          />
        ) : (
          <div className="space-y-3">
            {followUps.map((draft) => (
              <Card key={draft.id} className="px-4 py-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <Link href={`/job/${draft.job_id}`} className="hover:text-accent">
                    <span className="text-sm">{draft.title}</span>
                    <span className="num ml-2 text-xs text-ink-3">{draft.company}</span>
                  </Link>
                  <span className="label">
                    {draft.days_since_submitted} days since you applied
                  </span>
                </div>
                <pre className="mt-3 whitespace-pre-wrap rounded border border-border bg-track px-3 py-2 font-sans text-xs leading-relaxed text-ink-2">
                  {`Subject: ${draft.subject}\n\n${draft.body}`}
                </pre>
                <p className="label mt-2 text-ink-3">
                  copy this into your own mail client. Nothing here can send it.
                </p>
              </Card>
            ))}
          </div>
        )}
      </section>

      <section>
        <SectionTitle aside="kept rather than dropped">Could not be matched</SectionTitle>
        {review.length === 0 ? (
          <Card className="px-4 py-3">
            <p className="text-xs leading-relaxed text-ink-3">
              Every classified message was matched to an application. When one cannot be, it lands
              here instead of being discarded: an unmatched rejection is still the most useful mail
              in the inbox.
            </p>
          </Card>
        ) : (
          <Card className="divide-y divide-border">
            {review.map((message) => (
              <div key={message.message_id} className="px-4 py-3">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <span className="truncate text-sm">{message.subject || "(no subject)"}</span>
                  <Chip tone="muted">{message.classification.replace(/_/g, " ")}</Chip>
                </div>
                <div className="num mt-1 text-xs text-ink-3">
                  {message.sender}
                  {message.received_at ? ` · ${relativeDays(message.received_at)}` : ""}
                </div>
                <p className="mt-1.5 text-xs leading-relaxed text-ink-2">{message.match_reason}</p>
              </div>
            ))}
          </Card>
        )}
      </section>
    </div>
  );
}
