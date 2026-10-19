"use client";

import { useState } from "react";
import { Loader2, AlertTriangle, Copy, Check, Eye, EyeOff } from "lucide-react";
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
import { Textarea } from "@/components/ui/textarea";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { createPersonalApiKey } from "@/lib/api";
import {
  API_KEY_EXPIRATION_OPTIONS,
  DEFAULT_API_KEY_EXPIRATION_OPTION,
  expirationOptionToDays,
  formatKeyDate,
} from "@/types/api-keys";
import type { PersonalApiKey, PersonalApiKeyWithKey } from "@/types/api-keys";

interface CreateApiKeyDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onCreated: (key: PersonalApiKey) => void;
  canCreate: boolean;
  maxAllowed: number;
  currentCount: number;
}

// Name validation: 2-100 chars, alphanumeric + spaces/underscores/hyphens
const NAME_REGEX = /^[a-zA-Z][a-zA-Z0-9 _-]{1,99}$/;

export function CreateApiKeyDialog({
  open,
  onOpenChange,
  onCreated,
  canCreate,
  maxAllowed,
  currentCount,
}: CreateApiKeyDialogProps) {
  const [step, setStep] = useState<"form" | "success">("form");
  const [isCreating, setIsCreating] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Form state
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [expiration, setExpiration] = useState(DEFAULT_API_KEY_EXPIRATION_OPTION);

  // Success state
  const [createdKey, setCreatedKey] = useState<PersonalApiKeyWithKey | null>(null);
  const [copied, setCopied] = useState(false);
  const [showKey, setShowKey] = useState(false);

  const resetForm = () => {
    setStep("form");
    setName("");
    setDescription("");
    setExpiration(DEFAULT_API_KEY_EXPIRATION_OPTION);
    setError(null);
    setCreatedKey(null);
    setCopied(false);
    setShowKey(false);
  };

  const handleClose = () => {
    if (!isCreating) {
      resetForm();
      onOpenChange(false);
    }
  };

  const handleCreate = async () => {
    // Validate name
    if (!name.trim()) {
      setError("Name is required");
      return;
    }

    if (!NAME_REGEX.test(name)) {
      setError(
        "Name must be 2-100 characters, start with a letter, and contain only letters, numbers, spaces, underscores, or hyphens"
      );
      return;
    }

    const expiresInDays = expirationOptionToDays(expiration);
    if (expiresInDays === undefined) {
      setError("Choose a valid expiration");
      return;
    }

    setIsCreating(true);
    setError(null);

    try {
      const result = await createPersonalApiKey({
        name: name.trim(),
        description: description.trim() || undefined,
        expires_in_days: expiresInDays,
      });

      if (result.error) {
        setError(result.error);
      } else if (result.data) {
        setCreatedKey(result.data);
        setStep("success");
        onCreated(result.data);
      }
    } finally {
      setIsCreating(false);
    }
  };

  const handleCopy = async () => {
    if (!createdKey) return;

    const text = createdKey.api_key;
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
    // Show first 12 and last 4 characters
    const prefix = key.slice(0, 12);
    const suffix = key.slice(-4);
    const middle = "*".repeat(Math.max(key.length - 16, 8));
    return `${prefix}${middle}${suffix}`;
  };

  return (
    <Dialog open={open} onOpenChange={handleClose}>
      <DialogContent className="max-w-md">
        {step === "form" ? (
          <>
            <DialogHeader>
              <DialogTitle>Create API Key</DialogTitle>
              <DialogDescription>
                Create a personal API key for programmatic access to Catalyst.
                Keys can expire in up to 365 days, or never.
              </DialogDescription>
            </DialogHeader>

            {!canCreate && (
              <Alert variant="destructive">
                <AlertTriangle className="h-4 w-4" />
                <AlertDescription>
                  You have reached the maximum of {maxAllowed} active API keys.
                  Revoke an existing key to create a new one.
                </AlertDescription>
              </Alert>
            )}

            <div className="space-y-4 py-4">
              {/* Name */}
              <div className="space-y-2">
                <Label htmlFor="key-name">Name</Label>
                <Input
                  id="key-name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  placeholder="My API Key"
                  disabled={!canCreate}
                  autoFocus
                />
                <p className="text-xs text-muted-foreground">
                  A descriptive name to identify this key
                </p>
              </div>

              {/* Description */}
              <div className="space-y-2">
                <Label htmlFor="key-description">Description (optional)</Label>
                <Textarea
                  id="key-description"
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Used for CI/CD pipeline..."
                  className="resize-none h-20"
                  disabled={!canCreate}
                />
              </div>

              {/* Expiration */}
              <div className="space-y-2">
                <Label htmlFor="key-expiration">Expires in</Label>
                <Select
                  value={expiration}
                  onValueChange={setExpiration}
                  disabled={!canCreate}
                >
                  <SelectTrigger id="key-expiration">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {API_KEY_EXPIRATION_OPTIONS.map((option) => (
                      <SelectItem key={option.value} value={option.value}>
                        {option.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {expiration === "never" && (
                  <p className="text-xs text-amber-600 dark:text-amber-400">
                    A key that never expires stays valid until you revoke it.
                    Prefer a shorter lifetime where possible.
                  </p>
                )}
              </div>

              {error && (
                <Alert variant="destructive">
                  <AlertTriangle className="h-4 w-4" />
                  <AlertDescription>{error}</AlertDescription>
                </Alert>
              )}
            </div>

            <DialogFooter>
              <Button variant="outline" onClick={handleClose} disabled={isCreating}>
                Cancel
              </Button>
              <Button
                onClick={handleCreate}
                disabled={isCreating || !canCreate || !name.trim()}
              >
                {isCreating && <Loader2 className="h-4 w-4 mr-1 animate-spin" />}
                Create Key
              </Button>
            </DialogFooter>
          </>
        ) : (
          <>
            <DialogHeader>
              <DialogTitle>API Key Created</DialogTitle>
              <DialogDescription>
                Your API key has been created successfully. Copy it now - you
                won't be able to see it again!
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
                <Label>Your API Key</Label>
                <div className="flex gap-2">
                  <div className="flex-1 relative">
                    <Input
                      value={createdKey ? getMaskedKey(createdKey.api_key) : ""}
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

              <div className="text-sm text-muted-foreground space-y-1">
                <p>
                  <strong>Name:</strong> {createdKey?.name}
                </p>
                <p>
                  <strong>Expires:</strong> {formatKeyDate(createdKey?.expires_at)}
                </p>
              </div>

              <div className="bg-muted rounded-md p-3 text-sm">
                <p className="font-medium mb-1">Usage:</p>
                <code className="text-xs block bg-background px-2 py-1 rounded">
                  curl -H "X-API-Key: {createdKey?.api_key.slice(0, 16)}..." ...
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
