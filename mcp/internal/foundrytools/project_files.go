// write_project_files: POST /foundry/workspaces/{ref}/projects/{project}/files.
package foundrytools

import (
	"context"
	"encoding/base64"
	"errors"
	"fmt"
	"strings"
	"unicode/utf8"

	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/SplittingAtom/CatalystPlatform/mcp/internal/proxy"
)

const routeProjectFiles = "/foundry/workspaces/{ref}/projects/{project}/files"

const (
	maxFiles            = 100
	maxFilePathRunes    = 1024
	maxCommitMsgRunes   = 500
	maxBranchRunes      = 200
	maxFilesTotalBytes  = 4 << 20
	defaultBranch       = "main"
	encodingUTF8        = "utf-8"
	encodingBase64      = "base64"
	operationWrite      = "write"
	operationDelete     = "delete"
	maxWrittenFileEntry = maxFiles
)

type fileChange struct {
	Path      string `json:"path" jsonschema:"repository-relative path: 1-1024 characters, no leading '/', no backslash, no . or .. segment"`
	Content   string `json:"content,omitempty" jsonschema:"the file's content (omit for a delete)"`
	Encoding  string `json:"encoding,omitempty" jsonschema:"how content is encoded: utf-8 (default) or base64"`
	Operation string `json:"operation,omitempty" jsonschema:"write (default; creates or replaces) or delete"`
}

type writeProjectFilesArgs struct {
	WorkspaceRef string       `json:"workspace_ref" jsonschema:"the Foundry workspace slug (its Forgejo organization), lower case"`
	ProjectRef   string       `json:"project_ref" jsonschema:"the project: the repository name within workspace_ref"`
	Files        []fileChange `json:"files" jsonschema:"1-100 file changes committed together; decoded total at most 4 MiB"`
	Message      string       `json:"message,omitempty" jsonschema:"commit message, at most 500 characters"`
	Branch       string       `json:"branch,omitempty" jsonschema:"branch to commit to (default main), 1-200 characters"`
}

type uploadFile struct {
	Path      string  `json:"path"`
	Content   *string `json:"content,omitempty"`
	Encoding  string  `json:"encoding"`
	Operation string  `json:"operation"`
}

type writeProjectFilesBody struct {
	Files   []uploadFile `json:"files"`
	Message string       `json:"message,omitempty"`
	Branch  string       `json:"branch"`
}

// WrittenFile is one file's outcome.
type WrittenFile struct {
	Path      string `json:"path"`
	Operation string `json:"operation" jsonschema:"created, updated or deleted"`
}

// WriteProjectFilesOutput is write_project_files' structuredContent.
type WriteProjectFilesOutput struct {
	WorkspaceRef string        `json:"workspace_ref"`
	ProjectRef   string        `json:"project_ref"`
	Branch       string        `json:"branch"`
	CommitSHA    string        `json:"commit_sha"`
	Files        []WrittenFile `json:"files"`
}

func registerWriteProjectFiles(r *registrar, d Deps) {
	addTyped(r, toolSpec{name: "write_project_files", description: descWriteProjectFiles, annotations: mutation(true),
		enums: map[string][]string{
			"files[].encoding":  {encodingUTF8, encodingBase64},
			"files[].operation": {operationWrite, operationDelete},
		}},
		func(ctx context.Context, req *mcp.CallToolRequest, in writeProjectFilesArgs) (*mcp.CallToolResult, WriteProjectFilesOutput, error) {
			body, err := buildFilesBody(in)
			if err != nil {
				return nil, WriteProjectFilesOutput{}, err
			}
			p, err := projectFilesPath(in.WorkspaceRef, in.ProjectRef)
			if err != nil {
				return nil, WriteProjectFilesOutput{}, err
			}
			obj, err := postJSON(ctx, req, d, p, routeProjectFiles, body)
			if err != nil {
				return nil, WriteProjectFilesOutput{}, err
			}
			out := WriteProjectFilesOutput{WorkspaceRef: in.WorkspaceRef, ProjectRef: in.ProjectRef,
				Branch: text(obj, "branch", maxBranchRunes), CommitSHA: text(obj, "commit_sha", 64), Files: []WrittenFile{}}
			rows, _ := obj["files"].([]any)
			for _, row := range rows {
				m, _ := row.(map[string]any)
				if m == nil || len(out.Files) >= maxWrittenFileEntry {
					continue
				}
				out.Files = append(out.Files, WrittenFile{Path: text(m, "path", maxFilePathRunes), Operation: text(m, "operation", 20)})
			}
			sha := out.CommitSHA
			if len(sha) > 8 {
				sha = sha[:8]
			}
			summary := fmt.Sprintf("Committed %d file(s) to %s/%s@%s (%s).",
				len(out.Files), in.WorkspaceRef, in.ProjectRef, out.Branch, sha)
			return textResult(summary, out), out, nil
		})
}

