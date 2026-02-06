"use client";

import { useState } from "react";
import { Loader2, AlertTriangle, Copy, Check, Eye, EyeOff, RotateCw } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
  DialogDescription,
  DialogFooter,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { rotatePersonalApiKey } from "@/lib/api";
import type { PersonalApiKey, PersonalApiKeyWithKey } from "@/types/api-keys";

interface RotateApiKeyDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  apiKey: PersonalApiKey;
  onRotated: (key: PersonalApiKey) => void;
}

export function RotateApiKeyDialog({
  open,
  onOpenChange,
  apiKey,
  onRotated,
}: RotateApiKeyDialogProps) {
  const [step, setStep] = useState<"confirm" | "success">("confirm");
  const [isRotating, setIsRotating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Success state
  const [rotatedKey, setRotatedKey] = useState<PersonalApiKeyWithKey | null>(null);
  const [copied, setCopied] = useState(false);
  const [showKey, setShowKey] = useState(false);

  const resetState = () => {
    setStep("confirm");
    setError(null);
    setRotatedKey(null);
    setCopied(false);
    setShowKey(false);
  };

  const handleClose = () => {
    if (!isRotating) {
      resetState();
      onOpenChange(false);
    }
  };

  const handleRotate = async () => {
    setIsRotating(true);
    setError(null);

    try {
      const result = await rotatePersonalApiKey(apiKey.id);

      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setRotatedKey(result.data);
        setStep("success");
        onRotated(result.data);
      }
    } finally {
      setIsRotating(false);
    }
  };

  const handleCopy = async () => {
    if (!rotatedKey) return;

    const text = rotatedKey.api_key;
    let success = false;

    // Try modern Clipboard API first
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(text);
        success = true;
      } catch {
        // Fall through to fallback
      }
    }

    // Fallback for non-secure contexts (HTTP)
    if (!success) {
      const textarea = document.createElement("textarea");
      textarea.value = text;
      textarea.style.position = "fixed";
      textarea.style.left = "-9999px";
      textarea.style.top = "-9999px";
      document.body.appendChild(textarea);
      textarea.focus();
      textarea.select();
      try {
        success = document.execCommand("copy");
      } catch {
        // execCommand failed
      }
      document.body.removeChild(textarea);
    }

    if (success) {
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const getMaskedKey = (key: string) => {
    if (showKey) return key;
    const prefix = key.slice(0, 12);
    const suffix = key.slice(-4);
    const middle = "*".repeat(Math.max(key.length - 16, 8));
    return `${prefix}${middle}${suffix}`;
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-md">
        {step === "confirm" ? (
          <>
            <DialogHeader>
              <DialogTitle className="flex items-center gap-2">
                <RotateCw className="h-5 w-5" />
                Rotate API Key
              </DialogTitle>
              <DialogDescription>
                Are you sure you want to rotate the key "{apiKey.name}"?
              </DialogDescription>
            </DialogHeader>

            <div className="py-4">
              <Alert className="bg-amber-500/10 border-amber-500/20">
                <AlertTriangle className="h-4 w-4 text-amber-500" />
                <AlertDescription className="text-amber-600 dark:text-amber-400">
                  <strong>Warning:</strong> This will immediately invalidate the
                  current key. Any applications using this key will stop working
                  until updated with the new key.
                </AlertDescription>
              </Alert>

              {error && (
                <Alert variant="destructive" className="mt-4">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={handleClose} disabled={isRotating}>
                Cancel
              </Button>
              <Button onClick={handleRotate} disabled={isRotating}>
                {isRotating && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
                Rotate Key
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>Key Rotated Successfully</DialogTitle>
              <DialogDescription>
                Your API key has been rotated. Copy the new key now - you won't
                be able to see it again!
              </DialogDescription>
            </DialogHeader>

            <div className="space-y-4 py-4">
              <Alert className="bg-amber-500/10 border-amber-500/20">
                <AlertTriangle className="h-4 w-4 text-amber-500" />
                <AlertDescription className="text-amber-600 dark:text-amber-400">
                  Save this key now. For security, it will never be shown again.
                </AlertDescription>
              </Alert>

              <div className="space-y-2">
                <Label>Your New API Key</Label>
                <div className="flex gap-2">
                  <div className="flex-1 relative">
                    <Input
                      value={rotatedKey ? getMaskedKey(rotatedKey.api_key) : ""}
                      readOnly
                      className="font-mono text-sm pr-10"
                    />
                    <Button
                      variant="ghost"
                      size="icon"
                      className="absolute right-1 top-1 h-7 w-7"
                      onClick={() => setShowKey(!showKey)}
                      aria-label={showKey ? "Hide API key" : "Show API key"}
                    >
                      {showKey ? (
                        <EyeOff className="h-4 w-4" />
                      ) : (
                        <Eye className="h-4 w-4" />
                      )}
                    </Button>
                  </div>
                  <Button
                    variant="outline"
                    size="icon"
                    onClick={handleCopy}
                    className="shrink-0"
                    aria-label="Copy API key"
                  >
                    {copied ? (
                      <Check className="h-4 w-4 text-green-500" />
                    ) : (
                      <Copy className="h-4 w-4" />
                    )}
                  </Button>
                </div>
              </div>

              <div className="bg-muted rounded-md p-3 text-sm">
                <p className="font-medium mb-1">Usage:</p>
                <code className="text-xs block bg-background px-2 py-1 rounded">
                  curl -H "X-API-Key: {rotatedKey?.api_key.slice(0, 16)}..." ...
                </code>
              </div>
            </div>

            <DialogFooter>
              <Button onClick={handleClose}>Done</Button>
            </DialogFooter>
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}
