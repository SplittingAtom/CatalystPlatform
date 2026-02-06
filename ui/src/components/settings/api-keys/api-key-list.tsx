"use client";

import { useState } from "react";
import {
  MoreHorizontal,
  RotateCw,
  Trash2,
  Eye,
  Copy,
  Check,
} from "lucide-react";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { PersonalApiKey, KeyStatus } from "@/types/api-keys";
import { getKeyStatus, formatKeyDate, formatRelativeTime } from "@/types/api-keys";
import { RotateApiKeyDialog } from "./rotate-api-key-dialog";
import { RevokeApiKeyDialog } from "./revoke-api-key-dialog";

interface ApiKeyListProps {
  keys: PersonalApiKey[];
  onKeyRevoked: (keyId: string) => void;
  onKeyRotated: (key: PersonalApiKey) => void;
}

const statusConfig: Record<KeyStatus, { label: string; className: string }> = {
  active: {
    label: "Active",
    className: "bg-green-500/10 text-green-600 hover:bg-green-500/20",
  },
  expiring: {
    label: "Expiring Soon",
    className: "bg-orange-500/10 text-orange-600 hover:bg-orange-500/20",
  },
  expired: {
    label: "Expired",
    className: "bg-red-500/10 text-red-600 hover:bg-red-500/20",
  },
  revoked: {
    label: "Revoked",
    className: "bg-gray-500/10 text-gray-600 hover:bg-gray-500/20",
  },
};

function KeyPrefixCell({ keyPrefix }: { keyPrefix: string }) {
  const [copied, setCopied] = useState(false);

  const handleCopy = async () => {
    let success = false;

    // Try modern Clipboard API first
    if (navigator.clipboard && window.isSecureContext) {
      try {
        await navigator.clipboard.writeText(keyPrefix);
        success = true;
      } catch {
        // Fall through to fallback
      }
    }

    // Fallback for non-secure contexts (HTTP)
    if (!success) {
      const textarea = document.createElement("textarea");
      textarea.value = keyPrefix;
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

  return (
    <div className="flex items-center gap-2">
      <code className="text-xs bg-muted px-1.5 py-0.5 rounded font-mono">
        {keyPrefix}...
      </code>
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-6 w-6"
              onClick={handleCopy}
              aria-label={copied ? "Copied" : "Copy key prefix to clipboard"}
            >
              {copied ? (
                <Check className="h-3 w-3 text-green-500" />
              ) : (
                <Copy className="h-3 w-3" />
              )}
            </Button>
          </TooltipTrigger>
          <TooltipContent>
            <p>{copied ? "Copied!" : "Copy prefix"}</p>
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>
    </div>
  );
}

export function ApiKeyList({
  keys,
  onKeyRevoked,
  onKeyRotated,
}: ApiKeyListProps) {
  const [rotateDialogOpen, setRotateDialogOpen] = useState(false);
  const [revokeDialogOpen, setRevokeDialogOpen] = useState(false);
  const [selectedKey, setSelectedKey] = useState<PersonalApiKey | null>(null);

  const handleRotate = (key: PersonalApiKey) => {
    setSelectedKey(key);
    setRotateDialogOpen(true);
  };

  const handleRevoke = (key: PersonalApiKey) => {
    setSelectedKey(key);
    setRevokeDialogOpen(true);
  };

  return (
    <>
      <Table className="min-w-[600px]">
        <TableHeader>
          <TableRow>
            <TableHead>Name</TableHead>
            <TableHead>Key Prefix</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Last Used</TableHead>
            <TableHead>Expires</TableHead>
            <TableHead className="w-[50px]"></TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {keys.map((key) => {
            const status = getKeyStatus(key);
            const config = statusConfig[status];
            const isActionable = key.is_active && status !== "expired";

            return (
              <TableRow key={key.id}>
                <TableCell>
                  <div>
                    <p className="font-medium">{key.name}</p>
                    {key.description && (
                      <p className="text-xs text-muted-foreground truncate max-w-[200px]">
                        {key.description}
                      </p>
                    )}
                  </div>
                </TableCell>
                <TableCell>
                  <KeyPrefixCell keyPrefix={key.key_prefix} />
                </TableCell>
                <TableCell>
                  <Badge variant="secondary" className={config.className}>
                    {config.label}
                  </Badge>
                </TableCell>
                <TableCell className="text-muted-foreground text-sm">
                  {key.last_used_at
                    ? formatKeyDate(key.last_used_at)
                    : "Never"}
                </TableCell>
                <TableCell>
                  <TooltipProvider>
                    <Tooltip>
                      <TooltipTrigger className="text-sm">
                        {formatRelativeTime(key.expires_at)}
                      </TooltipTrigger>
                      <TooltipContent>
                        <p>{formatKeyDate(key.expires_at)}</p>
                      </TooltipContent>
                    </Tooltip>
                  </TooltipProvider>
                </TableCell>
                <TableCell>
                  <DropdownMenu>
                    <DropdownMenuTrigger asChild>
                      <Button
                        variant="ghost"
                        size="icon"
                        className="h-8 w-8"
                        aria-label="API key actions"
                      >
                        <MoreHorizontal className="h-4 w-4" />
                        <span className="sr-only">Open menu</span>
                      </Button>
                    </DropdownMenuTrigger>
                    <DropdownMenuContent align="end">
                      <DropdownMenuItem disabled>
                        <Eye className="h-4 w-4 mr-2" />
                        View Details
                      </DropdownMenuItem>
                      <DropdownMenuSeparator />
                      <DropdownMenuItem
                        onClick={() => handleRotate(key)}
                        disabled={!isActionable}
                      >
                        <RotateCw className="h-4 w-4 mr-2" />
                        Rotate Key
                      </DropdownMenuItem>
                      <DropdownMenuItem
                        onClick={() => handleRevoke(key)}
                        disabled={!key.is_active}
                        className="text-destructive focus:text-destructive"
                      >
                        <Trash2 className="h-4 w-4 mr-2" />
                        Revoke Key
                      </DropdownMenuItem>
                    </DropdownMenuContent>
                  </DropdownMenu>
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>

      {selectedKey && (
        <>
          <RotateApiKeyDialog
            open={rotateDialogOpen}
            onOpenChange={setRotateDialogOpen}
            apiKey={selectedKey}
            onRotated={onKeyRotated}
          />
          <RevokeApiKeyDialog
            open={revokeDialogOpen}
            onOpenChange={setRevokeDialogOpen}
            apiKey={selectedKey}
            onRevoked={onKeyRevoked}
          />
        </>
      )}
    </>
  );
}
