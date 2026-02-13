"use client"

import { useState, useEffect, useCallback } from "react"
import { ThemeProvider } from "@/components/theme-provider"
import { AuthProvider, useAuth } from "@/components/auth/auth-provider"
import { DomainList } from "@/components/domains/domain-list"
import { CreateDomainDialog } from "@/components/domains/create-domain-dialog"
import { listDomains, deleteDomain } from "@/lib/domain-modeling-api"
import type { DomainSummary, DomainListFilters } from "@/types/domain-modeling"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { Plus, Search, Network, ArrowLeft } from "lucide-react"
import { useRouter } from "next/navigation"
import Link from "next/link"

function DomainsPageContent() {
  const { user, isLoading: authLoading } = useAuth()
  const router = useRouter()

  const [domains, setDomains] = useState<DomainSummary[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [total, setTotal] = useState(0)
  const [page, setPage] = useState(1)
  const [hasMore, setHasMore] = useState(false)

  // Filters
  const [scope, setScope] = useState<"all" | "my" | "public">("all")
  const [status, setStatus] = useState<string>("all")
  const [search, setSearch] = useState("")

  // Dialog state
  const [isCreateDialogOpen, setIsCreateDialogOpen] = useState(false)

  const fetchDomains = useCallback(async () => {
    setIsLoading(true)
    setError(null)

    try {
      const filters: DomainListFilters = {
        scope,
        page,
        limit: 20,
        sort_by: "updated",
        sort_order: "desc",
      }

      if (status && status !== "all") {
        filters.status = status as "draft" | "published" | "archived"
      }

      if (search) {
        filters.search = search
      }

      const result = await listDomains(filters)
      setDomains(result.domains)
      setTotal(result.total)
      setHasMore(result.has_more)
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load domains")
      setDomains([])
    } finally {
      setIsLoading(false)
    }
  }, [scope, status, search, page])

  useEffect(() => {
    if (!authLoading && user) {
      fetchDomains()
    }
  }, [authLoading, user, fetchDomains])

  const handleDelete = async (domain: DomainSummary) => {
    if (!confirm(`Are you sure you want to delete "${domain.display_name}"?`)) {
      return
    }

    try {
      await deleteDomain(domain.id)
      fetchDomains()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete domain")
    }
  }

  const handleSelect = (domain: DomainSummary) => {
    router.push(`/domains/${domain.id}`)
  }

  const handleCreated = () => {
    setIsCreateDialogOpen(false)
    fetchDomains()
  }

  if (authLoading) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        Loading...
      </div>
    )
  }

  if (!user) {
    return (
      <div className="h-screen flex items-center justify-center text-muted-foreground">
        Please log in to view domains
      </div>
    )
  }

  return (
    <div className="h-screen flex flex-col bg-background">
      {/* Header */}
      <header className="border-b px-6 py-4">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-4">
            <Link href="/">
              <Button variant="ghost" size="icon" aria-label="Back to home">
                <ArrowLeft className="h-4 w-4" />
              </Button>
            </Link>
            <div className="flex items-center gap-2">
              <Network className="h-6 w-6 text-primary" />
              <h1 className="text-xl font-semibold">Domain Modeling</h1>
            </div>
          </div>
          <Button onClick={() => setIsCreateDialogOpen(true)}>
            <Plus className="h-4 w-4 mr-2" />
            Create Domain
          </Button>
        </div>

        {/* Filters */}
        <div className="flex items-center gap-4 mt-4">
          <div className="relative flex-1 max-w-sm">
            <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-muted-foreground" />
            <Input
              placeholder="Search domains..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value)
                setPage(1)
              }}
              className="pl-9"
            />
          </div>

          <Select
            value={scope}
            onValueChange={(value) => {
              setScope(value as "all" | "my" | "public")
              setPage(1)
            }}
          >
            <SelectTrigger className="w-32">
              <SelectValue placeholder="Scope" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All</SelectItem>
              <SelectItem value="my">My Domains</SelectItem>
              <SelectItem value="public">Public</SelectItem>
            </SelectContent>
          </Select>

          <Select
            value={status}
            onValueChange={(value) => {
              setStatus(value)
              setPage(1)
            }}
          >
            <SelectTrigger className="w-32">
              <SelectValue placeholder="Status" />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="all">All Statuses</SelectItem>
              <SelectItem value="draft">Draft</SelectItem>
              <SelectItem value="published">Published</SelectItem>
              <SelectItem value="archived">Archived</SelectItem>
            </SelectContent>
          </Select>

          {total > 0 && (
            <span className="text-sm text-muted-foreground">
              {total} domain{total !== 1 ? "s" : ""}
            </span>
          )}
        </div>
      </header>

      {/* Content */}
      <main className="flex-1 overflow-auto p-6">
        <DomainList
          domains={domains}
          isLoading={isLoading}
          error={error}
          onSelect={handleSelect}
          onDelete={handleDelete}
          userId={user.id}
        />

        {/* Pagination */}
        {(hasMore || page > 1) && (
          <div className="flex justify-center gap-2 mt-6">
            <Button
              variant="outline"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={page <= 1}
            >
              Previous
            </Button>
            <span className="flex items-center px-4 text-sm text-muted-foreground">
              Page {page}
            </span>
            <Button
              variant="outline"
              onClick={() => setPage((p) => p + 1)}
              disabled={!hasMore}
            >
              Next
            </Button>
          </div>
        )}
      </main>

      {/* Create Domain Dialog */}
      <CreateDomainDialog
        open={isCreateDialogOpen}
        onOpenChange={setIsCreateDialogOpen}
        onCreated={handleCreated}
      />
    </div>
  )
}

export default function DomainsPage() {
  return (
    <ThemeProvider
      attribute="class"
      defaultTheme="system"
      enableSystem
      themes={["light", "dark", "tokyo-night"]}
      disableTransitionOnChange
    >
      <AuthProvider>
        <DomainsPageContent />
      </AuthProvider>
    </ThemeProvider>
  )
}
