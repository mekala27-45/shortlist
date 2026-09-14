import { NextResponse } from "next/server";
import { fetchArtifact } from "@/lib/api";

/**
 * Proxy for one generated resume.
 *
 * The API is server side only, so the browser cannot fetch a PDF from it
 * directly, and an inline preview is worth more than a download button when the
 * point of the page is to read the document before sending it.
 *
 * The id goes into a fixed path shape and nothing else, and the upstream route
 * only serves files the prepare step wrote into the artifact directory, so this
 * cannot be turned into a general file reader by anything a caller supplies.
 */
export const dynamic = "force-dynamic";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export async function GET(
  request: Request,
  { params }: { params: Promise<{ id: string }> },
): Promise<Response> {
  const { id } = await params;
  if (!UUID.test(id)) {
    return NextResponse.json({ detail: "not a posting id" }, { status: 400 });
  }

  const wantsDocx = new URL(request.url).searchParams.get("format") === "docx";
  const upstream = await fetchArtifact(
    `/prepared/${id}/${wantsDocx ? "resume.docx" : "resume.pdf"}`,
  );
  if (!upstream.ok) {
    return NextResponse.json(
      { detail: "no resume has been prepared for this posting" },
      { status: upstream.status },
    );
  }

  return new Response(upstream.body, {
    status: 200,
    headers: {
      "content-type":
        upstream.headers.get("content-type") ??
        (wantsDocx
          ? "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
          : "application/pdf"),
      "content-disposition": upstream.headers.get("content-disposition") ?? "inline",
      "cache-control": "no-store",
    },
  });
}
