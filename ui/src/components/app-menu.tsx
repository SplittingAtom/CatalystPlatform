"use client";

import { useRouter } from "next/navigation";
import { Atom, Settings, LayoutDashboard, Users, UserCog } from "lucide-react";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";

const menuItems = [
  {
    label: "Dashboard",
    href: "/",
    icon: LayoutDashboard,
    description: "Main application dashboard",
  },
  {
    label: "Configurations",
    href: "/configurations",
    icon: Settings,
    description: "System configurations",
  },
  {
    label: "User Management",
    href: "/user-management",
    icon: Users,
    description: "Manage users and roles",
  },
  {
    label: "Personal Settings",
    href: "/settings",
    icon: UserCog,
    description: "Your personal settings",
  },
];

export function AppMenu() {
  const router = useRouter();

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button className="flex items-center gap-3 hover:opacity-80 transition-opacity focus:outline-none">
          <Atom className="h-6 w-6 text-primary" />
          <h1 className="text-xl font-semibold">Catalyst</h1>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-56">
        {menuItems.map((item, index) => (
          <div key={item.href}>
            {index > 0 && index === 1 && <DropdownMenuSeparator />}
            <DropdownMenuItem
              onClick={() => router.push(item.href)}
              className="cursor-pointer"
            >
              <item.icon className="h-4 w-4 mr-2" />
              <div className="flex flex-col">
                <span>{item.label}</span>
                <span className="text-xs text-muted-foreground">
                  {item.description}
                </span>
              </div>
            </DropdownMenuItem>
          </div>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
