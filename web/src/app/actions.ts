"use server";

import { revalidatePath } from "next/cache";
import { ApiError, skipJob } from "@/lib/api";

/**
 * Record a human decision not to apply.
 *
 * One of exactly two writes this dashboard can make, and neither of them
 * touches a job board. Nothing here applies to anything.
 */
export async function skipAction(
  jobId: string,
  reason: string,
): Promise<{ error?: string } | undefined> {
  const trimmed = reason.trim();
  if (!trimmed) return { error: "a skip needs a reason" };
  try {
    await skipJob(jobId, trimmed);
  } catch (cause) {
    return { error: cause instanceof ApiError ? cause.message : "could not save the skip" };
  }
  revalidatePath("/");
  revalidatePath("/pipeline");
  return undefined;
}
