import type { Metadata } from "next";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: "shortlist",
  description: "A personal job pipeline. It never submits an application.",
};

const NAV = [
  { href: "/", label: "Today" },
  { href: "/apply", label: "Apply" },
  { href: "/browse", label: "Browse" },
  { href: "/pipeline", label: "Pipeline" },
  { href: "/inbox", label: "Inbox" },
  { href: "/market", label: "Market" },
  { href: "/analytics", label: "Analytics" },
] as const;

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-ground text-ink">
        <header className="sticky top-0 z-30 border-b border-border bg-ground/95 backdrop-blur">
          <div className="mx-auto flex max-w-7xl items-center gap-8 px-5 py-3">
            <Link href="/" className="num text-sm font-semibold tracking-tight text-accent">
              shortlist
            </Link>
            <nav className="flex gap-5">
              {NAV.map((item) => (
                <Link
                  key={item.href}
                  href={item.href}
                  className="label transition-colors hover:text-ink"
                >
                  {item.label}
                </Link>
              ))}
            </nav>
            <span
              className="label ml-auto hidden sm:inline"
              title="Submission is a human click. There is no endpoint that applies to a job."
            >
              submit stays human
            </span>
          </div>
        </header>
        <main className="mx-auto max-w-7xl px-5 py-8">{children}</main>
      </body>
    </html>
  );
}
