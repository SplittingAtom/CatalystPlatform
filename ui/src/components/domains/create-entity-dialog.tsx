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
import type { EntityCreate } from "@/types/domain-modeling"

interface CreateEntityDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  onCreated: (data: EntityCreate) => Promise<void>
}

const ENTITY_ICONS = [
  { value: "box", label: "Box" },
  { value: "table", label: "Table" },
  { value: "chart", label: "Chart" },
]

const ENTITY_COLORS = [
  { value: "#7aa2f7", label: "Blue" },
  { value: "#9ece6a", label: "Green" },
  { value: "#bb9af7", label: "Purple" },
  { value: "#ff9e64", label: "Orange" },
  { value: "#f7768e", label: "Red" },
  { value: "#7dcfff", label: "Cyan" },
  { value: "#e0af68", label: "Yellow" },
]

export function CreateEntityDialog({
  open,
  onOpenChange,
  onCreated,
}: CreateEntityDialogProps) {
  const [name, setName] = useState("")
  const [displayName, setDisplayName] = useState("")
  const [description, setDescription] = useState("")
  const [icon, setIcon] = useState("box")
  const [color, setColor] = useState("#7aa2f7")
  const [isLoading, setIsLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  // Reset form when dialog opens
  useEffect(() => {
    if (open) {
      setName("")
      setDisplayName("")
      setDescription("")
      setIcon("box")
      setColor("#7aa2f7")
      setError(null)
    }
  }, [open])

  // Auto-generate name from display name
  const handleDisplayNameChange = (value: string) => {
    setDisplayName(value)
    // Auto-generate name if user hasn't manually edited it
    if (!name || name === generateName(displayName)) {
      setName(generateName(value))
    }
  }

  const generateName = (input: string) => {
    return input
      .toLowerCase()
      .replace(/[^a-z0-9_]/g, "_")
      .replace(/_+/g, "_")
      .replace(/^_|_$/g, "")
  }

  const handleCreate = async () => {
    if (!name.trim()) {
      setError("Entity name is required")
      return
    }

    if (!displayName.trim()) {
      setError("Display name is required")
      return
    }

    // Validate name format
    const namePattern = /^[a-z][a-z0-9_]*$/
    if (!namePattern.test(name)) {
      setError(
        "Name must start with a letter and contain only lowercase letters, numbers, and underscores"
      )
      return
    }

    setIsLoading(true)
    setError(null)

    try {
      await onCreated({
        name: name.trim(),
        display_name: displayName.trim(),
        description: description.trim() || undefined,
        icon,
        color,
        position_x: 100 + Math.random() * 200,
        position_y: 100 + Math.random() * 200,
      })
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to create entity")
      setIsLoading(false)
    }
  }

  const isValid = name.trim() && displayName.trim()

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[425px]">
        <DialogHeader>
          <DialogTitle>Create New Entity</DialogTitle>
          <DialogDescription>
            Create a business entity to represent a logical concept in your
            domain model.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <div className="grid gap-2">
            <Label htmlFor="displayName">Display Name</Label>
            <Input
              id="displayName"
              placeholder="Customer"
              value={displayName}
              onChange={(e) => handleDisplayNameChange(e.target.value)}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="name">Internal Name</Label>
            <Input
              id="name"
              placeholder="customer"
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <p className="text-xs text-muted-foreground">
              Lowercase, alphanumeric, underscores
            </p>
          </div>

          <div className="grid gap-2">
            <Label htmlFor="description">Description (optional)</Label>
            <Textarea
              id="description"
              placeholder="Represents a customer in the system..."
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              rows={2}
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="grid gap-2">
              <Label htmlFor="icon">Icon</Label>
              <Select value={icon} onValueChange={setIcon}>
                <SelectTrigger id="icon">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {ENTITY_ICONS.map((item) => (
                    <SelectItem key={item.value} value={item.value}>
                      {item.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            <div className="grid gap-2">
              <Label htmlFor="color">Color</Label>
              <Select value={color} onValueChange={setColor}>
                <SelectTrigger id="color">
                  <div className="flex items-center gap-2">
                    <div
                      className="w-4 h-4 rounded"
                      style={{ backgroundColor: color }}
                    />
                    <span>
                      {ENTITY_COLORS.find((c) => c.value === color)?.label}
                    </span>
                  </div>
                </SelectTrigger>
                <SelectContent>
                  {ENTITY_COLORS.map((item) => (
                    <SelectItem key={item.value} value={item.value}>
                      <div className="flex items-center gap-2">
                        <div
                          className="w-4 h-4 rounded"
                          style={{ backgroundColor: item.value }}
                        />
                        <span>{item.label}</span>
                      </div>
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          </div>

          {error && <p className="text-sm text-destructive">{error}</p>}
        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleCreate} disabled={isLoading || !isValid}>
            {isLoading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
            Create Entity
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
