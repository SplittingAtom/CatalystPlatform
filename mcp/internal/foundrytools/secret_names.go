// Secrets an application reads by name (CAT-327). Only names pass through
// this server: another product, such as Isotope, writes the Secret, and
// neither the agent nor this server ever sees its content.
package foundrytools

import "regexp"

const (
	maxSecretNames     = 10
	maxSecretNameBytes = 253
)

var (
	secretNamePattern = regexp.MustCompile(`^[a-z0-9]([-a-z0-9]*[a-z0-9])?(\.[a-z0-9]([-a-z0-9]*[a-z0-9])?)*$`)
	namespacePattern  = regexp.MustCompile(`^[a-z0-9]([-a-z0-9]{0,61}[a-z0-9])?$`)
)

func validSecretName(s string) bool {
	return len(s) <= maxSecretNameBytes && secretNamePattern.MatchString(s)
}

// checkSecretNames refuses what is not a name, without repeating it: someone
// may have pasted a password. Which names are off limits is compute's rule.
func checkSecretNames(values []string) error {
	if len(values) > maxSecretNames {
		return invalidParams("secret_names takes at most 10 names")
	}
	for _, v := range values {
		if !validSecretName(v) {
			return invalidParams("secret_names takes the names of Secrets (lower case letters, digits, '-' and '.'), never a password or a connection string")
		}
	}
	return nil
}

// secretNames projects upstream's list, dropping what is not a name.
func secretNames(v any) []string {
	items, _ := v.([]any)
	var out []string
	for _, item := range items {
		if s, ok := item.(string); ok && validSecretName(s) && len(out) < maxSecretNames {
			out = append(out, s)
		}
	}
	return out
}
