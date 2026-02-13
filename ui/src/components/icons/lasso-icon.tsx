import { type SVGProps } from "react";

export function LassoIcon(props: SVGProps<SVGSVGElement>) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      {...props}
    >
      {/* Lasso loop */}
      <ellipse cx="12" cy="9" rx="9" ry="5" />
      {/* Rope tail */}
      <path d="M7 14 Q5 18 3 20 Q2 21 4 22" />
    </svg>
  );
}
