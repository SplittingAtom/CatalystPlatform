"use client";

import { useState, useEffect, useCallback } from "react";
import { Key, Plus, Loader2, AlertCircle } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { listPersonalApiKeys } from "@/lib/api";
import { useAuth } from "@/components/auth/auth-provider";
import type { PersonalApiKey } from "@/types/api-keys";
import { ApiKeyList } from "./api-key-list";
import { CreateApiKeyDialog } from "./create-api-key-dialog";

export function ApiKeysSection() {
  const { authEnabled, user, isLoading: isAuthLoading } = useAuth();
  const [keys, setKeys] = useState<PersonalApiKey[]>([]);
  const [maxAllowed, setMaxAllowed] = useState(20);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [createDialogOpen, setCreateDialogOpen] = useState(false);

  const fetchKeys = useCallback(async () => {
    setIsLoading(true);
    setError(null);

    const result = await listPersonalApiKeys();

    if (result.error) {
      setError(result.error);
    } else if (result.data) {
      setKeys(result.data.keys);
      setMaxAllowed(result.data.max_allowed);
    }

    setIsLoading(false);
  }, []);

  useEffect(() => {
    // Wait for auth to finish loading
    if (isAuthLoading) return;

    // Only fetch if auth is enabled AND user is logged in
    if (authEnabled && user) {
      fetchKeys();
    } else {
      setIsLoading(false);
    }
  }, [authEnabled, isAuthLoading, user, fetchKeys]);

  const handleKeyCreated = (newKey: PersonalApiKey) => {
    setKeys((prev) => [newKey, ...prev]);
  };

  const handleKeyRevoked = (keyId: string) => {
    setKeys((prev) => prev.filter((k) => k.id !== keyId));
  };

  const handleKeyRotated = (updatedKey: PersonalApiKey) => {
    setKeys((prev) =>
      prev.map((k) => (k.id === updatedKey.id ? updatedKey : k))
    );
  };

  // Active keys count (for limit enforcement)
  const activeKeyCount = keys.filter((k) => k.is_active).length;
  const canCreateKey = activeKeyCount < maxAllowed;

  // Still loading auth state
  if (isAuthLoading) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Key className="h-5 w-5" />
            API Keys
          </CardTitle>
          <CardDescription>Manage your personal API keys</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        </CardContent>
      </Card>
    );
  }

  // Auth not enabled
  if (!authEnabled) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Key className="h-5 w-5" />
            API Keys
          </CardTitle>
          <CardDescription>Manage your personal API keys</CardDescription>
        </CardHeader>
        <CardContent>
          <Alert>
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>
              Authentication is not enabled. Personal API keys require authentication to be enabled.
            </AlertDescription>
          </Alert>
        </CardContent>
      </Card>
    );
  }

  // Auth enabled but user not logged in
  if (!user) {
    return (
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Key className="h-5 w-5" />
            API Keys
          </CardTitle>
          <CardDescription>Manage your personal API keys</CardDescription>
        </CardHeader>
        <CardContent>
          <Alert>
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>
              Please log in to manage your personal API keys.
            </AlertDescription>
          </Alert>
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center justify-between">
          <div>
            <CardTitle className="flex items-center gap-2">
              <Key className="h-5 w-5" />
              API Keys
              {!isLoading && (
                <span className="ml-2 text-sm font-normal text-muted-foreground">
                  ({activeKeyCount} of {maxAllowed})
                </span>
              )}
            </CardTitle>
            <CardDescription>
              Create and manage personal API keys for programmatic access
            </CardDescription>
          </div>
          <Button
            size="sm"
            onClick={() => setCreateDialogOpen(true)}
            disabled={isLoading || !canCreateKey}
          >
            <Plus className="h-4 w-4 mr-1" />
            Create Key
          </Button>
        </div>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <div className="flex items-center justify-center py-8">
            <Loader2 className="h-6 w-6 animate-spin text-muted-foreground" />
          </div>
        ) : error ? (
          <Alert variant="destructive">
            <AlertCircle className="h-4 w-4" />
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : keys.length === 0 ? (
          <div className="text-center py-8 text-muted-foreground">
            <Key className="h-12 w-12 mx-auto mb-4 opacity-50" />
            <p className="font-medium">No API keys yet</p>
            <p className="text-sm mt-1">
              Create an API key to access Catalyst programmatically
            </p>
            <Button
              className="mt-4"
              size="sm"
              onClick={() => setCreateDialogOpen(true)}
            >
              <Plus className="h-4 w-4 mr-1" />
              Create Your First Key
            </Button>
          </div>
        ) : (
          <ApiKeyList
            keys={keys}
            onKeyRevoked={handleKeyRevoked}
            onKeyRotated={handleKeyRotated}
          />
        )}
      </CardContent>

      <CreateApiKeyDialog
        open={createDialogOpen}
        onOpenChange={setCreateDialogOpen}
        onCreated={handleKeyCreated}
        canCreate={canCreateKey}
        maxAllowed={maxAllowed}
        currentCount={activeKeyCount}
      />
    </Card>
  );
}
