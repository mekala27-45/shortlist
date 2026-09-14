/** Presentation helpers. Every number on this dashboard is formatted here. */

const MONEY = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  maximumFractionDigits: 0,
});

export function salaryRange(
  min: number | null,
  max: number | null,
  currency: string | null,
): string | null {
  if (min === null && max === null) return null;
  const format = (value: number) =>
    currency && currency !== "USD"
      ? `${currency} ${Math.round(value).toLocaleString("en-US")}`
      : MONEY.format(value);
  if (min !== null && max !== null) return `${format(min)} to ${format(max)}`;
  return format((min ?? max) as number);
}

export function relativeDays(iso: string | null): string {
  if (!iso) return "unknown";
  const days = Math.floor((Date.now() - new Date(iso).getTime()) / 86_400_000);
  if (days <= 0) return "today";
  if (days === 1) return "yesterday";
  if (days < 30) return `${days} days ago`;
  const months = Math.floor(days / 30);
  return months === 1 ? "a month ago" : `${months} months ago`;
}

export function shortDate(iso: string | null): string {
  if (!iso) return "unknown";
  return new Date(iso).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export function bandLabel(band: string | null): string {
  switch (band) {
    case "tier_a":
      return "Tier A";
    case "tier_b":
      return "Tier B";
    case "tier_c":
      return "Tier C";
    case "archive":
      return "Archive";
    default:
      return "Unscored";
  }
}

const ACRONYMS: Record<string, string> = {
  ml: "ML",
  ai: "AI",
  mlops: "MLOps",
  nlp: "NLP",
  llm: "LLM",
  recsys: "RecSys",
};

export function roleLabel(role: string): string {
  return role
    .split("_")
    .map((word) => ACRONYMS[word] ?? word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

export function statusLabel(status: string): string {
  return status.replace(/_/g, " ");
}

export function duration(seconds: number): string {
  if (seconds < 60) return `${seconds.toFixed(1)}s`;
  const minutes = Math.floor(seconds / 60);
  return `${minutes}m ${Math.round(seconds % 60)}s`;
}
