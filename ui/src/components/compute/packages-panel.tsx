"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Copy,
  FileUp,
  Loader2,
  Package,
  Pencil,
  Plus,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Badge } from "@/components/ui/badge";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Alert, AlertDescription } from "@/components/ui/alert";
import {
  adminCreatePackage,
  adminDeletePackage,
  adminDuplicatePackage,
  adminListPackages,
  adminPypiLookup,
  adminUpdatePackage,
} from "@/lib/api/compute";
import type { PackageBundle, PackageRequirement } from "@/types/compute";

const LOOKUP_DEBOUNCE_MS = 400;

interface PypiInfo {
  versions: string[];
  latest: string | null;
  loading?: boolean;
  error?: boolean;
}

/** Parse a requirements.txt file body into name/version pairs. Handles the
 * common operators (==, >=, <=, ~=, !=) and strips comments/directives. */
function parseRequirementsTxt(content: string): PackageRequirement[] {
  const out: PackageRequirement[] = [];
  const seen = new Set<string>();
  for (const raw of content.split(/\r?\n/)) {
    const line = raw.replace(/#.*$/, "").trim();
    if (!line) continue;
    // Skip pip directives, VCS/URL installs, and constraints we can't parse
    if (line.startsWith("-") || line.includes("://")) continue;
    // Strip environment markers (name==1.0 ; python_version >= '3.10')
    const beforeMarker = line.split(";")[0].trim();
    const m = beforeMarker.match(
      /^([A-Za-z0-9_.\-[\]]+)\s*(==|>=|<=|~=|!=|<|>)?\s*(.+)?$/,
    );
    if (!m) continue;
    const name = m[1].split("[")[0].toLowerCase();
    if (seen.has(name)) continue;
    seen.add(name);
    const version = m[3] ? m[3].trim() : null;
    out.push({ name, version });
  }
  return out;
}

interface FormState {
  id: string | null;
  name: string;
  description: string;
  requirements: PackageRequirement[];
  newReqName: string;
  newReqVersion: string;
}

const emptyForm: FormState = {
  id: null,
  name: "",
  description: "",
  requirements: [],
  newReqName: "",
  newReqVersion: "",
};

export function PackagesPanel() {
  const [packages, setPackages] = useState<PackageBundle[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [form, setForm] = useState<FormState>(emptyForm);
  const [submitting, setSubmitting] = useState(false);
  const [pypiLoading, setPypiLoading] = useState(false);
  const [pypiVersions, setPypiVersions] = useState<string[]>([]);
  const [pypiLatest, setPypiLatest] = useState<string | null>(null);
  const [dragActive, setDragActive] = useState(false);
  // Cache of PyPI lookups, keyed by lowercased package name. Used both by the
  // add-library row and by the per-row version dropdown on existing
  // requirements when editing.
  const [pypiCache, setPypiCache] = useState<Record<string, PypiInfo>>({});
  const lookupTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const formRef = useRef<HTMLDivElement | null>(null);

  const ensurePypiInfo = useCallback(
    async (rawName: string) => {
      const name = rawName.trim().toLowerCase();
      if (!name) return;
      if (pypiCache[name] && !pypiCache[name].loading) return;
      setPypiCache((prev) => ({
        ...prev,
        [name]: prev[name] ?? { versions: [], latest: null, loading: true },
      }));
      const r = await adminPypiLookup(name);
      setPypiCache((prev) => ({
        ...prev,
        [name]:
          r.error || !r.data
            ? { versions: [], latest: null, error: true }
            : { versions: r.data.versions, latest: r.data.latest },
      }));
    },
    [pypiCache],
  );

  const load = useCallback(async () => {
    setLoading(true);
    const r = await adminListPackages();
    setLoading(false);
    if (r.error) setError(r.error);
    else if (r.data) {
      setPackages(r.data);
      setError(null);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const toggleExpanded = (id: string) => {
    const next = new Set(expanded);
    if (next.has(id)) next.delete(id);
    else next.add(id);
    setExpanded(next);
  };

  // ---- PyPI lookup (debounced on name change) ----
  const runLookup = useCallback(
    async (pkgName: string) => {
      const name = pkgName.trim();
      if (!name) {
        setPypiVersions([]);
        setPypiLatest(null);
        return;
      }
      setPypiLoading(true);
      const r = await adminPypiLookup(name);
      setPypiLoading(false);
      if (r.error || !r.data) {
        setPypiVersions([]);
        setPypiLatest(null);
        return;
      }
      setPypiVersions(r.data.versions);
      setPypiLatest(r.data.latest);
      // Only auto-pick the latest when the user hasn't already chosen one.
      setForm((prev) =>
        prev.newReqVersion ? prev : { ...prev, newReqVersion: r.data!.latest },
      );
    },
    [],
  );

  useEffect(() => {
    if (lookupTimerRef.current) clearTimeout(lookupTimerRef.current);
    lookupTimerRef.current = setTimeout(() => {
      void runLookup(form.newReqName);
    }, LOOKUP_DEBOUNCE_MS);
    return () => {
      if (lookupTimerRef.current) clearTimeout(lookupTimerRef.current);
    };
  }, [form.newReqName, runLookup]);

  // ---- Form helpers ----
  const resetForm = () => {
    setForm(emptyForm);
    setPypiVersions([]);
    setPypiLatest(null);
  };

  const startEdit = (pkg: PackageBundle) => {
    setForm({
      id: pkg.id,
      name: pkg.name,
      description: pkg.description ?? "",
      requirements: pkg.requirements.slice(),
      newReqName: "",
      newReqVersion: "",
    });
    setPypiVersions([]);
    setPypiLatest(null);
    setError(null);
    setSuccess(null);
    // Kick off PyPI lookups for every library in the package so the version
    // dropdowns on each row are populated by the time the user wants to
    // change one. Runs in parallel; results land in pypiCache.
    for (const req of pkg.requirements) {
      void ensurePypiInfo(req.name);
    }
    // Scroll the create/edit form into view
    setTimeout(() => {
      formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 50);
  };

  const addRequirement = () => {
    const name = form.newReqName.trim().toLowerCase();
    if (!name) return;
    if (form.requirements.some((r) => r.name.toLowerCase() === name)) {
      setError(`"${name}" is already in this package.`);
      return;
    }
    setForm({
      ...form,
      requirements: [
        ...form.requirements,
        { name, version: form.newReqVersion.trim() || null },
      ],
      newReqName: "",
      newReqVersion: "",
    });
    setPypiVersions([]);
    setPypiLatest(null);
    setError(null);
  };

  const removeRequirement = (name: string) => {
    setForm({
      ...form,
      requirements: form.requirements.filter((r) => r.name !== name),
    });
  };

  const changeRequirementVersion = (name: string, version: string | null) => {
    setForm({
      ...form,
      requirements: form.requirements.map((r) =>
        r.name === name ? { ...r, version } : r,
      ),
    });
  };

  const handleSubmit = async () => {
    if (!form.name.trim()) {
      setError("Package name is required.");
      return;
    }
    if (form.requirements.length === 0) {
      setError("Add at least one library before saving.");
      return;
    }
    setSubmitting(true);
    setError(null);
    const payload = {
      name: form.name.trim(),
      description: form.description || null,
      requirements: form.requirements,
    };
    const r = form.id
      ? await adminUpdatePackage(form.id, payload)
      : await adminCreatePackage(payload);
    setSubmitting(false);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess(form.id ? "Package updated." : "Package created.");
    resetForm();
    await load();
  };

  const handleDelete = async (pkg: PackageBundle) => {
    if (!confirm(`Delete package "${pkg.name}"?`)) return;
    const r = await adminDeletePackage(pkg.id);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess(`Deleted ${pkg.name}.`);
    await load();
  };

  const handleDuplicate = async (pkg: PackageBundle) => {
    const r = await adminDuplicatePackage(pkg.id);
    if (r.error) {
      setError(r.error);
      return;
    }
    setSuccess(`Duplicated ${pkg.name}.`);
    await load();
  };

  // ---- Drag & drop requirements.txt ----
  const handleFiles = async (files: FileList) => {
    if (files.length === 0) return;
    const file = files[0];
    if (!/\.txt$/i.test(file.name) && file.type !== "text/plain") {
      setError("Drop a plain-text requirements file (.txt).");
      return;
    }
    const text = await file.text();
    const parsed = parseRequirementsTxt(text);
    if (parsed.length === 0) {
      setError(`${file.name} had no parseable requirements.`);
      return;
    }
    const baseName = file.name.replace(/\.txt$/i, "");
    setForm({
      id: null,
      name: form.name.trim() || baseName,
      description:
        form.description ||
        `Imported from ${file.name} (${parsed.length} packages)`,
      requirements: parsed,
      newReqName: "",
      newReqVersion: "",
    });
    setSuccess(`Loaded ${parsed.length} packages from ${file.name}. Review and Save.`);
    setError(null);
    setTimeout(() => {
      formRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 50);
  };

  return (
    <div
      className="space-y-4 relative"
      onDragEnter={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragOver={(e) => {
        e.preventDefault();
        setDragActive(true);
      }}
      onDragLeave={(e) => {
        // Only clear when leaving the outer container, not a child.
        if (e.currentTarget === e.target) setDragActive(false);
      }}
      onDrop={async (e) => {
        e.preventDefault();
        setDragActive(false);
        if (e.dataTransfer.files?.length) {
          await handleFiles(e.dataTransfer.files);
        }
      }}
    >
      {dragActive && (
        <div className="pointer-events-none absolute inset-0 z-30 rounded-md border-2 border-dashed border-primary bg-primary/5 flex items-center justify-center">
          <div className="flex items-center gap-2 text-primary font-medium">
            <FileUp className="h-5 w-5" />
            Drop requirements.txt to import
          </div>
        </div>
      )}

      <div className="flex items-center justify-between">
        <h3 className="text-lg font-semibold flex items-center gap-2">
          <Package className="h-4 w-4" /> Package bundles
        </h3>
        <div className="text-xs text-muted-foreground flex items-center gap-2">
          <Upload className="h-3.5 w-3.5" />
          Drag a <code className="font-mono">requirements.txt</code> anywhere on
          this page to import
        </div>
      </div>

      {error && (
        <Alert variant="destructive">
          <AlertDescription>{error}</AlertDescription>
        </Alert>
      )}
      {success && (
        <Alert>
          <AlertDescription>{success}</AlertDescription>
        </Alert>
      )}

      {/* Create / Edit card */}
      <Card ref={formRef}>
        <CardHeader className="pb-2">
          <CardTitle className="text-sm flex items-center gap-2">
            <Plus className="h-4 w-4" />
            {form.id ? `Edit package: ${form.name}` : "Create package"}
            {form.id && (
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto"
                onClick={resetForm}
              >
                Cancel edit
              </Button>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            <div className="space-y-1">
              <Label htmlFor="pkg-name">Name</Label>
              <Input
                id="pkg-name"
                placeholder="data-science-core"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
              />
            </div>
            <div className="space-y-1">
              <Label htmlFor="pkg-desc">Description</Label>
              <Input
                id="pkg-desc"
                placeholder="Optional"
                value={form.description}
                onChange={(e) =>
                  setForm({ ...form, description: e.target.value })
                }
              />
            </div>
          </div>

          {/* Add-library row */}
          <div className="space-y-1">
            <Label>Add a library</Label>
            <div className="flex flex-wrap items-end gap-2">
              <div className="flex-1 min-w-[200px] space-y-1">
                <Label
                  htmlFor="req-name"
                  className="text-xs text-muted-foreground"
                >
                  Package name (PyPI)
                </Label>
                <Input
                  id="req-name"
                  placeholder="pandas"
                  value={form.newReqName}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      newReqName: e.target.value,
                      newReqVersion: "",
                    })
                  }
                  onKeyDown={(e) => {
                    if (e.key === "Enter") {
                      e.preventDefault();
                      addRequirement();
                    }
                  }}
                />
              </div>
              <div className="w-[220px] space-y-1">
                <Label className="text-xs text-muted-foreground">Version</Label>
                <Select
                  value={form.newReqVersion || "__any__"}
                  onValueChange={(v) =>
                    setForm({
                      ...form,
                      newReqVersion: v === "__any__" ? "" : v,
                    })
                  }
                  disabled={pypiVersions.length === 0 && !pypiLoading}
                >
                  <SelectTrigger>
                    <SelectValue
                      placeholder={
                        pypiLoading
                          ? "Looking up…"
                          : form.newReqName.trim()
                          ? "No versions found"
                          : "Pick a version"
                      }
                    />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="__any__">Any (no pin)</SelectItem>
                    {pypiVersions.slice(0, 200).map((v) => (
                      <SelectItem key={v} value={v}>
                        {v}
                        {pypiLatest === v ? "  (latest)" : ""}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
              <Button
                size="sm"
                onClick={addRequirement}
                disabled={!form.newReqName.trim()}
              >
                <Plus className="h-3.5 w-3.5 mr-1" /> Add
              </Button>
              {pypiLoading && (
                <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
              )}
            </div>
          </div>

          {/* Current requirements */}
          {form.requirements.length > 0 && (
            <div className="space-y-1">
              <Label className="text-xs text-muted-foreground">
                {form.requirements.length} librar
                {form.requirements.length === 1 ? "y" : "ies"} in this package
              </Label>
              <div className="border rounded-md divide-y max-h-80 overflow-y-auto">
                {form.requirements.map((r) => {
                  const info = pypiCache[r.name.toLowerCase()];
                  const hasVersions = info && info.versions.length > 0;
                  return (
                    <div
                      key={r.name}
                      className="flex items-center gap-2 px-3 py-1.5 text-sm"
                    >
                      <span className="font-mono flex-1 truncate">
                        {r.name}
                      </span>
                      <div className="w-[200px] shrink-0">
                        <Select
                          value={r.version || "__any__"}
                          onValueChange={(v) =>
                            changeRequirementVersion(
                              r.name,
                              v === "__any__" ? null : v,
                            )
                          }
                          onOpenChange={(open) => {
                            if (open) void ensurePypiInfo(r.name);
                          }}
                        >
                          <SelectTrigger className="h-8 text-xs">
                            <SelectValue
                              placeholder={
                                info?.loading
                                  ? "Loading versions…"
                                  : info?.error
                                  ? "PyPI lookup failed"
                                  : "Pick a version"
                              }
                            />
                          </SelectTrigger>
                          <SelectContent>
                            <SelectItem value="__any__">
                              Any (no pin)
                            </SelectItem>
                            {/* If the current pinned version isn't in the
                                PyPI list (e.g. yanked), still show it so the
                                user doesn't lose it. */}
                            {r.version &&
                              (!info ||
                                !info.versions.includes(r.version)) && (
                                <SelectItem value={r.version}>
                                  {r.version} (current)
                                </SelectItem>
                              )}
                            {hasVersions &&
                              info!.versions.slice(0, 200).map((v) => (
                                <SelectItem key={v} value={v}>
                                  {v}
                                  {info!.latest === v ? "  (latest)" : ""}
                                </SelectItem>
                              ))}
                          </SelectContent>
                        </Select>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        onClick={() => removeRequirement(r.name)}
                        aria-label={`Remove ${r.name}`}
                      >
                        <X className="h-3.5 w-3.5" />
                      </Button>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div className="flex items-center gap-2">
            <Button
              onClick={handleSubmit}
              disabled={
                submitting ||
                !form.name.trim() ||
                form.requirements.length === 0
              }
            >
              {submitting && (
                <Loader2 className="h-3.5 w-3.5 mr-1 animate-spin" />
              )}
              {form.id ? "Save changes" : "Create package"}
            </Button>
            {(form.name || form.requirements.length > 0) && (
              <Button variant="ghost" onClick={resetForm}>
                Clear
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Existing packages */}
      {loading ? (
        <div className="text-muted-foreground text-sm">Loading…</div>
      ) : packages.length === 0 ? (
        <div className="text-center py-12 border-2 border-dashed rounded-lg text-muted-foreground text-sm">
          No packages yet. Create one above or drop a{" "}
          <code className="font-mono">requirements.txt</code> file anywhere on
          this page.
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-3">
          {packages.map((pkg) => {
            const isOpen = expanded.has(pkg.id);
            return (
              <Card key={pkg.id}>
                <CardHeader className="pb-2">
                  <div className="flex items-start gap-2">
                    <button
                      className="mt-0.5 text-muted-foreground hover:text-foreground"
                      onClick={() => toggleExpanded(pkg.id)}
                      aria-label={isOpen ? "Collapse" : "Expand"}
                    >
                      {isOpen ? (
                        <ChevronDown className="h-4 w-4" />
                      ) : (
                        <ChevronRight className="h-4 w-4" />
                      )}
                    </button>
                    <div className="flex-1 min-w-0">
                      <CardTitle className="text-sm truncate">
                        {pkg.name}
                      </CardTitle>
                      {pkg.description && (
                        <p className="text-xs text-muted-foreground line-clamp-2 mt-0.5">
                          {pkg.description}
                        </p>
                      )}
                    </div>
                    <Badge variant="secondary" className="text-xs shrink-0">
                      {pkg.requirements.length}{" "}
                      {pkg.requirements.length === 1 ? "lib" : "libs"}
                    </Badge>
                  </div>
                </CardHeader>
                <CardContent className="space-y-2 text-xs pt-0">
                  {isOpen && (
                    <div className="border rounded-md divide-y max-h-64 overflow-y-auto">
                      {pkg.requirements.length === 0 ? (
                        <div className="p-2 text-muted-foreground">
                          (no libraries)
                        </div>
                      ) : (
                        pkg.requirements.map((r) => (
                          <div
                            key={r.name}
                            className="flex items-center justify-between px-2 py-1 font-mono"
                          >
                            <span>{r.name}</span>
                            <span className="text-muted-foreground">
                              {r.version ?? "any"}
                            </span>
                          </div>
                        ))
                      )}
                    </div>
                  )}
                  <div className="flex gap-1 pt-1">
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => startEdit(pkg)}
                    >
                      <Pencil className="h-3.5 w-3.5 mr-1" /> Edit
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      onClick={() => handleDuplicate(pkg)}
                    >
                      <Copy className="h-3.5 w-3.5 mr-1" /> Duplicate
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className="text-red-600 ml-auto"
                      onClick={() => handleDelete(pkg)}
                    >
                      <Trash2 className="h-3.5 w-3.5 mr-1" /> Delete
                    </Button>
                  </div>
                </CardContent>
              </Card>
            );
          })}
        </div>
      )}
    </div>
  );
}
