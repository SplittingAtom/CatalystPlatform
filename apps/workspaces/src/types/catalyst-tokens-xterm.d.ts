/** Ambient types for the untyped JS emitted by the Style Dictionary
 * pipeline (packages/tokens/dist/xterm/index.js). */
declare module "@catalyst/tokens/xterm" {
  import type { ITheme } from "@xterm/xterm";

  export const light: ITheme;
  export const dark: ITheme;
  export const tokyoNight: ITheme;
  export function getTerminalTheme(name: string): ITheme;
}
