// @vitest-environment jsdom
import { afterEach, describe, expect, test, vi } from "vitest";
import { useState } from "react";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {
  ConfirmProvider, useConfirm, usePrompt, type ConfirmOptions, type PromptOptions,
} from "../src/index";

afterEach(cleanup);

const DELETE: ConfirmOptions = {
  title: "Delete project?", description: "It is gone for good.",
  confirmLabel: "Delete project", destructive: true,
};
const NAME: PromptOptions = {
  title: "New project", label: "Project name", hint: "No spaces.", confirmLabel: "Create project",
  validate: (v) => (!v ? "Enter a name." : v.includes(" ") ? "No spaces allowed." : null),
};

function Asker({ confirmWith, promptWith, onResult }: {
  confirmWith?: ConfirmOptions; promptWith?: PromptOptions; onResult: (r: unknown) => void;
}) {
  const confirm = useConfirm();
  const prompt = usePrompt();
  return (
    <button onClick={async () => onResult(confirmWith ? await confirm(confirmWith) : await prompt(promptWith!))}>
      ask
    </button>
  );
}

function setup(props: { confirmWith?: ConfirmOptions; promptWith?: PromptOptions }) {
  const onResult = vi.fn();
  render(<ConfirmProvider><Asker {...props} onResult={onResult} /></ConfirmProvider>);
  return { onResult, user: userEvent.setup(), ask: screen.getByText("ask") };
}

describe("useConfirm", () => {
  test("is a named, described alertdialog and starts on Cancel when destructive", async () => {
    const { user, ask } = setup({ confirmWith: DELETE });
    await user.click(ask);
    const dialog = await screen.findByRole("alertdialog", { name: "Delete project?" });
    const described = document.getElementById(dialog.getAttribute("aria-describedby")!);
    expect(described?.textContent).toBe("It is gone for good.");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" })));
  });

  test("starts on the action when it is not destructive", async () => {
    const { user, ask } = setup({ confirmWith: { title: "Upgrade?", confirmLabel: "Upgrade" } });
    await user.click(ask);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Upgrade" })));
  });

  test("resolves true on the action, closes, and returns focus", async () => {
    const { user, ask, onResult } = setup({ confirmWith: DELETE });
    await user.click(ask);
    await user.click(await screen.findByRole("button", { name: "Delete project" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onResult.mock.calls).toEqual([[true]]);
    await waitFor(() => expect(document.activeElement).toBe(ask));
  });

  test.each(["Escape", "Cancel"])("resolves false on %s", async (how) => {
    const { user, ask, onResult } = setup({ confirmWith: DELETE });
    await user.click(ask);
    const cancel = await screen.findByRole("button", { name: "Cancel" });
    if (how === "Escape") await user.keyboard("{Escape}"); else await user.click(cancel);
    await waitFor(() => expect(onResult.mock.calls).toEqual([[false]]));
  });

  test("a newer request cancels the older one", async () => {
    const results: Array<[string, boolean]> = [];
    let confirm!: ReturnType<typeof useConfirm>;
    const Grab = () => { confirm = useConfirm(); return null; };
    render(<ConfirmProvider><Grab /></ConfirmProvider>);
    void confirm({ title: "First?", confirmLabel: "Go" }).then((r) => results.push(["first", r]));
    void confirm({ title: "Second?", confirmLabel: "Go" }).then((r) => results.push(["second", r]));
    await screen.findByRole("alertdialog", { name: "Second?" });
    expect(results).toEqual([["first", false]]);
    await userEvent.click(screen.getByRole("button", { name: "Go" }));
    await waitFor(() => expect(results).toEqual([["first", false], ["second", true]]));
  });

  test("unmounting the component that asked cancels and closes", async () => {
    const onResult = vi.fn();
    let hide!: () => void;
    const Page = () => {
      const [shown, setShown] = useState(true);
      hide = () => setShown(false);
      return shown ? <Asker confirmWith={DELETE} onResult={onResult} /> : null;
    };
    render(<ConfirmProvider><Page /></ConfirmProvider>);
    await userEvent.click(screen.getByText("ask"));
    await screen.findByRole("alertdialog");
    hide();
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(onResult.mock.calls).toEqual([[false]]);
  });

  test("throws without a provider instead of silently skipping the question", () => {
    const quiet = vi.spyOn(console, "error").mockImplementation(() => {});
    expect(() => render(<Asker confirmWith={DELETE} onResult={() => {}} />)).toThrow(/ConfirmProvider/);
    quiet.mockRestore();
  });
});

describe("usePrompt", () => {
  test("focuses a labelled field and submits trimmed text on Enter", async () => {
    const { user, ask, onResult } = setup({ promptWith: NAME });
    await user.click(ask);
    const input = await screen.findByRole("textbox", { name: "Project name" });
    await waitFor(() => expect(document.activeElement).toBe(input));
    await user.keyboard("  demo {Enter}");
    await waitFor(() => expect(onResult.mock.calls).toEqual([["demo"]]));
  });

  test("shows the error in place, keeps the dialog open, and clears once fixed", async () => {
    const { user, ask, onResult } = setup({ promptWith: NAME });
    await user.click(ask);
    const input = await screen.findByRole("textbox", { name: "Project name" });
    await user.type(input, "a b");
    expect(screen.queryByText("No spaces allowed.")).toBeNull();
    await user.keyboard("{Enter}");
    await screen.findByText("No spaces allowed.");
    expect(input.getAttribute("aria-invalid")).toBe("true");
    expect(onResult).not.toHaveBeenCalled();
    await user.clear(input);
    await user.type(input, "ab");
    await waitFor(() => expect(screen.queryByText("No spaces allowed.")).toBeNull());
    await user.click(screen.getByRole("button", { name: "Create project" }));
    await waitFor(() => expect(onResult.mock.calls).toEqual([["ab"]]));
  });

  test("starts with the default value selected, and resolves null on Escape", async () => {
    const { user, ask, onResult } = setup({ promptWith: { ...NAME, defaultValue: "old" } });
    await user.click(ask);
    const input = (await screen.findByRole("textbox")) as HTMLInputElement;
    await waitFor(() => expect([input.selectionStart, input.selectionEnd]).toEqual([0, 3]));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(onResult.mock.calls).toEqual([[null]]));
  });
});
