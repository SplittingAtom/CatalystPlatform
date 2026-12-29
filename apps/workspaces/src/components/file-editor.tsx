"use client";

import { useState } from "react";
import { Save, X, Eye, Pencil } from "lucide-react";
import { DialogClose, DialogTitle, Modal, UNSAVED_CHANGES, CodeEditor } from "@catalyst/ui";
import { writeFile } from "@/lib/api";

import { renderMarkdown } from "@/lib/markdown";

export function FileEditor({ owner, repo, branch, initialPath, initialContent, onClose, onSaved }: {
  owner: string; repo: string; branch: string;
  initialPath: string; initialContent: string;
  onClose: () => void; onSaved: (path: string) => void;
}) {
  const [path, setPath] = useState(initialPath);
  const [content, setContent] = useState(initialContent);
  const [message, setMessage] = useState("");
  const [preview, setPreview] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const isMd = path.endsWith(".md") || path.endsWith(".markdown");

  const dirty = path !== initialPath || content !== initialContent || message !== "";

  const save = async () => {
    if (!path.trim()) { setError("File path is required"); return; }
    setSaving(true); setError(null);
    try {
      await writeFile(owner, repo, { path: path.trim(), content, message: message.trim(), branch });
      onSaved(path.trim());
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  };

  return (
    <Modal onClose={onClose} guard={dirty ? UNSAVED_CHANGES : null} className="max-w-5xl flex flex-col" style={{ height: "85vh" }}>
      <div className="flex items-center gap-2 p-3 border-b">
        <Pencil className="h-4 w-4 text-primary" />
        <DialogTitle className="sr-only">Edit file</DialogTitle>
        <input aria-label="File path" value={path} onChange={(e) => setPath(e.target.value)} placeholder="path/to/file.md"
          className="flex-1 rounded-md border bg-background px-2 py-1 text-sm font-mono" />
        {isMd && (
          <button onClick={() => setPreview((p) => !p)}
            className="inline-flex items-center gap-1 text-sm px-2 py-1 rounded hover:bg-secondary">
            {preview ? <Pencil className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
            {preview ? "Edit" : "Preview"}
          </button>
        )}
        <DialogClose className="p-1 rounded hover:bg-secondary" aria-label="Close"><X className="h-4 w-4" /></DialogClose>
      </div>

      <div className="flex-1 min-h-0 overflow-auto p-3">
        {preview && isMd ? (
          <div className="prose prose-sm max-w-none text-sm [&_h1]:text-xl [&_h1]:font-semibold [&_h2]:text-lg [&_h2]:font-semibold [&_code]:bg-muted [&_code]:px-1 [&_ul]:list-disc [&_ul]:pl-5"
            dangerouslySetInnerHTML={{ __html: renderMarkdown(content) }} />
        ) : (
          <CodeEditor value={content} onChange={setContent} filename={path}
            height="calc(85vh - 8.5rem)" aria-label="File contents" />
        )}
      </div>

      {error && <p className="text-sm text-status-error px-3">{error}</p>}
      <div className="flex items-center gap-2 p-3 border-t">
        <input value={message} onChange={(e) => setMessage(e.target.value)}
          placeholder="Commit message (optional)"
          className="flex-1 rounded-md border bg-background px-2 py-1 text-sm" />
        <button onClick={save} disabled={saving}
          className="inline-flex items-center gap-1.5 rounded-md bg-primary text-primary-foreground px-3 py-1.5 text-sm font-medium hover:opacity-90 disabled:opacity-50">
          <Save className="h-4 w-4" /> {saving ? "Saving…" : "Commit"}
        </button>
      </div>
    </Modal>
  );
}
