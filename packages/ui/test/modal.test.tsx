// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { useState } from "react";
import type { ReactNode } from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  ConfirmProvider, DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, useConfirm, type ModalProps,
} from "../src/index";

afterEach(cleanup);

async function open(props: Partial<ModalProps> = {}, extra?: ReactNode) {
  const onClose = vi.fn();
  function Page() {
    const [shown, setShown] = useState(false);
    return (
      <>
        <button onClick={() => setShown(true)}>open</button>
        {shown && (
          <Modal {...props} onClose={() => { onClose(); setShown(false); }}>
            <DialogTitle>Edit file</DialogTitle>
            <DialogClose>X</DialogClose>
            {extra}
          </Modal>
        )}
      </>
    );
  }
  render(<ConfirmProvider><Page /></ConfirmProvider>);
  const user = userEvent.setup();
  await user.click(screen.getByText("open"));
  const modal = await screen.findByRole("dialog", { name: "Edit file" });
  await waitFor(() => expect(modal.contains(document.activeElement)).toBe(true));
  return { onClose, user, modal };
}
const gone = () => waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());

describe("Modal", () => {
  test("Escape closes it and focus returns to the opener", async () => {
    const { user, onClose, modal } = await open();
    expect(document.activeElement).toBe(modal);
    await user.keyboard("{Escape}");
    await gone();
    expect(onClose).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByText("open")));
  });

  test("focus starts on data-initial-focus", async () => {
    await open({}, <input aria-label="name" data-initial-focus />);
    expect(document.activeElement).toBe(screen.getByLabelText("name"));
  });

  test.each(["Escape", "X"])("with a guard, %s asks first", async (how) => {
    const { user, onClose } = await open({ guard: UNSAVED_CHANGES });
    const close = async () => {
      if (how === "Escape") await user.keyboard("{Escape}");
      else await user.click(screen.getByText("X"));
    };
    await close();
    await user.click(await screen.findByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onClose).not.toHaveBeenCalled();
    await close();
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await gone();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  test("Escape in a passthrough area, or already handled inside, does not close it", async () => {
    const { user, onClose } = await open({}, (
      <>
        <div data-escape-passthrough><textarea aria-label="terminal" /></div>
        <input aria-label="inline" onKeyDown={(e) => { if (e.key === "Escape") e.preventDefault(); }} />
      </>
    ));
    for (const label of ["terminal", "inline"]) {
      await user.click(screen.getByLabelText(label));
      await user.keyboard("{Escape}");
    }
    expect(onClose).not.toHaveBeenCalled();
  });

  test("an outside click closes it only when asked to", async () => {
    const outside = () => document.querySelector<HTMLElement>("div[data-modal-outside][role=presentation]:last-of-type")!;
    const first = await open();
    await first.user.click(outside());
    expect(first.onClose).not.toHaveBeenCalled();
    cleanup();
    const second = await open({ closeOnOutsideClick: true });
    await second.user.click(second.modal);
    expect(second.onClose).not.toHaveBeenCalled();
    await second.user.click(outside());
    await gone();
  });

  test("Escape on a confirm opened from inside closes only the confirm", async () => {
    const onResult = vi.fn();
    const Ask = () => {
      const confirm = useConfirm();
      return <button onClick={async () => onResult(await confirm({ title: "Sure?", confirmLabel: "Yes" }))}>ask</button>;
    };
    const { user, onClose, modal } = await open({}, <Ask />);
    await user.click(screen.getByText("ask"));
    await screen.findByRole("alertdialog");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(onResult.mock.calls).toEqual([[false]]));
    expect(onClose).not.toHaveBeenCalled();
    expect(modal.isConnected).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByText("ask")));
  });
});
