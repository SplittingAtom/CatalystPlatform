import { getRuntimeTransfer, transferRuntime, type RuntimeTransfer } from "./api";

const POLL_MS = 2000;
/** A few missed answers in a row (the service restarting) do not end the wait. */
const MAX_MISSES = 15;

const sleep = (ms: number) => new Promise<void>((resolve) => { setTimeout(resolve, ms); });

/** Transfer an application and wait for the outcome. The server goes on by
 * itself when this page is closed. Throws the server's reason when it failed. */
export async function transferApplication(
  id: string, email: string, wait: (ms: number) => Promise<void> = sleep,
): Promise<RuntimeTransfer> {
  let transfer = await transferRuntime(id, email);
  let misses = 0;
  while (transfer.done === false) {
    await wait(POLL_MS);
    try {
      transfer = await getRuntimeTransfer(id, transfer.transfer_id);
      misses = 0;
    } catch {
      misses += 1;
      if (misses >= MAX_MISSES) {
        throw new Error("The transfer was started, but how it ended could not be read. "
          + "Reload the page to see who owns the application.");
      }
    }
  }
  if (transfer.status === "failed") throw new Error(transfer.reason ?? "The transfer failed");
  return transfer;
}
