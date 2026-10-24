// Foundry tree icons from Lucide (https://lucide.dev, ISC licence), paths
// copied so the app loads nothing at run time. They live apart from
// ../icons.tsx on purpose: every bundle inlines the whole icon map it imports,
// so adding them there would change the three lake artifacts byte for byte.
import type { JSX } from "preact";
import { Icon, type IconName } from "../icons";

// A workspace is a briefcase, a project (repository) a git branch, an
// application a box.
const paths: Record<string, JSX.Element> = {
  workspace: (
    <>
      <path d="M16 20V4a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v16" />
      <rect width="20" height="14" x="2" y="6" rx="2" />
    </>
  ),
  project: (
    <>
      <line x1="6" x2="6" y1="3" y2="15" />
      <circle cx="18" cy="6" r="3" />
      <circle cx="6" cy="18" r="3" />
      <path d="M18 9a9 9 0 0 1-9 9" />
    </>
  ),
  application: (
    <>
      <path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" />
      <path d="m3.3 7 8.7 5 8.7-5" />
      <path d="M12 22V12" />
    </>
  ),
};

export type FoundryIconName = keyof typeof paths;

/** A Foundry icon, or one of the shared icons (chevron, refresh) by name. */
export function FoundryIcon({ name, title, class: cls }: { name: FoundryIconName | IconName; title: string; class?: string }) {
  const path = paths[name];
  if (!path) return <Icon name={name as IconName} title={title} class={cls} />;
  return (
    <svg class={`icon ${cls ?? ""}`} viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label={title}>
      <title>{title}</title>
      {path}
    </svg>
  );
}
