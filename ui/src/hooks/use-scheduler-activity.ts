import { useState, useEffect, useRef } from "react";
import { getSchedulerHealth } from "@/lib/scheduler-api";

const POLL_INTERVAL_MS = 15_000;
const FLASH_DURATION_MS = 3_000;

/**
 * Polls /scheduler/health and returns true for a brief flash
 * whenever `jobs_last_hour` increases (i.e. a job just completed).
 */
export function useSchedulerActivity(enabled: boolean) {
  const [active, setActive] = useState(false);
  const prevCountRef = useRef<number | null>(null);
  const flashTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(() => {
    if (!enabled) return;

    const poll = async () => {
      const result = await getSchedulerHealth();
      if (!result.data) return;

      const count = result.data.jobs_last_hour;
      const prev = prevCountRef.current;

      // On first poll just record baseline; on subsequent polls
      // flash green when count goes up.
      if (prev !== null && count > prev) {
        setActive(true);
        if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
        flashTimerRef.current = setTimeout(() => setActive(false), FLASH_DURATION_MS);
      }

      prevCountRef.current = count;
    };

    poll();
    const id = setInterval(poll, POLL_INTERVAL_MS);

    return () => {
      clearInterval(id);
      if (flashTimerRef.current) clearTimeout(flashTimerRef.current);
    };
  }, [enabled]);

  return active;
}
