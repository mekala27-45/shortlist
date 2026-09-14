"use client";

export default function Error({ error, reset }: { error: Error; reset: () => void }) {
  return (
    <div className="rounded-lg border border-bad/40 bg-card px-6 py-10">
      <div className="num text-sm text-bad">Something broke rendering this page</div>
      <p className="num mt-2 max-w-2xl text-xs leading-relaxed text-ink-2">{error.message}</p>
      <button
        type="button"
        onClick={reset}
        className="label mt-4 rounded border border-border px-3 py-1.5 text-ink-2 hover:text-ink"
      >
        try again
      </button>
    </div>
  );
}
