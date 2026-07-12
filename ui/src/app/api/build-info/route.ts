import { readFileSync } from "fs";
import { join } from "path";
import { NextResponse } from "next/server";

// Module init happens once per server process, so this is the UI server's
// start time — i.e. when this pod was last deployed or restarted.
const startedAt = new Date().toISOString();

export const dynamic = "force-dynamic";

function readBuildTime(): string | null {
  try {
    // Stamped by ui/Dockerfile at image build time; absent in `npm run dev`.
    const value = readFileSync(join(process.cwd(), ".build-time"), "utf8").trim();
    return value || null;
  } catch {
    return null;
  }
}

export function GET() {
  return NextResponse.json({
    service: "ui",
    git_sha: process.env.GIT_SHA || "unknown",
    image_built_at: readBuildTime(),
    started_at: startedAt,
    uptime_seconds:
      Math.round((Date.now() - new Date(startedAt).getTime()) / 100) / 10,
    node_version: process.version,
  });
}
