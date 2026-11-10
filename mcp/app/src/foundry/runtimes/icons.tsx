// Foundry Runtimes icons from Lucide (https://lucide.dev, ISC licence), paths
// copied so the app loads nothing at run time (CAT-249). They live here, not in
// ../../icons.tsx, so the other bundles stay byte-identical.
import type { JSX } from "preact";
import { Icon, type IconName } from "../../icons";

const paths: Record<string, JSX.Element> = {
  // Lucide "square": Stop.
  stop: <rect width="18" height="18" x="3" y="3" rx="2" />,
};

export type RuntimeIconName = keyof typeof paths;

/** A Runtimes icon, or one of the shared icons (play, refresh) by name. */
export function RuntimeIcon({ name, title, class: cls }: { name: RuntimeIconName | IconName; title: string; class?: string }) {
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
