"use client";

import { useEffect } from "react";

/**
 * Global error boundary for layout-level errors.
 *
 * Uses plain HTML/Tailwind only (no shadcn) since the component library
 * itself may be broken when this boundary is triggered.
 */
export default function GlobalError({
  error,
  reset,
}: {
  error: Error & { digest?: string };
  reset: () => void;
}) {
  useEffect(() => {
    console.error("Global error boundary caught:", error);
  }, [error]);

  return (
    <html>
      <body className="bg-background text-foreground">
        <div className="flex h-screen items-center justify-center p-8">
          <div className="text-center max-w-md space-y-4">
            <h2 className="text-red-600 text-xl font-semibold">
              Application Error
            </h2>
            <p className="text-gray-500 text-sm">
              {error.message || "A critical error occurred."}
            </p>
            <div className="flex gap-2 justify-center">
              <button
                onClick={reset}
                className="rounded-md bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
              >
                Try again
              </button>
              <button
                onClick={() => window.location.reload()}
                className="rounded-md border border-gray-300 px-4 py-2 text-sm font-medium hover:bg-gray-50"
              >
                Reload page
              </button>
            </div>
          </div>
        </div>
      </body>
    </html>
  );
}
