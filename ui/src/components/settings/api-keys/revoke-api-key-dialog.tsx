"use client";

import { useState } from "react";
import { Loader2, AlertTriangle, Trash2 } from "lucide-react";
import {
  AlertDialog,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { revokePersonalApiKey } from "@/lib/api";
import type { PersonalApiKey } from "@/types/api-keys";

interface RevokeApiKeyDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  apiKey: PersonalApiKey;
  onRevoked: (keyId: string) => void;
}

export function RevokeApiKeyDialog({
  open,
  onOpenChange,
  apiKey,
  onRevoked,
}: RevokeApiKeyDialogProps) {
  const [isRevoking, setIsRevoking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleRevoke = async () => {
    setIsRevoking(true);
    setError(null);

    try {
      const result = await revokePersonalApiKey(apiKey.id);

      if (result.error) {
        setError(result.error);
      } else {
        onRevoked(apiKey.id);
        onOpenChange(false);
      }
    } finally {
      setIsRevoking(false);
    }
  };

  const handleClose = () => {
    if (!isRevoking) {
      setError(null);
      onOpenChange(false);
    }
  };

  return (
    <AlertDialog open={open} onOpenChange={handleClose}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            <Trash2 className="h-5 w-5 text-destructive" />
            Revoke API Key
          </AlertDialogTitle>
          <AlertDialogDescription>
            Are you sure you want to revoke the key "{apiKey.name}"?
          </AlertDialogDescription>
        </AlertDialogHeader>

        <div className="py-2">
          <Alert variant="destructive">
            <AlertTriangle className="h-4 w-4" />
            <AlertDescription>
              <strong>This action cannot be undone.</strong> Any applications
              using this key will immediately lose access.
            </AlertDescription>
          </Alert>

          {error && (
            <Alert variant="destructive" className="mt-4">
              <AlertTriangle className="h-4 w-4" />
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          )}
        </div>

        <AlertDialogFooter>
          <Button variant="outline" onClick={handleClose} disabled={isRevoking}>
            Cancel
          </Button>
          <Button
            variant="destructive"
            onClick={handleRevoke}
            disabled={isRevoking}
          >
            {isRevoking && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
            Revoke Key
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
