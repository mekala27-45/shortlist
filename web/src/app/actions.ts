"use server";

import { revalidatePath } from "next/cache";
import { ApiError, record, skipJob } from "@/lib/api";

/**
 * Record a human decision not to apply.
 *
 * One of a small set of writes this dashboard can make, and not one of them
 * touches a job board. Nothing here applies to anything or sends anything.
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


/**
 * Record that the user submitted an application himself.
 *
 * Not a submit button. The employer's own submit button is the one that sends
 * an application, in the user's own browser, pressed by him. This writes down
 * that it happened, which is what makes the funnel real.
 */
export async function markSubmittedAction(
  jobId: string,
): Promise<{ ok: true } | { ok: false; error: string }> {
  try {
    await record.submitted(jobId);
  } catch (cause) {
    return {
      ok: false,
      error: cause instanceof ApiError ? cause.message : "could not record it",
    };
  }
  revalidatePath("/");
  revalidatePath("/pipeline");
  revalidatePath("/analytics");
  return { ok: true };
}


/** Record that a follow up draft was sent by hand, or dismissed. */
export async function followUpAction(
  draftId: number,
  what: "sent" | "dismissed",
): Promise<{ ok: true } | { ok: false; error: string }> {
  try {
    if (what === "sent") await record.followUpSent(draftId);
    else await record.followUpDismissed(draftId);
  } catch (cause) {
    return {
      ok: false,
      error: cause instanceof ApiError ? cause.message : "could not record it",
    };
  }
  revalidatePath("/inbox");
  return { ok: true };
}
