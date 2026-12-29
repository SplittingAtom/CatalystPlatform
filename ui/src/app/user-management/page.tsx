"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  Key,
  LogIn,
  Loader2,
  Plug,
  Shield,
  ShieldAlert,
  UserPlus,
  Users,
} from "lucide-react";
import { Card, CardContent } from "@/components/ui/card";
import { ThemeToggle } from "@/components/theme-toggle";
import { AppMenu } from "@/components/app-menu";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { useAuth } from "@/components/auth/auth-provider";
import { RequireSuperAdmin } from "@/components/auth/permission-gate";
import { SsoAdminTab } from "@/components/sso/sso-admin-tab";
import { McpSignInAdminTab } from "@/components/oauth/mcp-sign-in-admin-tab";
import {
  UsersTab,
  RolesTab,
  GroupsTab,
  ServiceAccountsTab,
} from "./components";

export default function UserManagementPage() {
  const router = useRouter();
  const { user, isLoading, authEnabled } = useAuth();

  // Redirect to login if auth is enabled and user is not logged in
  useEffect(() => {
    if (!isLoading && authEnabled && !user) {
      router.push("/login");
    }
  }, [isLoading, authEnabled, user, router]);

  if (isLoading) {
    return (
      <div className="h-screen flex items-center justify-center bg-background">
        <Loader2 className="h-8 w-8 animate-spin text-muted-foreground" />
      </div>
    );
  }

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Auth Disabled Banner */}
      {!authEnabled && (
        <Alert className="rounded-none border-x-0 border-t-0 bg-yellow-500/10 border-yellow-500/50">
          <ShieldAlert className="h-4 w-4 text-yellow-600" />
          <AlertDescription className="text-yellow-700 dark:text-yellow-400">
            Authentication is disabled. User management is not active.
          </AlertDescription>
        </Alert>
      )}

      {/* Header */}
      <header className="border-b flex-shrink-0">
        <div className="px-4 py-3 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <AppMenu />
          </div>
          <div className="flex items-center gap-4">
            <ThemeToggle />
          </div>
        </div>
      </header>

      {/* Main Content */}
      <main className="flex-1 overflow-auto p-6">
        <div className="max-w-6xl mx-auto">
          {/* Back link */}
          <Link
            href="/"
            className="inline-flex items-center gap-2 text-sm text-muted-foreground hover:text-foreground mb-6"
          >
            <ArrowLeft className="h-4 w-4" />
            Back to Dashboard
          </Link>

          <div className="flex items-center gap-3 mb-6">
            <Users className="h-8 w-8 text-primary" />
            <div>
              <h1 className="text-2xl font-bold">User Management</h1>
              <p className="text-muted-foreground">
                Manage users, roles, groups, and service accounts
              </p>
            </div>
          </div>

          {!authEnabled ? (
            <Card>
              <CardContent className="py-12">
                <div className="text-center space-y-4">
                  <ShieldAlert className="h-16 w-16 mx-auto text-yellow-500" />
                  <h2 className="text-xl font-semibold">Authentication Disabled</h2>
                  <p className="text-muted-foreground max-w-md mx-auto">
                    User management is only available when authentication is enabled.
                    Set <code className="bg-muted px-1 py-0.5 rounded">FEATURE_AUTH_ENABLED=true</code> to enable authentication.
                  </p>
                </div>
              </CardContent>
            </Card>
          ) : (
            <RequireSuperAdmin
              fallback={
                <Card>
                  <CardContent className="py-12">
                    <div className="text-center space-y-4">
                      <Shield className="h-16 w-16 mx-auto text-muted-foreground" />
                      <h2 className="text-xl font-semibold">Access Denied</h2>
                      <p className="text-muted-foreground max-w-md mx-auto">
                        You need super admin privileges to access user management.
                      </p>
                    </div>
                  </CardContent>
                </Card>
              }
            >
              <Tabs defaultValue="users" className="space-y-4">
                <TabsList className="grid w-full grid-cols-6">
                  <TabsTrigger value="users" className="flex items-center gap-2">
                    <UserPlus className="h-4 w-4" />
                    Users
                  </TabsTrigger>
                  <TabsTrigger value="groups" className="flex items-center gap-2">
                    <Users className="h-4 w-4" />
                    Groups
                  </TabsTrigger>
                  <TabsTrigger value="roles" className="flex items-center gap-2">
                    <Shield className="h-4 w-4" />
                    Roles
                  </TabsTrigger>
                  <TabsTrigger value="service-accounts" className="flex items-center gap-2">
                    <Key className="h-4 w-4" />
                    Service Accounts
                  </TabsTrigger>
                  <TabsTrigger value="sso" className="flex items-center gap-2">
                    <LogIn className="h-4 w-4" />
                    Single sign-on
                  </TabsTrigger>
                  <TabsTrigger value="mcp-sign-in" className="flex items-center gap-2">
                    <Plug className="h-4 w-4" />
                    MCP sign-in
                  </TabsTrigger>
                </TabsList>

                <Card>
                  <CardContent className="pt-6">
                    <TabsContent value="users" className="mt-0">
                      <UsersTab />
                    </TabsContent>
                    <TabsContent value="groups" className="mt-0">
                      <GroupsTab />
                    </TabsContent>
                    <TabsContent value="roles" className="mt-0">
                      <RolesTab />
                    </TabsContent>
                    <TabsContent value="service-accounts" className="mt-0">
                      <ServiceAccountsTab />
                    </TabsContent>
                    <TabsContent value="sso" className="mt-0">
                      <SsoAdminTab />
                    </TabsContent>
                    <TabsContent value="mcp-sign-in" className="mt-0">
                      <McpSignInAdminTab />
                    </TabsContent>
                  </CardContent>
                </Card>
              </Tabs>
            </RequireSuperAdmin>
          )}
        </div>
      </main>
    </div>
  );
}
