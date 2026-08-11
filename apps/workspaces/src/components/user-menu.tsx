"use client";

import { useEffect, useRef, useState } from "react";
import { Code, LogOut, Settings, SlidersHorizontal, User as UserIcon } from "lucide-react";
import { getMe, type Me } from "@/lib/api";
import { catalystLoginUrl, endSession } from "@/lib/session";

const CATALYST = "https://catalyst.atom.splittingatom.io";

async function signOut() {
  await endSession(); // clears the httpOnly BFF session cookie server-side
  document.cookie = "catalyst_token=; Max-Age=0; path=/; domain=.atom.splittingatom.io";
  document.cookie = "catalyst_token=; Max-Age=0; path=/";
  window.location.href = catalystLoginUrl();
}

function openGistsWindow() {
  const width = 1000;
  const height = 700;
  const left = (window.screen.width - width) / 2;
  const top = (window.screen.height - height) / 2;
  window.open(`${CATALYST}/gists`, "gists",
    `width=${width},height=${height},left=${left},top=${top},resizable=yes,scrollbars=yes`);
}

/** User badge + dropdown matching the Catalyst Data Lake UI: ghost button
 * (User icon + truncated name) opening a w-56 menu — name/email/role label,
 * My Gists + User Settings for everyone, a Workspaces Settings link for
 * admins, and a red Sign out. Rendered position:fixed so the header's
 * overflow-x-auto can't clip it. */
export function UserMenu() {
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; right: number } | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const btnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    getMe().then(setMe).catch(() => setMe(null));
  }, []);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  if (!me) return null;

  const toggle = () => {
    if (!open && btnRef.current) {
      const r = btnRef.current.getBoundingClientRect();
      setPos({ top: r.bottom + 4, right: Math.max(8, window.innerWidth - r.right) });
    }
    setOpen((o) => !o);
  };

  const item =
    "relative flex w-full cursor-pointer select-none items-center rounded-sm px-2 py-1.5 text-sm outline-none transition-colors hover:bg-accent hover:text-accent-foreground";

  return (
    <div className="relative" ref={ref}>
      <button
        ref={btnRef}
        onClick={toggle}
        className="inline-flex h-9 items-center justify-center gap-2 rounded-md px-3 text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
      >
        <UserIcon className="h-4 w-4" />
        <span className="max-w-[100px] truncate">{me.display_name || me.email}</span>
      </button>

      {open && pos && (
        <div
          style={{ position: "fixed", top: pos.top, right: pos.right }}
          className="z-50 w-56 rounded-md border bg-popover p-1 text-popover-foreground shadow-md"
        >
          <div className="px-2 py-1.5 font-normal">
            <div className="flex flex-col space-y-1">
              <p className="text-sm font-medium leading-none">{me.display_name || "User"}</p>
              <p className="text-xs leading-none text-muted-foreground">{me.email}</p>
              {me.role && (
                <p className="text-xs leading-none text-muted-foreground">
                  Role: {typeof me.role === "string" ? me.role : String((me.role as { name?: string })?.name ?? "user")}
                </p>
              )}
            </div>
          </div>

          <div className="-mx-1 my-1 h-px bg-border" />
          <button onClick={() => { openGistsWindow(); setOpen(false); }} className={item}>
            <Code className="mr-2 h-4 w-4" />
            My Gists
          </button>
          <a href={`${CATALYST}/settings`} target="_blank" rel="noreferrer" className={item}>
            <Settings className="mr-2 h-4 w-4" />
            User Settings
          </a>

          {me.is_admin && (
            <>
              <div className="-mx-1 my-1 h-px bg-border" />
              <a href="/settings" className={item}>
                <SlidersHorizontal className="mr-2 h-4 w-4" />
                Foundry Settings
              </a>
            </>
          )}

          <div className="-mx-1 my-1 h-px bg-border" />
          <button onClick={signOut} className={`${item} text-red-600 hover:text-red-600`}>
            <LogOut className="mr-2 h-4 w-4" />
            Sign out
          </button>
        </div>
      )}
    </div>
  );
}
