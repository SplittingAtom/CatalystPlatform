// Lake Query's own icons (CAT-296), from Lucide (https://lucide.dev, ISC
// licence), paths copied so nothing loads at run time. Kept out of the shared
// src/icons.tsx so the other apps' bundles (and their pinned hashes) do not change.
import type { JSX } from "preact";

const paths = {
  cpu: (
    <>
      <rect width="16" height="16" x="4" y="4" rx="2" />
      <rect width="6" height="6" x="9" y="9" rx="1" />
      <path d="M15 2v2M15 20v2M2 15h2M2 9h2M20 15h2M20 9h2M9 2v2M9 20v2" />
    </>
  ),
  zap: <path d="M4 14a1 1 0 0 1-.78-1.63l9.9-10.2a.5.5 0 0 1 .86.46l-1.92 6.02A1 1 0 0 0 13 10h7a1 1 0 0 1 .78 1.63l-9.9 10.2a.5.5 0 0 1-.86-.46l1.92-6.02A1 1 0 0 0 11 14z" />,
  chart: <path d="M3 3v16a2 2 0 0 0 2 2h16M18 17V9M13 17V5M8 17v-3" />,
  sliders: <path d="M10 5H3M12 19H3M14 3v4M16 17v4M21 12h-9M21 19h-5M21 5h-7M8 10v4M8 12H3" />,
  sortAsc: <path d="m5 12 7-7 7 7M12 19V5" />,
  sortDesc: <path d="M12 5v14m7-7-7 7-7-7" />,
  sortNone: <path d="m21 16-4 4-4-4M17 20V4M3 8l4-4 4 4M7 4v16" />,
  close: <path d="M18 6 6 18M6 6l12 12" />,
  table: (
    <>
      <path d="M12 3v18" />
      <rect width="18" height="18" x="3" y="3" rx="2" />
      <path d="M3 9h18M3 15h18" />
    </>
  ),
} satisfies Record<string, JSX.Element>;

export type QueryIconName = keyof typeof paths;

/** Same markup as the shared Icon: a titled, stroked 24x24 Lucide glyph. */
export function QIcon({ name, title }: { name: QueryIconName; title: string }) {
  return (
    <svg class="icon" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor"
      stroke-width="2" stroke-linecap="round" stroke-linejoin="round" role="img" aria-label={title}>
      <title>{title}</title>
      {paths[name]}
    </svg>
  );
}
