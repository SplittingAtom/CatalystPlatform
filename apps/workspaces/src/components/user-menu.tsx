"use client";

import { useEffect, useRef, useState } from "react";
import { Boxes, Container, HardDrive, LogOut, Package, Settings, User as UserIcon } from "lucide-react";
import { applyTheme, readTheme, type CatalystTheme } from "@catalyst/ui";
import { getMe, type Me } from "@/lib/api";
import { catalystLoginUrl } from "@/lib/session";

const THEMES: CatalystTheme[] = ["light", "dark", "tokyo-night"];

function signOut() {
  document.cookie = "catalyst_token=; Max-Age=0; path=/; domain=.atom.splittingatom.io";
  document.cookie = "catalyst_token=; Max-Age=0; path=/";
  window.location.href = catalystLoginUrl();
}

/** Right-side user badge: name + initials; click opens a role-aware menu.
 * Admins see the full Workspaces settings surface; users see profile
 * settings and preferences. */
export function UserMenu() {
  const [me, setMe] = useState<Me | null>(null);
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState<CatalystTheme>("dark");
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    getMe().then(setMe).catch(() => setMe(null));
    setTheme(readTheme());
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
  const initials = (me.display_name || me.email)
    .split(/[\s@._-]+/).filter(Boolean).slice(0, 2).map((s) => s[0]!.toUpperCase()).join("");

  const adminLinks = [
    { label: "Instances", href: "/instances", icon: Boxes },
    { label: "Containers", href: "/containers", icon: Container },
    { label: "Packages", href: "/packages", icon: Package },
    { label: "Storage", href: "/storage", icon: HardDrive },
  ];

  return (
    <div className="relative" ref={ref}>
      <button onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-2 rounded-full border bg-card pl-1 pr-3 py-1 text-sm hover:border-primary"
        title={me.email}>
        <span className="h-6 w-6 rounded-full bg-primary/20 text-primary text-xs font-semibold grid place-items-center">
          {initials}
        </span>
        <span className="hidden sm:inline font-medium">{me.display_name}</span>
      </button>

      {open && (
        <div className="absolute right-0 mt-2 w-64 rounded-lg border bg-card shadow-lg z-50 p-2 text-sm">
          <div className="px-3 py-2 border-b mb-1">
            <p className="font-semibold">{me.display_name}</p>
            <p className="text-xs text-muted-foreground">{me.email}</p>
            <p className="text-xs text-muted-foreground">
              {me.is_admin ? "Administrator" : "Member"} · @{me.forgejo_username}
            </p>
          </div>

          {me.is_admin && (
            <>
              <p className="px-3 pt-1 pb-0.5 text-xs uppercase tracking-wide text-muted-foreground">
                Workspaces administration
              </p>
              {adminLinks.map(({ label, href, icon: Icon }) => (
                <a key={href} href={href}
                  className="flex items-center gap-2 rounded px-3 py-1.5 hover:bg-secondary">
                  <Icon className="h-4 w-4 text-muted-foreground" /> {label}
                </a>
              ))}
              <div className="border-t my-1" />
            </>
          )}

          <p className="px-3 pt-1 pb-0.5 text-xs uppercase tracking-wide text-muted-foreground">
            Preferences
          </p>
          <div className="flex items-center gap-2 px-3 py-1.5">
            <Settings className="h-4 w-4 text-muted-foreground" />
            <span className="flex-1">Theme</span>
            <select value={theme}
              onChange={(e) => {
                const t = e.target.value as CatalystTheme;
                setTheme(t);
                applyTheme(t);
              }}
              className="rounded border bg-background px-1.5 py-0.5 text-xs">
              {THEMES.map((t) => <option key={t} value={t}>{t}</option>)}
            </select>
          </div>
          <a href="https://catalyst.atom.splittingatom.io"
            className="flex items-center gap-2 rounded px-3 py-1.5 hover:bg-secondary">
            <UserIcon className="h-4 w-4 text-muted-foreground" /> Profile (Data Lake)
          </a>

          <div className="border-t my-1" />
          <button onClick={signOut}
            className="w-full flex items-center gap-2 rounded px-3 py-1.5 hover:bg-secondary text-status-error">
            <LogOut className="h-4 w-4" /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}
