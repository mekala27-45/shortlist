"use client";

import { useState, useTransition } from "react";
import { skipAction } from "@/app/actions";

const REASONS = [
  "Too senior",
  "Missing a required skill",
  "Location does not work",
  "Not interested in the company",
  "Compensation too low",
  "Already applied",
] as const;

/**
 * Skipping with a reason.
 *
 * The reasons are the most useful qualitative signal this system collects.
 * "Asks for six years of Kubernetes" said forty times is a career direction
 * finding, not forty skipped jobs, which is why the button refuses to record a
 * skip without one.
 */
export function SkipButton({ jobId }: { jobId: string }) {
  const [open, setOpen] = useState(false);
  const [custom, setCustom] = useState("");
  const [pending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);

  function skip(reason: string) {
    setError(null);
    startTransition(async () => {
      const result = await skipAction(jobId, reason);
      if (result?.error) {
        setError(result.error);
        return;
      }
      setOpen(false);
    });
  }

  if (!open) {
    return (
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="label rounded border border-border px-3 py-1.5 text-ink-3 transition-colors hover:border-bad/50 hover:text-bad"
      >
        Skip
      </button>
    );
  }

  return (
    <div className="flex w-full flex-col gap-2 rounded border border-border bg-raised p-3">
      <span className="label">Why are you skipping this?</span>
      <div className="flex flex-wrap gap-1.5">
        {REASONS.map((reason) => (
          <button
            key={reason}
            type="button"
            disabled={pending}
            onClick={() => skip(reason)}
            className="label rounded border border-border px-2 py-1 text-ink-2 transition-colors hover:border-accent-700 hover:text-accent disabled:opacity-50"
          >
            {reason}
          </button>
        ))}
      </div>
      <div className="flex gap-2">
        <input
          value={custom}
          onChange={(event) => setCustom(event.target.value)}
          placeholder="or type a reason"
          className="num min-w-0 flex-1 rounded border border-border bg-card px-2 py-1 text-xs text-ink outline-none placeholder:text-ink-3 focus:border-accent-700"
        />
        <button
          type="button"
          disabled={pending || custom.trim().length === 0}
          onClick={() => skip(custom.trim())}
          className="label rounded border border-border px-2 py-1 text-ink-2 disabled:opacity-40"
        >
          Save
        </button>
        <button
          type="button"
          onClick={() => setOpen(false)}
          className="label rounded px-2 py-1 text-ink-3"
        >
          Cancel
        </button>
      </div>
      {error ? <span className="num text-[0.6875rem] text-bad">{error}</span> : null}
    </div>
  );
}
