"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Folder, FileText, ChevronRight, GitBranch, ArrowLeft, X, FilePlus, Pencil } from "lucide-react";
import { getBranches, getFile, getTree, type Branch, type TreeEntry } from "@/lib/api";
import { FileEditor } from "@/components/file-editor";

interface Node { name: string; path: string; type: "dir" | "file"; }

/** Build the immediate children of `dir` from the flat recursive tree. */
function childrenOf(tree: TreeEntry[], dir: string): Node[] {
  const prefix = dir ? dir + "/" : "";
  const seen = new Map<string, Node>();
  for (const e of tree) {
    if (!e.path.startsWith(prefix)) continue;
    const rest = e.path.slice(prefix.length);
    if (!rest) continue;
    const slash = rest.indexOf("/");
    if (slash === -1) {
      seen.set(rest, { name: rest, path: e.path, type: e.type === "tree" ? "dir" : "file" });
    } else {
      const name = rest.slice(0, slash);
      if (!seen.has(name)) seen.set(name, { name, path: prefix + name, type: "dir" });
    }
  }
  return [...seen.values()].sort((a, b) =>
    a.type === b.type ? a.name.localeCompare(b.name) : a.type === "dir" ? -1 : 1);
}

function NotebookView({ text }: { text: string }) {
  const cells = useMemo(() => {
    try {
      const nb = JSON.parse(text);
      return (nb.cells || []).map((c: { cell_type: string; source: string[] | string }) => ({
        type: c.cell_type,
        src: Array.isArray(c.source) ? c.source.join("") : c.source,
      }));
    } catch { return null; }
  }, [text]);
  if (!cells) return <pre className="text-sm whitespace-pre-wrap">{text}</pre>;
  return (
    <div className="space-y-3">
      {cells.map((c: { type: string; src: string }, i: number) => (
        <div key={i} className="rounded border">
          <div className="text-[10px] uppercase tracking-wide text-muted-foreground px-2 py-0.5 border-b bg-muted/40">{c.type}</div>
          <pre className="text-sm whitespace-pre-wrap p-2 font-mono">{c.src}</pre>
        </div>
      ))}
    </div>
  );
}

export function FileBrowser({ owner, repo, onError }:
  { owner: string; repo: string; onError: (m: string) => void }) {
  const [branches, setBranches] = useState<Branch[]>([]);
  const [ref, setRef] = useState("main");
  const [tree, setTree] = useState<TreeEntry[] | null>(null);
  const [dir, setDir] = useState("");
  const [openFile, setOpenFile] = useState<{ path: string; content: string } | null>(null);
  const [editor, setEditor] = useState<{ path: string; content: string } | null>(null);

  useEffect(() => {
    getBranches(owner, repo).then((b) => {
      setBranches(b);
      if (b.length && !b.some((x) => x.name === "main")) setRef(b[0].name);
    }).catch(() => setBranches([]));
  }, [owner, repo]);

  const loadTree = useCallback(() => {
    setTree(null); setDir(""); setOpenFile(null);
    getTree(owner, repo, ref).then((t) => setTree(t.tree)).catch((e) => onError((e as Error).message));
  }, [owner, repo, ref, onError]);
  useEffect(loadTree, [loadTree]);

  const open = (n: Node) => {
    if (n.type === "dir") { setDir(n.path); setOpenFile(null); return; }
    getFile(owner, repo, n.path, ref)
      .then((f) => setOpenFile({ path: f.path, content: f.content }))
      .catch((e) => onError((e as Error).message));
  };

  const crumbs = dir ? dir.split("/") : [];
  const items = tree ? childrenOf(tree, dir) : [];

  return (
    <div className="glow-hover rounded-lg border bg-card p-4">
      <div className="flex items-center gap-2 mb-3">
        <h2 className="text-lg font-semibold flex items-center gap-2">
          <Folder className="h-5 w-5 text-primary" /> Files
        </h2>
        <div className="ml-auto flex items-center gap-2 text-sm">
          <button onClick={() => setEditor({ path: dir ? `${dir}/untitled.md` : "untitled.md", content: "" })}
            className="inline-flex items-center gap-1 rounded-md border px-2 py-1 hover:bg-secondary">
            <FilePlus className="h-4 w-4" /> New File
          </button>
          <GitBranch className="h-4 w-4 text-muted-foreground" />
          <select value={ref} onChange={(e) => setRef(e.target.value)}
            className="rounded-md border bg-background px-2 py-1 text-sm">
            {(branches.length ? branches.map((b) => b.name) : [ref]).map((n) => (
              <option key={n} value={n}>{n}</option>
            ))}
          </select>
        </div>
      </div>

      {/* breadcrumbs */}
      <div className="flex items-center gap-1 text-sm text-muted-foreground mb-2 flex-wrap">
        <button onClick={() => { setDir(""); setOpenFile(null); }} className="hover:text-foreground">{repo}</button>
        {crumbs.map((c, i) => (
          <span key={i} className="flex items-center gap-1">
            <ChevronRight className="h-3 w-3" />
            <button onClick={() => { setDir(crumbs.slice(0, i + 1).join("/")); setOpenFile(null); }}
              className="hover:text-foreground">{c}</button>
          </span>
        ))}
      </div>

      {openFile ? (
        <div>
          <div className="flex items-center gap-2 mb-2">
            <button onClick={() => setOpenFile(null)} className="inline-flex items-center gap-1 text-sm text-muted-foreground hover:text-foreground">
              <ArrowLeft className="h-4 w-4" /> back
            </button>
            <span className="text-sm font-mono">{openFile.path}</span>
            {!openFile.path.endsWith(".ipynb") && (
              <button onClick={() => setEditor({ path: openFile.path, content: openFile.content })}
                className="ml-auto inline-flex items-center gap-1 text-sm px-2 py-1 rounded hover:bg-secondary">
                <Pencil className="h-4 w-4" /> Edit
              </button>
            )}
            <button onClick={() => setOpenFile(null)} className="p-1 rounded hover:bg-secondary"><X className="h-4 w-4" /></button>
          </div>
          <div className="max-h-[28rem] overflow-auto">
            {openFile.path.endsWith(".ipynb")
              ? <NotebookView text={openFile.content} />
              : <pre className="text-sm whitespace-pre-wrap font-mono">{openFile.content}</pre>}
          </div>
        </div>
      ) : tree === null ? (
        <p className="text-sm text-muted-foreground">Loading…</p>
      ) : items.length === 0 ? (
        <p className="text-sm text-muted-foreground">Empty.</p>
      ) : (
        <ul className="text-sm">
          {items.map((n) => (
            <li key={n.path}>
              <button onClick={() => open(n)}
                className="w-full flex items-center gap-2 px-2 py-1.5 rounded hover:bg-secondary/50 text-left">
                {n.type === "dir"
                  ? <Folder className="h-4 w-4 text-primary" />
                  : <FileText className="h-4 w-4 text-muted-foreground" />}
                <span className={n.type === "dir" ? "font-medium" : "font-mono"}>{n.name}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {editor && (
        <FileEditor
          owner={owner} repo={repo} branch={ref}
          initialPath={editor.path} initialContent={editor.content}
          onClose={() => setEditor(null)}
          onSaved={(savedPath) => {
            setEditor(null);
            loadTree();
            // reopen the just-saved file to show the committed content
            getFile(owner, repo, savedPath, ref)
              .then((f) => setOpenFile({ path: f.path, content: f.content }))
              .catch(() => {});
          }}
        />
      )}
    </div>
  );
}
