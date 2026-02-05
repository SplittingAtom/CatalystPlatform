import { Skeleton } from "@/components/ui/skeleton";

/**
 * Tree skeleton for catalog/table tree panels.
 * Shows 3 root items with 2 child placeholders each.
 */
export function TreeSkeleton() {
  return (
    <div className="space-y-3 py-2">
      {[1, 2, 3].map((i) => (
        <div key={i} className="space-y-2">
          <div className="flex items-center gap-2 px-2">
            <Skeleton className="h-4 w-4" />
            <Skeleton className="h-4 w-4 rounded" />
            <Skeleton className="h-4 w-24" />
          </div>
          {i <= 2 && (
            <div className="ml-8 space-y-1.5">
              <div className="flex items-center gap-2 px-2">
                <Skeleton className="h-3.5 w-3.5" />
                <Skeleton className="h-3.5 w-20" />
              </div>
              <div className="flex items-center gap-2 px-2">
                <Skeleton className="h-3.5 w-3.5" />
                <Skeleton className="h-3.5 w-28" />
              </div>
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/**
 * Card grid skeleton for dashboard cards.
 * Shows a 2x2 grid of card placeholders.
 */
export function CardGridSkeleton({ count = 4 }: { count?: number }) {
  return (
    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="border rounded-lg p-6 space-y-3">
          <Skeleton className="h-5 w-3/4" />
          <Skeleton className="h-4 w-1/2" />
          <div className="flex gap-2 pt-2">
            <Skeleton className="h-6 w-16 rounded-full" />
            <Skeleton className="h-6 w-20 rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}

/**
 * Table skeleton for data preview content.
 * Shows a header row + configurable body rows.
 */
export function TableSkeleton({ rows = 5, cols = 4 }: { rows?: number; cols?: number }) {
  return (
    <div className="border rounded-md overflow-hidden">
      <div className="bg-muted px-4 py-2 flex gap-4">
        {Array.from({ length: cols }).map((_, i) => (
          <Skeleton key={i} className="h-4 w-20" />
        ))}
      </div>
      <div className="divide-y">
        {Array.from({ length: rows }).map((_, i) => (
          <div key={i} className="px-4 py-2.5 flex gap-4">
            {Array.from({ length: cols }).map((_, j) => (
              <Skeleton key={j} className={`h-4 ${j === 0 ? "w-24" : j === 1 ? "w-32" : "w-16"}`} />
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}

/**
 * Detail panel skeleton for catalog detail view.
 * Shows stat cards + table skeleton.
 */
export function DetailPanelSkeleton() {
  return (
    <div className="space-y-6">
      <div className="grid grid-cols-4 gap-4">
        {[1, 2, 3, 4].map((i) => (
          <div key={i} className="border rounded-lg p-6 space-y-2">
            <Skeleton className="h-7 w-12" />
            <Skeleton className="h-4 w-20" />
          </div>
        ))}
      </div>
      <div className="space-y-3">
        <Skeleton className="h-5 w-32" />
        <TableSkeleton rows={3} cols={3} />
      </div>
    </div>
  );
}

/**
 * Tab skeleton matching each tab's layout pattern.
 * Used as loading fallback for dynamically imported tab components.
 */
export function TabSkeleton({ type }: { type: "tree" | "cards" | "query" | "editor" | "pipeline" | "log" }) {
  switch (type) {
    case "tree":
      return (
        <div className="flex gap-6 h-full">
          <div className="w-64 lg:w-80"><TreeSkeleton /></div>
          <div className="flex-1"><DetailPanelSkeleton /></div>
        </div>
      );
    case "cards":
      return <CardGridSkeleton count={4} />;
    case "query":
      return (
        <div className="flex gap-4 h-full">
          <div className="w-60 lg:w-72"><TreeSkeleton /></div>
          <div className="flex-1 flex flex-col gap-4">
            <Skeleton className="h-[300px] rounded-lg" />
            <Skeleton className="h-[200px] rounded-lg" />
          </div>
        </div>
      );
    case "editor":
      return (
        <div className="flex h-full">
          <div className="w-64"><TreeSkeleton /></div>
          <div className="flex-1"><Skeleton className="h-full rounded-lg" /></div>
          <div className="w-72"><TreeSkeleton /></div>
        </div>
      );
    case "pipeline":
      return (
        <div className="flex h-full gap-4">
          <Skeleton className="w-64 h-full rounded-lg" />
          <Skeleton className="flex-1 h-full rounded-lg" />
          <Skeleton className="w-[450px] h-full rounded-lg" />
        </div>
      );
    case "log":
      return (
        <div className="flex flex-col gap-4 h-full">
          <Skeleton className="h-10 w-full rounded-lg" />
          <Skeleton className="flex-1 rounded-lg" />
        </div>
      );
  }
}

/**
 * App initialization skeleton with logo pulse.
 */
export function AppInitSkeleton() {
  return (
    <div className="h-screen flex flex-col items-center justify-center bg-background gap-4">
      <div className="animate-pulse">
        <svg
          xmlns="http://www.w3.org/2000/svg"
          viewBox="0 0 64 64"
          className="h-12 w-12 text-muted-foreground"
          fill="currentColor"
          stroke="currentColor"
          aria-hidden="true"
        >
          <circle cx="32" cy="32" r="6" stroke="none" />
          <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" />
          <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" transform="rotate(60 32 32)" />
          <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" transform="rotate(-60 32 32)" />
          <circle cx="60" cy="32" r="4" stroke="none" />
          <circle cx="18" cy="8" r="4" stroke="none" />
          <circle cx="18" cy="56" r="4" stroke="none" />
        </svg>
      </div>
      <div className="space-y-2 flex flex-col items-center">
        <Skeleton className="h-4 w-32" />
        <Skeleton className="h-3 w-24" />
      </div>
    </div>
  );
}
