"use client";

import { useState, useCallback, useRef } from "react";
import { Code, Copy, Check } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Popover,
  PopoverContent,
  PopoverTrigger,
} from "@/components/ui/popover";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import type { ApiHintRequest } from "@/types/api-hint";
import { generateCurl } from "./generate-curl";

interface ApiHintButtonProps {
  request: ApiHintRequest | (() => ApiHintRequest);
  className?: string;
}

export function ApiHintButton({ request, className }: ApiHintButtonProps) {
  const [copied, setCopied] = useState(false);
  const [curlText, setCurlText] = useState("");
  const [description, setDescription] = useState<string | undefined>();
  const timerRef = useRef<ReturnType<typeof setTimeout>>(null);

  const handleOpen = useCallback(
    (open: boolean) => {
      if (open) {
        const req = typeof request === "function" ? request() : request;
        setCurlText(generateCurl(req));
        setDescription(req.description);
      }
    },
    [request]
  );

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(curlText);
    } catch {
      const textarea = document.createElement("textarea");
      textarea.value = curlText;
      textarea.style.position = "fixed";
      textarea.style.opacity = "0";
      document.body.appendChild(textarea);
      textarea.select();
      document.execCommand("copy");
      document.body.removeChild(textarea);
    }
    setCopied(true);
    if (timerRef.current) clearTimeout(timerRef.current);
    timerRef.current = setTimeout(() => setCopied(false), 2000);
  }, [curlText]);

  return (
    <Popover onOpenChange={handleOpen}>
      <TooltipProvider>
        <Tooltip>
          <TooltipTrigger asChild>
            <PopoverTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className={`h-8 w-8 ${className ?? ""}`}
                aria-label="API Hint"
              >
                <Code className="h-4 w-4" />
              </Button>
            </PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent side="bottom">
            <p>API Hint</p>
          </TooltipContent>
        </Tooltip>
      </TooltipProvider>

      <PopoverContent
        className="w-[480px] p-0"
        align="end"
        side="bottom"
      >
        <div className="flex items-center justify-between px-4 py-2 border-b">
          <span className="text-sm font-medium">API Request</span>
          <Button
            variant="ghost"
            size="icon"
            className="h-7 w-7"
            onClick={handleCopy}
            aria-label="Copy curl command"
          >
            {copied ? (
              <Check className="h-3.5 w-3.5 text-green-500" />
            ) : (
              <Copy className="h-3.5 w-3.5" />
            )}
          </Button>
        </div>
        <div className="p-4">
          {description && (
            <p className="text-xs text-muted-foreground mb-2">
              {description}
            </p>
          )}
          <pre className="text-xs bg-muted p-3 rounded-md overflow-x-auto whitespace-pre-wrap break-all font-mono">
            {curlText}
          </pre>
        </div>
      </PopoverContent>
    </Popover>
  );
}
