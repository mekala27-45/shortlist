"use client";

import { useState, useTransition } from "react";
import { markSubmittedAction } from "@/app/actions";
import type { ApplicationStatus } from "@/lib/types";

/**
 * The closing half of the design decision.
 *
 * Nothing in this system submits an application. This button does not submit
 * one either: it records that you already did, after you clicked the employer's
 * own submit button in your own browser. Every number on the analytics page is
 * anchored to one of these, which is why it asks for a confirmation rather than
 * firing on the first click.
 *
 * ``alreadySent`` comes from the server and is what makes the answer stick.
 * Without it the component only remembered inside a single page view, so
 * navigating back to the list showed an unpressed button for an application
 * that had already gone out, and there was no way to tell which was which.
 *
 * It is a boolean and not a status check, deliberately. Deciding "does this
 * count as sent" from a list of status names kept in the browser is how the UI
 * ends up disagreeing with the state machine, and the direction it disagrees is
 * always "you have not applied to something you applied to".
 */
export function SubmittedButton({
  jobId,
  alreadySent = false,
  status,
  compact = false,
}: {
  jobId: string;
  alreadySent?: boolean;
  status?: ApplicationStatus;
  compact?: boolean;
}) {
  const [confirming, setConfirming] = useState(false);
  const [justDone, setJustDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

  if (justDone || alreadySent) {
    const label = status && status !== "submitted" ? status.replace(/_/g, " ") : "sent";
    return (
      <span
        className="label rounded border border-good/40 bg-good/10 px-2 py-1 text-good"
        title="you recorded this as submitted"
      >
        {label}
      </span>
    );
  }

  if (!confirming) {
    return (
      <button
        type="button"
        onClick={() => setConfirming(true)}
        className="label rounded border border-border bg-track px-2 py-1 text-ink-2 hover:text-ink"
      >
        {compact ? "mark sent" : "I submitted this"}
      </button>
    );
  }

  return (
    <span className="flex items-center gap-1.5">
      <span className="label text-ink-3">did you click submit?</span>
      <button
        type="button"
        disabled={pending}
        onClick={() =>
          startTransition(async () => {
            setError(null);
            const result = await markSubmittedAction(jobId);
            if (result.ok) setJustDone(true);
            else setError(result.error);
          })
        }
        className="label rounded border border-good/40 bg-good/10 px-2 py-1 text-good disabled:opacity-50"
      >
        yes
      </button>
      <button
        type="button"
        onClick={() => setConfirming(false)}
        className="label rounded border border-border px-2 py-1 text-ink-3 hover:text-ink-2"
      >
        no
      </button>
      {error ? <span className="label text-bad">{error}</span> : null}
    </span>
  );
}
