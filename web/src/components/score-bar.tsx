/**
 * One job's total score, as a thin horizontal bar.
 *
 * Magnitude on a common baseline, so the eye can rank a long list by bar length
 * alone and the number is there for the one row being read rather than for all
 * of them at once.
 *
 * The fill is four steps of the single accent hue, dim to bright, which is a
 * sequential scale and not four categorical colours: on this near black ground
 * brighter reads as more. The steps are monotonic in OKLab lightness (0.520,
 * 0.609, 0.797, 0.917) and every one of them clears 3:1 against the card
 * surface, so the bar is legible on its own and the band chip beside it carries
 * the name, which keeps identity off colour alone.
 */
export function ScoreBar({ score, band }: { score: number | null; band: string | null }) {
  const value = score ?? 0;
  const fill =
    band === "tier_a"
      ? "bg-accent-200"
      : band === "tier_b"
        ? "bg-accent"
        : band === "tier_c"
          ? "bg-accent-600"
          : "bg-accent-700";

  return (
    <div className="flex items-center gap-2">
      <div
        className="h-1.5 w-24 shrink-0 overflow-hidden rounded-sm bg-track"
        role="img"
        aria-label={`score ${value.toFixed(0)} out of 100`}
      >
        <div
          className={`h-full rounded-r-[4px] ${fill}`}
          style={{ width: `${Math.max(Math.min(value, 100), value > 0 ? 2 : 0)}%` }}
        />
      </div>
      <span className="num w-6 shrink-0 text-right text-xs text-ink">{value.toFixed(0)}</span>
    </div>
  );
}
