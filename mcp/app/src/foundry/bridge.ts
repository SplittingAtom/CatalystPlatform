import type { App } from "@modelcontextprotocol/ext-apps";
import { appBridge, type Bridge } from "../bridge";

/**
 * The Foundry Workspace Picker's host surface: everything the shared Bridge
 * offers plus ui/open-link, so clicking an application opens it in a new
 * browser tab or window (owner ask 2026-11-07). Kept out of the shared Bridge
 * so the three lake apps' bundles stay byte-identical (their hashes are
 * pinned by connected hosts) and link-free (spec M11), which
 * scripts/artifact-rules.mjs enforces per source file.
 */
export interface FoundryBridge extends Bridge {
  /** Whether the host implements ui/open-link (Kobe does not, as of 2026-11-07). */
  canOpenLinks(): boolean;
  /** Asks the host to open an https URL outside the app. */
  openLink(url: string): Promise<void>;
}

export function foundryBridge(app: App): FoundryBridge {
  return {
    ...appBridge(app),
    canOpenLinks() {
      return app.getHostCapabilities()?.openLinks !== undefined;
    },
    async openLink(url) {
      const r = await app.openLink({ url });
      if (r.isError) throw new Error("The host did not open the link.");
    },
  };
}
