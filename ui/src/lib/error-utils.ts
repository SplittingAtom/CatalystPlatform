import type { ApiError } from "@/types/errors";

export function parseApiError(error: unknown): ApiError {
  if (error instanceof Response) {
    return {
      code: `HTTP_${error.status}`,
      message: error.statusText || "Request failed",
      status: error.status,
    };
  }

  if (error instanceof Error) {
    if (error.message.includes("fetch") || error.message.includes("network") || error.message.includes("Failed to fetch")) {
      return {
        code: "NETWORK_ERROR",
        message: "Unable to connect to the server. Check your network connection.",
      };
    }

    return {
      code: "UNKNOWN_ERROR",
      message: error.message,
    };
  }

  if (typeof error === "object" && error !== null) {
    const obj = error as Record<string, unknown>;

    if (typeof obj.detail === "string") {
      return {
        code: (typeof obj.code === "string" ? obj.code : "API_ERROR"),
        message: obj.detail,
        status: typeof obj.status === "number" ? obj.status : undefined,
      };
    }

    if (typeof obj.error === "string") {
      return {
        code: (typeof obj.code === "string" ? obj.code : "API_ERROR"),
        message: obj.error,
        status: typeof obj.status === "number" ? obj.status : undefined,
      };
    }

    if (typeof obj.message === "string") {
      return {
        code: (typeof obj.code === "string" ? obj.code : "API_ERROR"),
        message: obj.message,
        status: typeof obj.status === "number" ? obj.status : undefined,
      };
    }
  }

  if (typeof error === "string") {
    return {
      code: "UNKNOWN_ERROR",
      message: error,
    };
  }

  return {
    code: "UNKNOWN_ERROR",
    message: "An unexpected error occurred",
  };
}

export function getErrorMessage(error: unknown): string {
  return parseApiError(error).message;
}
