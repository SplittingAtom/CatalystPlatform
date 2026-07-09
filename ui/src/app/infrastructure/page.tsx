import { redirect } from "next/navigation";

/**
 * The Infrastructure UI moved into the unified Systems Admin UI (/admin).
 * This redirect keeps old bookmarks and deep links working.
 */
export default function InfrastructureRedirect() {
  redirect("/admin?section=infrastructure");
}
