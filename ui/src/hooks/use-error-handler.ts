"use client";

import { useCallback } from "react";
import { toast } from "sonner";
import { getErrorMessage } from "@/lib/error-utils";

export function useErrorHandler() {
  const handleError = useCallback(
    (error: unknown, context?: string) => {
      const message = getErrorMessage(error);
      const description = context ? `${context}: ${message}` : message;
      toast.error(description);
    },
    []
  );

  const handleSuccess = useCallback((message: string) => {
    toast.success(message);
  }, []);

  return { handleError, handleSuccess };
}
