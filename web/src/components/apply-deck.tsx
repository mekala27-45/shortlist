"use client";

/**
 * The keyboard layer over the apply screen.
 *
 * Everything visible here is rendered on the server and handed in as children.
 * This component owns three things and nothing else: which keys move where,
 * the two write actions, and what happens after one of them succeeds, which is
 * that the deck advances on its own. Twenty five applications is an hour of
 * work, and an hour of work where every step needs a mouse is an hour nobody
 * finishes.
 *
 * Marking sent and skipping both move to the next job without being asked,
 * because the answer to "what now" after either of those is always the same and
 * making him click it is making him do the machine's job.
 */

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { markSubmittedAction, skipAction } from "@/app/actions";

export type DeckPosition = {
  index: number;
  total: number;
  jobId: string;
  applyUrl: string;
  alreadySent: boolean;
};

const SKIP_REASON = "skipped from the apply screen";

export function ApplyDeck({
  position,
  children,
}: {
  position: DeckPosition;
  children: React.ReactNode;
}) {
  const router = useRouter();
  const { index, total, jobId, applyUrl, alreadySent } = position;
  const [busy, setBusy] = useState<"sent" | "skip" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState(alreadySent);
  const [helpOpen, setHelpOpen] = useState(false);

  const atStart = index <= 0;
  const atEnd = index >= total - 1;

  const go = useCallback(
    (to: number) => {
      if (to < 0 || to >= total) return;
      // Typed routes check the literal, and a route with a query string is not
      // one of them. The same escape the filter links on Browse use.
      router.push(`/apply?i=${to}` as never, { scroll: true });
    },
    [router, total],
  );

  const open = useCallback(() => {
    window.open(applyUrl, "_blank", "noopener,noreferrer");
  }, [applyUrl]);

  const markSent = useCallback(async () => {
    if (busy || sent) return;
    setBusy("sent");
    setError(null);
    const result = await markSubmittedAction(jobId);
    setBusy(null);
    if (!result.ok) {
      setError(result.error);
      return;
    }
    setSent(true);
    if (!atEnd) go(index + 1);
  }, [busy, sent, jobId, atEnd, go, index]);

  const skip = useCallback(async () => {
    if (busy) return;
    setBusy("skip");
    setError(null);
    const result = await skipAction(jobId, SKIP_REASON);
    setBusy(null);
    if (result?.error) {
      setError(result.error);
      return;
    }
    if (!atEnd) go(index + 1);
    else router.refresh();
  }, [busy, jobId, atEnd, go, index, router]);

  useEffect(() => {
    // A shortcut that fires while someone is typing a skip reason is a bug, so
    // every handler stands down inside a field or a contenteditable.
    function typing(target: EventTarget | null): boolean {
      if (!(target instanceof HTMLElement)) return false;
      return (
        target.isContentEditable ||
        ["INPUT", "TEXTAREA", "SELECT"].includes(target.tagName)
      );
    }

    function onKey(event: KeyboardEvent) {
      if (event.metaKey || event.ctrlKey || event.altKey || typing(event.target)) return;
      switch (event.key) {
        case "j":
        case "ArrowRight":
          event.preventDefault();
          go(index + 1);
          break;
        case "k":
        case "ArrowLeft":
          event.preventDefault();
          go(index - 1);
          break;
        case "o":
          event.preventDefault();
          open();
          break;
        case "s":
          event.preventDefault();
          void markSent();
          break;
        case "x":
          event.preventDefault();
          void skip();
          break;
        case "?":
          event.preventDefault();
          setHelpOpen((was) => !was);
          break;
        case "Escape":
          setHelpOpen(false);
          break;
      }
    }

    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, index, open, markSent, skip]);

  return (
    <div className="space-y-5">
      <Rail index={index} total={total} onPick={go} />

      <div className="flex flex-wrap items-center gap-2">
        <button
          type="button"
          onClick={open}
          className="label rounded border border-accent-700 bg-accent/10 px-3 py-1.5 text-accent transition-colors hover:bg-accent/20"
        >
          Open posting <Key>o</Key>
        </button>

        {sent ? (
          <span className="label rounded border border-good/40 bg-good/10 px-3 py-1.5 text-good">
            recorded as sent
          </span>
        ) : (
          <button
            type="button"
            onClick={() => void markSent()}
            disabled={busy !== null}
            className="label rounded border border-good/40 bg-good/10 px-3 py-1.5 text-good transition-colors hover:bg-good/20 disabled:opacity-50"
          >
            {busy === "sent" ? "recording" : "I submitted this"} <Key>s</Key>
          </button>
        )}

        <button
          type="button"
          onClick={() => void skip()}
          disabled={busy !== null}
          className="label rounded border border-border bg-track px-3 py-1.5 text-ink-2 transition-colors hover:text-ink disabled:opacity-50"
        >
          {busy === "skip" ? "skipping" : "Not for me"} <Key>x</Key>
        </button>

        <div className="ml-auto flex items-center gap-2">
          <NavButton disabled={atStart} onClick={() => go(index - 1)} label="prev">
            k
          </NavButton>
          <NavButton disabled={atEnd} onClick={() => go(index + 1)} label="next">
            j
          </NavButton>
          <button
            type="button"
            onClick={() => setHelpOpen((was) => !was)}
            aria-expanded={helpOpen}
            className="label rounded border border-border px-2 py-1.5 text-ink-3 hover:text-ink-2"
          >
            ?
          </button>
        </div>
      </div>

      {error ? (
        <p className="num rounded border border-bad/40 bg-bad/10 px-3 py-2 text-xs text-bad">
          {error}
        </p>
      ) : null}

      {helpOpen ? <Help /> : null}

      {children}

      <div className="flex items-center justify-between border-t border-border pt-4">
        <NavButton disabled={atStart} onClick={() => go(index - 1)} label="previous">
          k
        </NavButton>
        <span className="label text-ink-3">
          nothing here submits anything. The employer&apos;s button is yours to press.
        </span>
        <NavButton disabled={atEnd} onClick={() => go(index + 1)} label="next">
          j
        </NavButton>
      </div>
    </div>
  );
}