// projectFilesPath is /foundry/workspaces/{ref}/projects/{project}/files.
func projectFilesPath(workspaceRef, project string) (string, error) {
	p, err := proxy.Path("foundry", "workspaces", workspaceRef, "projects", project, "files")
	if errors.Is(err, proxy.ErrBadSegment) {
		return "", invalidParams("workspace_ref or project_ref contains characters that are not allowed in an identifier")
	}
	return p, err
}

func buildFilesBody(in writeProjectFilesArgs) (writeProjectFilesBody, error) {
	if err := checkWorkspaceRef(in.WorkspaceRef); err != nil {
		return writeProjectFilesBody{}, err
	}
	if err := checkRepoRef(in.ProjectRef); err != nil {
		return writeProjectFilesBody{}, err
	}
	if n := len(in.Files); n < 1 || n > maxFiles {
		return writeProjectFilesBody{}, invalidParams("files must have 1-100 entries")
	}
	if utf8.RuneCountInString(in.Message) > maxCommitMsgRunes {
		return writeProjectFilesBody{}, invalidParams("message must be at most 500 characters")
	}
	branch := in.Branch
	if branch == "" {
		branch = defaultBranch
	}
	if utf8.RuneCountInString(branch) > maxBranchRunes {
		return writeProjectFilesBody{}, invalidParams("branch must be 1-200 characters")
	}
	files := make([]uploadFile, 0, len(in.Files))
	seen := map[string]bool{}
	total := 0
	for i, fc := range in.Files {
		uf, size, err := buildFile(i, fc)
		if err != nil {
			return writeProjectFilesBody{}, err
		}
		if seen[fc.Path] {
			return writeProjectFilesBody{}, invalidParams(fmt.Sprintf("files[%d].path %q is listed more than once", i, fc.Path))
		}
		seen[fc.Path] = true
		if total += size; total > maxFilesTotalBytes {
			return writeProjectFilesBody{}, invalidParams("the files' decoded content exceeds 4 MiB in total")
		}
		files = append(files, uf)
	}
	return writeProjectFilesBody{Files: files, Message: in.Message, Branch: branch}, nil
}

func buildFile(i int, fc fileChange) (uploadFile, int, error) {
	if err := checkFilePath(fc.Path); err != nil {
		return uploadFile{}, 0, invalidParams(fmt.Sprintf("files[%d].path: %s", i, err))
	}
	enc, op := fc.Encoding, fc.Operation
	if enc == "" {
		enc = encodingUTF8
	}
	if op == "" {
		op = operationWrite
	}
	if enc != encodingUTF8 && enc != encodingBase64 {
		return uploadFile{}, 0, invalidParams(fmt.Sprintf("files[%d].encoding must be utf-8 or base64", i))
	}
	if op != operationWrite && op != operationDelete {
		return uploadFile{}, 0, invalidParams(fmt.Sprintf("files[%d].operation must be write or delete", i))
	}
	uf := uploadFile{Path: fc.Path, Encoding: enc, Operation: op}
	if op == operationDelete {
		if fc.Content != "" {
			return uploadFile{}, 0, invalidParams(fmt.Sprintf("files[%d]: a delete must not carry content", i))
		}
		return uf, 0, nil
	}
	size := len(fc.Content)
	if enc == encodingBase64 {
		// Whitespace inside base64 is accepted upstream (compute strips it).
		raw, err := base64.StdEncoding.DecodeString(strings.Join(strings.Fields(fc.Content), ""))
		if err != nil {
			return uploadFile{}, 0, invalidParams(fmt.Sprintf("files[%d].content is not valid base64", i))
		}
		size = len(raw)
	}
	content := fc.Content
	uf.Content = &content
	return uf, size, nil
}

func checkFilePath(p string) error {
	if n := utf8.RuneCountInString(p); n < 1 || n > maxFilePathRunes {
		return errors.New("must be 1-1024 characters")
	}
	if strings.HasPrefix(p, "/") || strings.Contains(p, `\`) {
		return errors.New("must be relative, with no backslash")
	}
	for _, r := range p {
		if r < 0x20 || r == 0x7f { // the same control set compute refuses
			return errors.New("must not contain control characters")
		}
	}
	for _, seg := range strings.Split(p, "/") {
		if seg == "" || seg == "." || seg == ".." {
			return errors.New("must not contain an empty, . or .. segment")
		}
	}
	return nil
}
