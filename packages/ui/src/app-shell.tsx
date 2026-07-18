import type { ReactNode } from "react";
import { cn } from "./lib/cn";

export interface AppShellProps {
  /** Content of the top bar (rendered inside <header>). */
  header: ReactNode;
  /** Optional banner rendered above the header (alerts, notices). */
  banner?: ReactNode;
  /** Page content, rendered inside <main>. */
  children: ReactNode;
  /**
   * Rendered inside the shell after <main> — in-flow bottom panels
   * (terminal), portaled dialogs, etc.
   */
  footer?: ReactNode;
  /** id of the <main> element and target of the skip link. */
  skipTarget?: string;
  className?: string;
  headerClassName?: string;
  mainClassName?: string;
}

/**
 * Full-viewport application shell: skip link, optional banner, header bar,
 * scrollable main region. The class structure matches the Catalyst Data
 * Lake page shell so adopting it is visually lossless.
 */
export function AppShell({
  header,
  banner,
  children,
  footer,
  skipTarget = "main-content",
  className,
  headerClassName,
  mainClassName,
}: AppShellProps) {
  return (
    <div className={cn("h-screen flex flex-col bg-background", className)}>
      <a
        href={`#${skipTarget}`}
        className="sr-only focus:not-sr-only focus:absolute focus:top-4 focus:left-4 focus:z-50 bg-primary text-primary-foreground px-4 py-2 rounded"
      >
        Skip to main content
      </a>
      {banner}
      <header className={cn("border-b flex-shrink-0", headerClassName)}>{header}</header>
      <main
        id={skipTarget}
        tabIndex={-1}
        className={cn("px-4 py-4 flex-1 overflow-hidden", mainClassName)}
      >
        {children}
      </main>
      {footer}
    </div>
  );
}
