"use client";

import { useRef } from "react";
import type { ComponentPropsWithoutRef } from "react";
import { Dialog as BaseDialog } from "@base-ui/react/dialog";
import { DIALOG_OVERLAY, DIALOG_SURFACE } from "./card";
import { useConfirm, useQuestionOwnsEvent, type ConfirmOptions } from "./confirm";
import { cn } from "./lib/cn";

/** The usual `guard` for a modal that holds text the user has not saved. */
export const UNSAVED_CHANGES: ConfirmOptions = {
  title: "Discard your changes?",
  description: "What you entered here has not been saved.",
  confirmLabel: "Discard changes",
  cancelLabel: "Keep editing",
  destructive: true,
};

export interface ModalProps extends ComponentPropsWithoutRef<"div"> {
  onClose: () => void;
  /**
   * Ask this before closing by Escape, `DialogClose` or an outside click.
   * Null or undefined closes at once. Calling `onClose` yourself, e.g. after
   * a save, never asks.
   */
  guard?: ConfirmOptions | null;
  /** Also close on a click on the backdrop. Leave off when the user can type. */
  closeOnOutsideClick?: boolean;
  /** `right` is a full-height panel on the right edge. */
  side?: "center" | "right";
}

const MOTION = "duration-150 ease-out motion-reduce:transition-none";

/**
 * A modal the parent mounts to open and unmounts to close:
 * `{open && <Modal onClose={…}>…</Modal>}`. It has no padding, so callers lay
 * out their own header, body and footer. CAT-402.
 *
 * - `className` sets the width and layout, e.g. `max-w-2xl flex flex-col`.
 * - Render a `DialogTitle` (use `sr-only` when the design has no title).
 * - Use `DialogClose` for the X button so that `guard` applies.
 * - Focus starts on the element with `data-initial-focus`, else on the modal.
 * - Escape is ignored if something inside handled it (`preventDefault`), or if
 *   focus is inside `data-escape-passthrough`, e.g. a terminal.
 */
export function Modal({
  onClose, guard, closeOnOutsideClick = false, side = "center", className, children, ...props
}: ModalProps) {
  const popupRef = useRef<HTMLDivElement>(null);
  const confirm = useConfirm();
  const questionOwns = useQuestionOwnsEvent();

  const onOpenChange = (open: boolean, details: BaseDialog.Root.ChangeEventDetails) => {
    if (open) return;
    const { event, reason } = details;
    const target = event.target instanceof Element ? event.target : null;
    // A confirm on top is a sibling, not a nested dialog: pass its Escape on to it.
    if (questionOwns(event)) { details.allowPropagation(); return; }
    // The parent owns the open state, so not calling onClose keeps it open.
    if (reason === "escape-key" &&
      (event.defaultPrevented || target?.closest("[data-escape-passthrough]"))) return;
    // Only the area around the surface counts: a click on a toast is not a dismissal.
    if (reason === "outside-press" && !target?.closest("[data-modal-outside]")) return;
    if (!guard) { onClose(); return; }
    void confirm(guard).then((ok) => { if (ok) onClose(); });
  };

  return (
    <BaseDialog.Root open onOpenChange={onOpenChange} disablePointerDismissal={!closeOnOutsideClick}>
      <BaseDialog.Portal>
        <BaseDialog.Backdrop data-modal-outside
          className={cn(DIALOG_OVERLAY, "transition-opacity data-[starting-style]:opacity-0", MOTION)} />
        <BaseDialog.Viewport data-modal-outside
          className={cn("fixed inset-0 z-50 flex",
            side === "right" ? "justify-end" : "items-center justify-center p-4")}>
          <BaseDialog.Popup ref={popupRef} data-slot="modal" {...props}
            initialFocus={(openType) =>
              (openType !== "touch" &&
                popupRef.current?.querySelector<HTMLElement>("[data-initial-focus]")) || popupRef.current}
            className={cn(
              "w-full outline-none", MOTION,
              side === "right"
                ? "flex h-full flex-col border-l border-border bg-card text-card-foreground shadow-lg transition-[translate] data-[starting-style]:translate-x-full"
                : [DIALOG_SURFACE, "max-h-full overflow-y-auto transition-[opacity,scale] data-[starting-style]:scale-95 data-[starting-style]:opacity-0"],
              className
            )}>
            {children}
          </BaseDialog.Popup>
        </BaseDialog.Viewport>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
