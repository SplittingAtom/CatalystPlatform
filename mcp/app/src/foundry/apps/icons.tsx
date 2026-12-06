// Application Picker icons from Lucide (https://lucide.dev, ISC licence), paths
// copied so the app loads nothing at run time. They live here, not in
// ../../icons.tsx or ../icons.tsx, so the other bundles stay byte-identical.
import type { JSX } from "preact";
import type { IconName } from "../../icons";
import { FoundryIcon, type FoundryIconName } from "../icons";

const paths: Record<string, JSX.Element> = {
  // Lucide "square": Stop.
  stop: <rect width="14" height="14" x="5" y="5" rx="2" />,
  // Lucide "x": Cancel.
  cancel: (
    <>
      <path d="M18 6 6 18" />
      <path d="m6 6 12 12" />
    </>
  ),
};

export type AppsIconName = keyof typeof paths;

/** An Application Picker icon, or a Foundry/shared icon (play, refresh) by name. */
export function AppsIcon({ name, title }: { name: AppsIconName | FoundryIconName | IconName; title: string }) {
  const path = paths[name];
  if (!path) return <FoundryIcon name={name as FoundryIconName} title={title} />;
  return (
    <svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label={title}>
      <title>{title}</title>
      {path}
    </svg>
  );
}
