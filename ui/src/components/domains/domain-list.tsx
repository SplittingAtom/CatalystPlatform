"use client"

import type { DomainSummary } from "@/types/domain-modeling"
import { DomainCard } from "./domain-card"
import { Skeleton } from "@/components/ui/skeleton"
import { AlertCircle, Network } from "lucide-react"
import { Alert, AlertDescription } from "@/components/ui/alert"

interface DomainListProps {
  domains: DomainSummary[]
  isLoading: boolean
  error: string | null
  onSelect: (domain: DomainSummary) => void
  onDelete: (domain: DomainSummary) => void
  userId: string
}

export function DomainList({
  domains,
  isLoading,
  error,
  onSelect,
  onDelete,
  userId,
}: DomainListProps) {
  if (error) {
    return (
      <Alert variant="destructive">
        <AlertCircle className="h-4 w-4" />
        <AlertDescription>{error}</AlertDescription>
      </Alert>
    )
  }

  if (isLoading) {
    return (
      <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
        {Array.from({ length: 6 }).map((_, i) => (
          <Skeleton key={i} className="h-48 rounded-lg" />
        ))}
      </div>
    )
  }

  if (domains.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center py-12 text-center">
        <Network className="h-12 w-12 text-muted-foreground mb-4" />
        <h3 className="text-lg font-medium">No domains yet</h3>
        <p className="text-sm text-muted-foreground mt-1">
          Create a domain to start building your semantic layer
        </p>
      </div>
    )
  }

  return (
    <div className="grid gap-4 md:grid-cols-2 lg:grid-cols-3">
      {domains.map((domain) => (
        <DomainCard
          key={domain.id}
          domain={domain}
          onClick={() => onSelect(domain)}
          onDelete={() => onDelete(domain)}
          isOwner={domain.owner_id === userId}
        />
      ))}
    </div>
  )
}
