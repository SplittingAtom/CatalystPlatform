"use client"

import type { DomainSummary } from "@/types/domain-modeling"
import { Card, CardContent, CardHeader } from "@/components/ui/card"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import {
  Network,
  MoreVertical,
  Trash2,
  Database,
  Box,
  Eye,
  Lock,
  Users,
  Globe,
} from "lucide-react"
import { formatDistanceToNow } from "date-fns"

interface DomainCardProps {
  domain: DomainSummary
  onClick: () => void
  onDelete: () => void
  isOwner: boolean
}

const statusColors = {
  draft: "bg-yellow-500/10 text-yellow-600 border-yellow-500/20",
  published: "bg-green-500/10 text-green-600 border-green-500/20",
  archived: "bg-gray-500/10 text-gray-600 border-gray-500/20",
}

const visibilityIcons = {
  private: Lock,
  group: Users,
  public: Globe,
}

export function DomainCard({ domain, onClick, onDelete, isOwner }: DomainCardProps) {
  const VisibilityIcon = visibilityIcons[domain.visibility]

  return (
    <Card
      className="cursor-pointer hover:border-primary/50 transition-colors"
      onClick={onClick}
    >
      <CardHeader className="pb-2">
        <div className="flex items-start justify-between">
          <div className="flex items-center gap-2">
            <div className="p-2 rounded-lg bg-primary/10">
              <Network className="h-4 w-4 text-primary" />
            </div>
            <div>
              <h3 className="font-medium leading-none">{domain.display_name}</h3>
              <p className="text-xs text-muted-foreground mt-1">
                {domain.catalog}.{domain.namespace}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <Badge variant="outline" className={statusColors[domain.status]}>
              {domain.status}
            </Badge>

            {isOwner && (
              <DropdownMenu>
                <DropdownMenuTrigger asChild onClick={(e) => e.stopPropagation()}>
                  <Button variant="ghost" size="icon" className="h-8 w-8" aria-label="Domain actions">
                    <MoreVertical className="h-4 w-4" />
                  </Button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="end">
                  <DropdownMenuItem
                    className="text-destructive focus:text-destructive"
                    onClick={(e) => {
                      e.stopPropagation()
                      onDelete()
                    }}
                  >
                    <Trash2 className="h-4 w-4 mr-2" />
                    Delete
                  </DropdownMenuItem>
                </DropdownMenuContent>
              </DropdownMenu>
            )}
          </div>
        </div>
      </CardHeader>

      <CardContent>
        {domain.description && (
          <p className="text-sm text-muted-foreground line-clamp-2 mb-3">
            {domain.description}
          </p>
        )}

        <div className="flex items-center gap-4 text-sm text-muted-foreground">
          <div className="flex items-center gap-1">
            <Box className="h-4 w-4" />
            <span>{domain.entity_count} entities</span>
          </div>

          <div className="flex items-center gap-1">
            <Database className="h-4 w-4" />
            <span>{domain.catalog}</span>
          </div>

          <div className="flex items-center gap-1" title={domain.visibility}>
            <VisibilityIcon className="h-4 w-4" />
          </div>
        </div>

        <div className="flex items-center justify-between mt-3 pt-3 border-t text-xs text-muted-foreground">
          <span>
            Updated {formatDistanceToNow(new Date(domain.updated_at), { addSuffix: true })}
          </span>
          {domain.owner_name && <span>by {domain.owner_name}</span>}
        </div>
      </CardContent>
    </Card>
  )
}
