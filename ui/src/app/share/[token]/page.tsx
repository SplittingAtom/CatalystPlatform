"use client";

import { useState, useEffect, use } from "react";
import { Loader2, Lock, Eye, AlertCircle } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import {
  getSharedContent,
  verifySharePassword,
} from "@/lib/analytics-api";
import { ChartRenderer } from "@/components/bi/charts/chart-renderer";
import type { SharedContent } from "@/types/analytics";
import type { ChartExecuteResponse } from "@/types/bi";

// Shared dashboard viewer component
function SharedDashboardViewer({
  content,
}: {
  content: SharedContent;
}) {
  const { dashboard, charts } = content;
  const [chartData, setChartData] = useState<Record<string, ChartExecuteResponse>>({});
  const [chartErrors, setChartErrors] = useState<Record<string, string>>({});
  const [isLoading, setIsLoading] = useState(true);

  // Get the share token from the URL
  const shareToken = typeof window !== "undefined"
    ? window.location.pathname.split("/share/")[1]
    : "";

  // Execute all charts on mount using the shared chart execute endpoint
  useEffect(() => {
    const executeCharts = async () => {
      setIsLoading(true);
      const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

      const results: Record<string, ChartExecuteResponse> = {};
      const errors: Record<string, string> = {};

      for (const chart of charts) {
        if (!chart.id) {
          continue;
        }
        try {
          // Use the shared chart execute endpoint (public, no auth required)
          const response = await fetch(
            `${API_BASE}/analytics/share/${shareToken}/charts/${chart.id}/execute`,
            {
              method: "POST",
              headers: { "Content-Type": "application/json" },
            }
          );

          if (response.ok) {
            results[chart.id] = await response.json();
          } else {
            const errorText = await response.text();
            errors[chart.id] = errorText || "Failed to load chart data";
          }
        } catch (error) {
          errors[chart.id] = error instanceof Error ? error.message : "Network error";
        }
      }

      setChartData(results);
      setChartErrors(errors);
      setIsLoading(false);
    };

    if (charts.length > 0 && shareToken) {
      executeCharts();
    } else {
      setIsLoading(false);
    }
  }, [charts, shareToken]);

  if (!dashboard) {
    return (
      <Alert>
        <AlertCircle className="h-4 w-4" />
        <AlertTitle>Not Found</AlertTitle>
        <AlertDescription>Dashboard not found.</AlertDescription>
      </Alert>
    );
  }

  return (
    <div className="min-h-screen bg-background p-6">
      {/* Header */}
      <div className="mb-6">
        <h1 className="text-2xl font-bold">{dashboard.name}</h1>
        {dashboard.description && (
          <p className="text-muted-foreground mt-1">{dashboard.description}</p>
        )}
        <div className="flex items-center gap-2 mt-2 text-sm text-muted-foreground">
          <Eye className="h-4 w-4" />
          <span>Shared view</span>
          {content.access_type === "view" && (
            <span className="text-xs bg-muted px-2 py-0.5 rounded">Read-only</span>
          )}
        </div>
      </div>

      {/* Chart Grid */}
      {isLoading ? (
        <div className="flex items-center justify-center py-16">
          <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
        </div>
      ) : charts.length === 0 ? (
        <div className="text-center py-16 text-muted-foreground">
          No charts in this dashboard
        </div>
      ) : (
        <div className="grid grid-cols-12 gap-4">
          {charts.map((chart) => {
            const layout = chart.layout_config || { x: 0, y: 0, w: 6, h: 4 };
            const data = chartData[chart.id];
            const error = chartErrors[chart.id];
            const chartHeight = Math.max(layout.h * 80, 200);
            const columns = Math.max(1, Math.min(layout.w, 12));

            return (
              <div
                key={chart.id}
                className="border rounded-lg bg-card overflow-hidden"
                style={{
                  gridColumn: `span ${columns}`,
                  minHeight: `${chartHeight}px`,
                }}
              >
                <div className="p-3 border-b">
                  <div className="font-medium">{chart.name}</div>
                  {chart.description && (
                    <div className="text-xs text-muted-foreground mt-0.5">
                      {chart.description}
                    </div>
                  )}
                </div>
                <div
                  className="p-2"
                  style={{ height: `${chartHeight - 50}px` }}
                >
                  {error ? (
                    <div className="flex items-center justify-center h-full">
                      <Alert variant="destructive" className="max-w-xs">
                        <AlertCircle className="h-4 w-4" />
                        <AlertDescription>{error}</AlertDescription>
                      </Alert>
                    </div>
                  ) : data ? (
                    <ChartRenderer
                      type={chart.chart_type}
                      data={data.data}
                      schema={data.schema}
                      config={chart.chart_config}
                    />
                  ) : (
                    <div className="flex items-center justify-center h-full text-muted-foreground">
                      <Loader2 className="h-5 w-5 animate-spin" />
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// Shared chart viewer component
function SharedChartViewer({
  content,
}: {
  content: SharedContent;
}) {
  const { chart } = content;
  const [chartData, setChartData] = useState<ChartExecuteResponse | null>(null);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Get the share token from the URL
  const shareToken = typeof window !== "undefined"
    ? window.location.pathname.split("/share/")[1]
    : "";

  useEffect(() => {
    const executeChart = async () => {
      if (!chart || !shareToken) {
        setIsLoading(false);
        return;
      }

      setIsLoading(true);
      const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

      try {
        // Use the shared chart execute endpoint (public, no auth required)
        const response = await fetch(
          `${API_BASE}/analytics/share/${shareToken}/charts/${chart.id}/execute`,
          {
            method: "POST",
            headers: { "Content-Type": "application/json" },
          }
        );

        if (response.ok) {
          setChartData(await response.json());
        } else {
          setError("Failed to load chart data");
        }
      } catch (err) {
        setError(String(err));
      }

      setIsLoading(false);
    };

    executeChart();
  }, [chart, shareToken]);

  if (!chart) {
    return (
      <Alert>
        <AlertCircle className="h-4 w-4" />
        <AlertTitle>Not Found</AlertTitle>
        <AlertDescription>Chart not found.</AlertDescription>
      </Alert>
    );
  }

  return (
    <div className="min-h-screen bg-background p-6">
      {/* Header */}
      <div className="mb-6">
        <h1 className="text-2xl font-bold">{chart.name}</h1>
        {chart.description && (
          <p className="text-muted-foreground mt-1">{chart.description}</p>
        )}
        <div className="flex items-center gap-2 mt-2 text-sm text-muted-foreground">
          <Eye className="h-4 w-4" />
          <span>Shared view</span>
        </div>
      </div>

      {/* Chart */}
      <Card>
        <CardContent className="pt-6">
          {isLoading ? (
            <div className="flex items-center justify-center py-16">
              <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
            </div>
          ) : error ? (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertTitle>Error</AlertTitle>
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : chartData ? (
            <div className="h-[500px]">
              <ChartRenderer
                type={chart.chart_type}
                data={chartData.data}
                schema={chartData.schema}
                config={chart.chart_config}
              />
            </div>
          ) : (
            <div className="text-center py-16 text-muted-foreground">
              No data available
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

// Password verification form
function PasswordForm({
  onVerify,
  isLoading,
  error,
}: {
  onVerify: (password: string) => void;
  isLoading: boolean;
  error: string | null;
}) {
  const [password, setPassword] = useState("");

  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    onVerify(password);
  };

  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardHeader>
          <div className="flex items-center gap-2">
            <Lock className="h-5 w-5" />
            <CardTitle>Password Required</CardTitle>
          </div>
          <CardDescription>
            This shared content is password protected.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <form onSubmit={handleSubmit} className="space-y-4">
            {error && (
              <Alert variant="destructive">
                <AlertCircle className="h-4 w-4" />
                <AlertDescription>{error}</AlertDescription>
              </Alert>
            )}

            <div className="space-y-2">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                placeholder="Enter password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoFocus
              />
            </div>

            <Button type="submit" className="w-full" disabled={isLoading || !password}>
              {isLoading ? (
                <>
                  <Loader2 className="h-4 w-4 mr-2 animate-spin" />
                  Verifying...
                </>
              ) : (
                "Access Content"
              )}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  );
}

// Main share page component
export default function SharePage({
  params,
}: {
  params: Promise<{ token: string }>;
}) {
  const resolvedParams = use(params);
  const { token } = resolvedParams;

  const [isLoading, setIsLoading] = useState(true);
  const [isVerifying, setIsVerifying] = useState(false);
  const [needsPassword, setNeedsPassword] = useState(false);
  const [content, setContent] = useState<SharedContent | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [passwordError, setPasswordError] = useState<string | null>(null);

  // Load shared content on mount
  useEffect(() => {
    const loadContent = async () => {
      setIsLoading(true);
      setError(null);

      const result = await getSharedContent(token);

      if (result.error) {
        // Check if it's a password required error
        try {
          const errorData = JSON.parse(result.error);
          if (errorData.detail?.has_password) {
            setNeedsPassword(true);
            setIsLoading(false);
            return;
          }
        } catch {
          // Not JSON, use as-is
        }

        // Check for 403 with password hint in the error
        if (result.error.includes("Password required") || result.error.includes("has_password")) {
          setNeedsPassword(true);
          setIsLoading(false);
          return;
        }

        setError(result.error);
      } else if (result.data) {
        setContent(result.data);
      }

      setIsLoading(false);
    };

    loadContent();
  }, [token]);

  const handlePasswordVerify = async (password: string) => {
    setIsVerifying(true);
    setPasswordError(null);

    const result = await verifySharePassword(token, password);

    if (result.error) {
      setPasswordError("Invalid password");
      setIsVerifying(false);
      return;
    }

    if (result.data?.valid) {
      // Reload content after successful verification
      const contentResult = await getSharedContent(token);
      if (contentResult.data) {
        setContent(contentResult.data);
        setNeedsPassword(false);
      } else {
        setPasswordError("Failed to load content");
      }
    } else {
      setPasswordError("Invalid password");
    }

    setIsVerifying(false);
  };

  // Loading state
  if (isLoading) {
    return (
      <div className="min-h-screen bg-background flex items-center justify-center">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  // Password required
  if (needsPassword) {
    return (
      <PasswordForm
        onVerify={handlePasswordVerify}
        isLoading={isVerifying}
        error={passwordError}
      />
    );
  }

  // Error state
  if (error) {
    return (
      <div className="min-h-screen bg-background flex items-center justify-center p-6">
        <Card className="w-full max-w-md">
          <CardHeader>
            <div className="flex items-center gap-2 text-destructive">
              <AlertCircle className="h-5 w-5" />
              <CardTitle>Access Error</CardTitle>
            </div>
          </CardHeader>
          <CardContent>
            <Alert variant="destructive">
              <AlertDescription>
                {error.includes("404")
                  ? "This share link does not exist or has been deleted."
                  : error.includes("410")
                  ? "This share link has expired."
                  : error}
              </AlertDescription>
            </Alert>
          </CardContent>
        </Card>
      </div>
    );
  }

  // Content loaded
  if (content) {
    if (content.dashboard) {
      return <SharedDashboardViewer content={content} />;
    }
    if (content.chart) {
      return <SharedChartViewer content={content} />;
    }
  }

  // Fallback
  return (
    <div className="min-h-screen bg-background flex items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardContent className="pt-6">
          <div className="text-center text-muted-foreground">
            No content available
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
