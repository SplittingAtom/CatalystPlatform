import { redirect } from "next/navigation";

/**
 * The Configurations UI moved into the unified Systems Admin UI (/admin).
 * This redirect keeps old bookmarks and deep links working.
 */
export default function ConfigurationsRedirect() {
  redirect("/admin?section=configurations");
}
