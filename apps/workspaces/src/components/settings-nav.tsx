"use client";

import { AppNav, type NavKey } from "@/components/app-nav";

/** Back-compat wrapper: the top-level settings pages render inside the
 * shared Catalyst-style AppNav. */
export function SettingsShell({ active, children }:
  { active: NavKey; children: React.ReactNode }) {
  return <AppNav active={active}>{children}</AppNav>;
}
