"use client"

import { useState, useEffect } from "react"
import { Loader2 } from "lucide-react"
import { Button } from "@/components/ui/button"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import { Input } from "@/components/ui/input"
import { Label } from "@/components/ui/label"
import { Textarea } from "@/components/ui/textarea"
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { createDomain } from "@/lib/domain-modeling-api"
import { getCatalogTree } from "@/lib/api"
import type { DomainVisibility } from "@/types/domain-modeling"

interface CreateDomainDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: () => void
}

export function CreateDomainDialog({
  open,
  onOpenChange,
  onCreated,
}: CreateDomainDialogProps) {
  const [name, setName] = useState("")
  const [namespace, setNamespace] = useState("")
  const [displayName, setDisplayName] = useState("")
  const [description, setDescription] = useState("")
  const [catalog, setCatalog] = useState("")
  const [visibility, setVisibility] = useState<DomainVisibility>("private")
  const [catalogs, setCatalogs] = useState<string[]>([])
  const [isLoading, setIsLoading] = useState(false)
  const [isLoadingCatalogs, setIsLoadingCatalogs] = useState(true)
  const [error, setError] = useState<string | null>(null)

  // Load catalogs
  useEffect(() => {
    if (open) {
      setIsLoadingCatalogs(true)
      getCatalogTree().then((result) => {
        if (result.data?.tree) {
          const catalogNames = Object.keys(result.data.tree)
          setCatalogs(catalogNames)
          if (catalogNames.length > 0 && !catalog) {
            setCatalog(catalogNames[0])
          }
        }
        setIsLoadingCatalogs(false)
      })
    }
  }, [open, catalog])

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setName("")
      setNamespace("")
      setDisplayName("")
      setDescription("")
      setVisibility("private")
      setError(null)
    }
  }, [open])

  // Auto-generate namespace from name
  const handleNameChange = (value: string) => {
    setName(value)
    // Auto-generate namespace if user hasn't manually edited it
    if (!namespace || namespace === generateNamespace(name)) {
      setNamespace(generateNamespace(value))
    }
  }

  const generateNamespace = (input: string) => {
    return input
      .toLowerCase()
      .replace(/[^a-z0-9_]/g, "_")
      .replace(/_+/g, "_")
      .replace(/^_|_$/g, "")
  }

  const handleCreate = async () => {
    if (!name.trim()) {
      setError("Domain name is required")
      return
    }

    if (!namespace.trim()) {
      setError("Namespace is required")
      return
    }

    if (!catalog) {
      setError("Please select a catalog")
      return
    }

    // Validate name format
    const namePattern = /^[a-z][a-z0-9_]*$/
    if (!namePattern.test(name)) {
      setError("Name must start with a letter and contain only lowercase letters, numbers, and underscores")
      return
    }

    if (!namePattern.test(namespace)) {
      setError("Namespace must start with a letter and contain only lowercase letters, numbers, and underscores")
      return
    }

    setIsLoading(true)
    setError(null)

    try {
      await createDomain({
        name: name.trim(),
        namespace: namespace.trim(),
        display_name: displayName.trim() || name.trim(),
        description: description.trim() || undefined,
        catalog,
        visibility,
      })

      onCreated()
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create domain")
    } finally {
      setIsLoading(false)
    }
  }

  const isValid = name.trim() && namespace.trim() && catalog

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle>Create New Domain</DialogTitle>
          <DialogDescription>
            Create a semantic layer domain to model your business entities. Views will be
            generated in the specified namespace.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <div className="grid gap-2">
            <Label htmlFor="name">Name</Label>
            <Input
              id="name"
              placeholder="sales_analytics"
              value={name}
              onChange={(e) => handleNameChange(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Internal identifier (lowercase, alphanumeric, underscores)
            </p>
          </div>

          <div className="grid gap-2">
            <Label htmlFor="namespace">View Namespace</Label>
            <Input
              id="namespace"
              placeholder="analytics"
              value={namespace}
              onChange={(e) => setNamespace(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Generated views will be created in this namespace
            </p>
          </div>

          <div className="grid gap-2">
            <Label htmlFor="displayName">Display Name</Label>
            <Input
              id="displayName"
              placeholder="Sales Analytics"
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              placeholder="Business intelligence models for sales data..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="catalog">Catalog</Label>
            <Select value={catalog} onValueChange={setCatalog}>
              <SelectTrigger id="catalog">
                <SelectValue placeholder="Select catalog" />
              </SelectTrigger>
              <SelectContent>
                {isLoadingCatalogs ? (
                  <SelectItem value="loading" disabled>
                    Loading catalogs...
                  </SelectItem>
                ) : catalogs.length === 0 ? (
                  <SelectItem value="none" disabled>
                    No catalogs available
                  </SelectItem>
                ) : (
                  catalogs.map((cat) => (
                    <SelectItem key={cat} value={cat}>
                      {cat}
                    </SelectItem>
                  ))
                )}
              </SelectContent>
            </Select>
            <p className="text-xs text-muted-foreground">
              Entities can only reference tables from this catalog
            </p>
          </div>

          <div className="grid gap-2">
            <Label htmlFor="visibility">Visibility</Label>
            <Select
              value={visibility}
              onValueChange={(v) => setVisibility(v as DomainVisibility)}
            >
              <SelectTrigger id="visibility">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                <SelectItem value="private">Private (only you)</SelectItem>
                <SelectItem value="group">Group (shared with groups)</SelectItem>
                <SelectItem value="public">Public (everyone)</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {catalog && namespace && (
            <div className="p-3 bg-muted rounded-lg">
              <p className="text-sm font-medium">Generated views location:</p>
              <code className="text-sm text-muted-foreground">
                {catalog}.{namespace}.*
              </code>
            </div>
          )}

          {error && <p className="text-sm text-destructive">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleCreate} disabled={isLoading || !isValid}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Create Domain
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
