"use client";

import { useState, useTransition } from "react";
import { markSubmittedAction } from "@/app/actions";

/**
 * The closing half of the design decision.
 *
 * Nothing in this system submits an application. This button does not submit
 * one either: it records that you already did, after you clicked the employer's
 * own submit button in your own browser. Every number on the analytics page is
 * anchored to one of these, which is why it asks for a confirmation rather than
 * firing on the first click.
 */
export function SubmittedButton({ jobId, compact = false }: { jobId: string; compact?: boolean }) {
  const [confirming, setConfirming] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pending, startTransition] = useTransition();

  if (done) {
    return <span className="label rounded border border-good/40 bg-good/10 px-2 py-1 text-good">submitted</span>;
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
            if (result.ok) setDone(true);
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
