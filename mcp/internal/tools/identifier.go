package tools

import "regexp"

// identifierPattern is Catalyst's naming rule for catalogs, namespaces,
// tables and views: lower case, starting with a letter, then letters, digits
// and underscores. It is stricter than Iceberg itself, so a valid name can
// never smuggle a quote, dot or separator into a URL or SQL. Every name in
// the live lake matched it on 2026-10-18 (2,333 tables).
var identifierPattern = regexp.MustCompile(`^[a-z][a-z0-9_]*$`)

// maxIdentifierLen bounds one identifier part.
const maxIdentifierLen = 255

// validIdentifier reports whether s is one valid identifier part.
func validIdentifier(s string) bool {
	return len(s) <= maxIdentifierLen && identifierPattern.MatchString(s)
}

// checkIdentifiers returns -32602 naming the first invalid argument.
func checkIdentifiers(args ...[2]string) error {
	for _, a := range args {
		if !validIdentifier(a[1]) {
			return invalidParams(a[0] + " is not a valid identifier (lower case letters, digits and underscores, starting with a letter)")
		}
	}
	return nil
}

// splitNamespace splits "catalog.namespace" into two validated parts.
func splitNamespace(argument, qualified string) (string, string, error) {
	for i := 0; i < len(qualified); i++ {
		if qualified[i] == '.' {
			catalog, namespace := qualified[:i], qualified[i+1:]
			if err := checkIdentifiers([2]string{argument, catalog}, [2]string{argument, namespace}); err != nil {
				return "", "", err
			}
			return catalog, namespace, nil
		}
	}
	return "", "", invalidParams(argument + " is not a valid identifier: expected catalog.namespace")
}
