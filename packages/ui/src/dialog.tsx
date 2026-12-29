"use client";

import type { ComponentProps } from "react";
import { AlertDialog as BaseAlertDialog } from "@base-ui/react/alert-dialog";
import { Dialog as BaseDialog } from "@base-ui/react/dialog";
import { DIALOG_OVERLAY, DIALOG_SURFACE } from "./card";
import { cn } from "./lib/cn";

/**
 * Catalyst dialogs on Base UI, which supplies the role, focus trap, Escape,
 * scroll lock and focus return. The look is DIALOG_OVERLAY / DIALOG_SURFACE,
 * the same as the Data Lake's Radix dialogs. CAT-380.
 *
 * `Dialog` is for tasks; `AlertDialog` is for a decision the user must make
 * (it does not close on an outside click). Both share the content parts, so
 * always render a `DialogTitle`: it names the dialog for screen readers.
 */
export const Dialog = BaseDialog.Root;
export const DialogTrigger = BaseDialog.Trigger;
export const DialogClose = BaseDialog.Close;
export const AlertDialog = BaseAlertDialog.Root;
export const AlertDialogTrigger = BaseAlertDialog.Trigger;

const FADE =
  "transition-opacity duration-150 ease-out motion-reduce:transition-none data-[starting-style]:opacity-0 data-[ending-style]:opacity-0";

const POPUP = cn(
  DIALOG_SURFACE,
  "fixed left-1/2 top-1/2 z-50 -translate-x-1/2 -translate-y-1/2",
  "flex w-full max-w-[calc(100%-2rem)] flex-col gap-4 p-6 outline-none sm:max-w-md",
  "max-h-[calc(100dvh-2rem)] overflow-y-auto",
  "transition-[opacity,scale] duration-150 ease-out motion-reduce:transition-none",
  "data-[starting-style]:scale-95 data-[starting-style]:opacity-0",
  "data-[ending-style]:scale-95 data-[ending-style]:opacity-0"
);

type PopupProps = Omit<ComponentProps<typeof BaseDialog.Popup>, "className"> & {
  className?: string;
};

export function DialogContent({ className, ...props }: PopupProps) {
  return (
    <BaseDialog.Portal>
      {/* forceRender: Base UI skips the backdrop of a nested dialog otherwise. */}
      <BaseDialog.Backdrop forceRender className={cn(DIALOG_OVERLAY, FADE)} />
      <BaseDialog.Popup data-slot="dialog-content" className={cn(POPUP, className)} {...props} />
    </BaseDialog.Portal>
  );
}

export function AlertDialogContent({ className, ...props }: PopupProps) {
  return (
    <BaseAlertDialog.Portal>
      <BaseAlertDialog.Backdrop forceRender className={cn(DIALOG_OVERLAY, FADE)} />
      <BaseAlertDialog.Popup
        data-slot="alert-dialog-content"
        className={cn(POPUP, className)}
        {...props}
      />
    </BaseAlertDialog.Portal>
  );
}

export function DialogTitle({
  className,
  ...props
}: Omit<ComponentProps<typeof BaseDialog.Title>, "className"> & { className?: string }) {
  return (
    <BaseDialog.Title
      data-slot="dialog-title"
      className={cn("text-lg font-semibold leading-snug break-words", className)}
      {...props}
    />
  );
}

export function DialogDescription({
  className,
  ...props
}: Omit<ComponentProps<typeof BaseDialog.Description>, "className"> & { className?: string }) {
  return (
    <BaseDialog.Description
      data-slot="dialog-description"
      className={cn("text-sm text-muted-foreground break-words", className)}
      {...props}
    />
  );
}

export function DialogFooter({ className, ...props }: ComponentProps<"div">) {
  return (
    <div
      data-slot="dialog-footer"
      className={cn("flex flex-col-reverse gap-2 sm:flex-row sm:justify-end", className)}
      {...props}
    />
  );
}
