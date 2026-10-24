package foundrytools

import (
	"regexp"
	"strings"
)

// The portal's Project naming rule, reproduced exactly from the BFF
// (services/workspaces/app/routes/instances.py): the Project page lists a
// Runtime only when its name starts with _project_tag(owner, repo)
// (instances.py:90-94), and its own provision route names Runtimes
// f"{_project_tag(owner, repo)}--{label}" (instances.py:200-201).
var (
	// tagSeparators is _project_tag's re.sub(r"[^a-z0-9]+", "-", …).
	tagSeparators = regexp.MustCompile(`[^a-z0-9]+`)
	// labelSeparators is the label rule's re.sub(r"[^a-z0-9-]+", "-", …).
	labelSeparators = regexp.MustCompile(`[^a-z0-9-]+`)
)

// defaultRuntimeLabel is the BFF's fallback label.
const defaultRuntimeLabel = "dev"

// projectTag is _project_tag: "<owner>--<repo>" lower-cased, every run of
// characters other than a-z and 0-9 collapsed to one "-", trimmed of "-".
func projectTag(owner, repo string) string {
	return strings.Trim(tagSeparators.ReplaceAllString(strings.ToLower(owner+"--"+repo), "-"), "-")
}

// runtimeLabel is the BFF's label rule: lower-cased, every run of characters
// other than a-z, 0-9 and "-" collapsed to one "-", trimmed of "-", or "dev"
// when nothing is left.
func runtimeLabel(label string) string {
	if s := strings.Trim(labelSeparators.ReplaceAllString(strings.ToLower(label), "-"), "-"); s != "" {
		return s
	}
	return defaultRuntimeLabel
}

// projectRuntimeName is the name the portal gives a Project's Runtime.
func projectRuntimeName(owner, repo, label string) string {
	return projectTag(owner, repo) + "--" + runtimeLabel(label)
}

// projectCloneURL is the Project repository's clone URL, as the BFF builds
// it (instances.py:202) on a configurable Forgejo base.
func projectCloneURL(gitBase, owner, repo string) string {
	return strings.TrimRight(gitBase, "/") + "/" + owner + "/" + repo + ".git"
}
