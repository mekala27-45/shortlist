import Link from "next/link";

export default function NotFound() {
  return (
    <div className="rounded-lg border border-border bg-card px-6 py-12 text-center">
      <div className="num text-sm text-ink-2">No posting with that id</div>
      <p className="mx-auto mt-2 max-w-md text-xs leading-relaxed text-ink-3">
        It may have been closed and removed, or the link is from a different database.
      </p>
      <Link href="/" className="label mt-4 inline-block text-accent hover:underline">
        back to today
      </Link>
    </div>
  );
}
