/** The Catalyst atom logo — identical to the Data Lake UI's. */
export function CatalystLogo({ className = "h-6 w-6" }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      className={className}
      fill="currentColor"
      stroke="currentColor"
      aria-hidden="true"
    >
      <circle cx="32" cy="32" r="6" stroke="none" />
      <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" />
      <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" transform="rotate(60 32 32)" />
      <ellipse cx="32" cy="32" rx="28" ry="10" fill="none" strokeWidth="2" opacity="0.8" transform="rotate(-60 32 32)" />
      <circle cx="60" cy="32" r="4" stroke="none" />
      <circle cx="18" cy="8" r="4" stroke="none" />
      <circle cx="18" cy="56" r="4" stroke="none" />
    </svg>
  );
}