/**
 * One tick per job in the batch, the current one filled.
 *
 * A progress bar would say how far along he is. This says that and also lets
 * him jump, which is what he actually wants when he recognises a company four
 * cards back.
 */
function Rail({
  index,
  total,
  onPick,
}: {
  index: number;
  total: number;
  onPick: (to: number) => void;
}) {
  return (
    <div className="flex items-center gap-2">
      <div className="flex min-w-0 flex-1 gap-[3px]">
        {Array.from({ length: total }, (_, i) => (
          <button
            key={i}
            type="button"
            onClick={() => onPick(i)}
            aria-label={`job ${i + 1} of ${total}`}
            aria-current={i === index ? "step" : undefined}
            className={`h-1.5 flex-1 rounded-sm transition-colors ${
              i === index
                ? "bg-accent"
                : i < index
                  ? "bg-accent-700 hover:bg-accent-600"
                  : "bg-track hover:bg-border"
            }`}
          />
        ))}
      </div>
      <span className="num shrink-0 text-xs text-ink-3">
        <span className="text-ink">{index + 1}</span> / {total}
      </span>
    </div>
  );
}

function NavButton({
  disabled,
  onClick,
  label,
  children,
}: {
  disabled: boolean;
  onClick: () => void;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      disabled={disabled}
      className="label rounded border border-border px-2.5 py-1.5 text-ink-2 transition-colors hover:text-ink disabled:opacity-30 disabled:hover:text-ink-2"
    >
      {label} <Key>{children}</Key>
    </button>
  );
}

function Key({ children }: { children: React.ReactNode }) {
  return (
    <kbd className="num ml-1 rounded border border-border bg-ground px-1 text-[0.625rem] text-ink-3">
      {children}
    </kbd>
  );
}

function Help() {
  const keys: Array<[string, string]> = [
    ["j / →", "next job"],
    ["k / ←", "previous job"],
    ["o", "open the posting in a new tab"],
    ["s", "record that you submitted it, then move on"],
    ["x", "not for me, then move on"],
    ["?", "show or hide this"],
  ];
  return (
    <div className="fade-in rounded-lg border border-border bg-raised px-4 py-3">
      <dl className="grid gap-x-6 gap-y-1.5 sm:grid-cols-2">
        {keys.map(([key, what]) => (
          <div key={key} className="flex items-baseline gap-3">
            <dt className="num w-16 shrink-0 text-xs text-accent-300">{key}</dt>
            <dd className="text-xs text-ink-2">{what}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
