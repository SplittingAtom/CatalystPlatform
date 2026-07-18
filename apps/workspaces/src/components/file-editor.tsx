"use client";

import { useState } from "react";
import { Save, X, Eye, Pencil } from "lucide-react";
import { writeFile } from "@/lib/api";

/** Minimal markdown → HTML (headings, bold, italic, code, lists, links). */
function renderMarkdown(md: string): string {
  const esc = (s: string) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
  const lines = esc(md).split("\n");
  const out: string[] = [];
  let inList = false;
  for (const raw of lines) {
    const line = raw
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*]+)\*/g, "<em>$1</em>")
      .replace(/\[([^\]]+)\]\(([^)]+)\)/g, '<a href="$2" class="underline">$1</a>');
    const h = line.match(/^(#{1,6})\s+(.*)$/);
    const li = line.match(/^[-*]\s+(.*)$/);
    if (li) { if (!inList) { out.push("<ul>"); inList = true; } out.push(`<li>${li[1]}</li>`); continue; }
    if (inList) { out.push("</ul>"); inList = false; }
    if (h) out.push(`<h${h[1].length}>${h[2]}</h${h[1].length}>`);
    else if (line.trim() === "") out.push("<br/>");
    else out.push(`<p>${line}</p>`);
  }
  if (inList) out.push("</ul>");
  return out.join("\n");
}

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

  const save = async () => {
    if (!path.trim()) { setError("File path is required"); return; }
    setSaving(true); setError(null);
    try {
      await writeFile(owner, repo, { path: path.trim(), content, message: message.trim(), branch });
      onSaved(path.trim());
    } catch (e) { setError((e as Error).message); } finally { setSaving(false); }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
      <div className="bg-card border rounded-lg w-full max-w-3xl max-h-[90vh] flex flex-col">
        <div className="flex items-center gap-2 p-3 border-b">
          <Pencil className="h-4 w-4 text-primary" />
          <input value={path} onChange={(e) => setPath(e.target.value)} placeholder="path/to/file.md"
            className="flex-1 rounded-md border bg-background px-2 py-1 text-sm font-mono" />
          {isMd && (
            <button onClick={() => setPreview((p) => !p)}
              className="inline-flex items-center gap-1 text-sm px-2 py-1 rounded hover:bg-secondary">
              {preview ? <Pencil className="h-4 w-4" /> : <Eye className="h-4 w-4" />}
              {preview ? "Edit" : "Preview"}
            </button>
          )}
          <button onClick={onClose} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
        </div>

        <div className="flex-1 overflow-auto p-3">
          {preview && isMd ? (
            <div className="prose prose-sm max-w-none text-sm [&_h1]:text-xl [&_h1]:font-semibold [&_h2]:text-lg [&_h2]:font-semibold [&_code]:bg-muted [&_code]:px-1 [&_ul]:list-disc [&_ul]:pl-5"
              dangerouslySetInnerHTML={{ __html: renderMarkdown(content) }} />
          ) : (
            <textarea value={content} onChange={(e) => setContent(e.target.value)}
              spellCheck={false}
              className="w-full h-80 rounded-md border bg-background px-3 py-2 text-sm font-mono resize-y" />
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
      </div>
    </div>
  );
}
