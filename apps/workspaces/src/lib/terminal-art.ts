/** ANSI splash art for the Workload terminal. */

/** 256-color codes, orange → pink → violet, one per logo row. */
const GRADIENT = [208, 209, 205, 199, 171, 135];

const FOUNDRY = [
  "███████╗ ██████╗ ██╗   ██╗███╗   ██╗██████╗ ██████╗ ██╗   ██╗",
  "██╔════╝██╔═══██╗██║   ██║████╗  ██║██╔══██╗██╔══██╗╚██╗ ██╔╝",
  "█████╗  ██║   ██║██║   ██║██╔██╗ ██║██║  ██║██████╔╝ ╚████╔╝ ",
  "██╔══╝  ██║   ██║██║   ██║██║╚██╗██║██║  ██║██╔══██╗  ╚██╔╝  ",
  "██║     ╚██████╔╝╚██████╔╝██║ ╚████║██████╔╝██║  ██║   ██║   ",
  "╚═╝      ╚═════╝  ╚═════╝ ╚═╝  ╚═══╝╚═════╝ ╚═╝  ╚═╝   ╚═╝   ",
];

/** Lines to write (via term.writeln) before the shell attaches. */
export function foundrySplash(workload: {
  name: string;
  container?: string | null;
}): string[] {
  const suffix = workload.container ? ` · ${workload.container}` : "";
  return [
    "",
    "  \x1b[2m⬢  C A T A L Y S T\x1b[0m",
    ...FOUNDRY.map((row, i) => `  \x1b[38;5;${GRADIENT[i]}m${row}\x1b[0m`),
    "",
    `  \x1b[1m${workload.name}\x1b[0m\x1b[2m${suffix} · shell session\x1b[0m`,
    "",
  ];
}
