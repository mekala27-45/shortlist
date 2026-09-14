/**
 * Server side API access.
 *
 * Every call runs in a server component. The browser never talks to the API,
 * which means the API does not have to be publicly reachable and no credential
 * ever reaches a client bundle.
 *
 * Nothing is cached. This is a work queue: a card that is thirty seconds stale
 * is a card you act on twice.
 */

import type { JobDetail, Page, Run, Stats, TodayBatch, JobSummary } from "./types";

const BASE = process.env.SHORTLIST_API_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly path: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function get<T>(path: string, params?: Record<string, string | number | boolean | string[]>): Promise<T> {
  const url = new URL(path, BASE);
  for (const [key, value] of Object.entries(params ?? {})) {
    if (Array.isArray(value)) {
      for (const item of value) url.searchParams.append(key, String(item));
    } else {
      url.searchParams.set(key, String(value));
    }
  }

  let response: Response;
  try {
    response = await fetch(url, { cache: "no-store", headers: { accept: "application/json" } });
  } catch (cause) {
    throw new ApiError(
      `cannot reach the API at ${BASE}: ${cause instanceof Error ? cause.message : String(cause)}. ` +
        "Is it running, and is SHORTLIST_API_URL set?",
      0,
      path,
    );
  }
  if (!response.ok) {
    throw new ApiError(`${response.status} ${response.statusText}`, response.status, path);
  }
  return (await response.json()) as T;
}

export const api = {
  today: () => get<TodayBatch>("/jobs/today"),
  jobs: (params?: Record<string, string | number | boolean | string[]>) =>
    get<Page<JobSummary>>("/jobs", params),
  job: (id: string) => get<JobDetail>(`/jobs/${id}`),
  runs: (limit = 5) => get<Run[]>("/runs", { limit }),
  stats: () => get<Stats>("/stats"),
};

export async function skipJob(id: string, reason: string): Promise<void> {
  const url = new URL(`/jobs/${id}/skip`, BASE);
  url.searchParams.set("reason", reason);
  const response = await fetch(url, { method: "POST", cache: "no-store" });
  if (!response.ok) {
    throw new ApiError(`${response.status} ${response.statusText}`, response.status, url.pathname);
  }
}
