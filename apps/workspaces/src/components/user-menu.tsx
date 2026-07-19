"use client";

import { useEffect, useRef, useState } from "react";
import {
  Boxes, Container, HardDrive, LogOut, Package, User as UserIcon,
} from "lucide-react";
import { getMe, type Me } from "@/lib/api";
import { catalystLoginUrl } from "@/lib/session";

function signOut() {
  document.cookie = "catalyst_token=; Max-Age=0; path=/; domain=.atom.splittingatom.io";
  document.cookie = "catalyst_token=; Max-Age=0; path=/";
  window.location.href = catalystLoginUrl();
}

/** User badge + dropdown, matching the Catalyst Data Lake UI exactly:
 * a ghost button (User icon + truncated name) opening a w-56 menu with a
 * name/email/role label block, admin links behind a separator, and a red
 * sign-out. */
export function UserMenu() {
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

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

  const adminLinks = [
    { label: "Instances", href: "/instances", icon: Boxes },
    { label: "Containers", href: "/containers", icon: Container },
    { label: "Packages", href: "/packages", icon: Package },
    { label: "Storage", href: "/storage", icon: HardDrive },
  ];

  const item =
    "relative flex w-full cursor-pointer select-none items-center rounded-sm px-2 py-1.5 text-sm outline-none transition-colors hover:bg-accent hover:text-accent-foreground";

  return (
    <div className="relative" ref={ref}>
      {/* trigger: ghost button, exactly like Catalyst's */}
      <button
        onClick={() => setOpen((o) => !o)}
        className="inline-flex h-9 items-center justify-center gap-2 rounded-md px-3 text-sm font-medium transition-colors hover:bg-accent hover:text-accent-foreground"
      >
        <UserIcon className="h-4 w-4" />
        <span className="max-w-[100px] truncate">{me.display_name || me.email}</span>
      </button>

      {open && (
        <div className="absolute right-0 mt-1 z-50 w-56 rounded-md border bg-popover p-1 text-popover-foreground shadow-md">
          <div className="px-2 py-1.5 font-normal">
            <div className="flex flex-col space-y-1">
              <p className="text-sm font-medium leading-none">{me.display_name || "User"}</p>
              <p className="text-xs leading-none text-muted-foreground">{me.email}</p>
              {me.role && (
                <p className="text-xs leading-none text-muted-foreground">Role: {me.role}</p>
              )}
            </div>
          </div>

          {me.is_admin && (
            <>
              <div className="-mx-1 my-1 h-px bg-border" />
              {adminLinks.map(({ label, href, icon: Icon }) => (
                <a key={href} href={href} className={item}>
                  <Icon className="mr-2 h-4 w-4" />
                  {label}
                </a>
              ))}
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
