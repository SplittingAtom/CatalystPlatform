package sqlguard

import (
	"errors"
	"strings"
	"unicode/utf8"
)

// kind classifies a token.
type kind int

const (
	kindWord      kind = iota + 1 // keyword or unquoted identifier
	kindQuoted                    // "quoted identifier"
	kindString                    // 'literal', E'literal', X'..'
	kindNumber                    // digits
	kindSemicolon                 // ;
	kindComment                   // -- line or /* block */
	kindPunct                     // any other single rune
)

type token struct {
	kind kind
	text string // upper-cased for words; raw otherwise
}

// errUnscannable marks input the scanner refuses to interpret: unterminated
// literals or comments, '$', '`'. The classifier treats it as a violation.
var errUnscannable = errors.New("unscannable SQL")

// scan tokenizes sql conservatively; wherever its reading could differ from
// DuckDB's lexer it refuses the input instead (CAT-221 adversarial review):
//
//   - a line comment ends at the first CR or LF, as in DuckDB;
//   - a block comment containing another "/*" is refused (DuckDB nests them;
//     guessing the nesting wrong let a quote hide "; DROP …");
//   - a backslash inside any literal is refused (E'…' escapes depend on how
//     the preceding word is split);
//   - any non-ASCII rune outside literals and quoted identifiers is refused
//     (DuckDB lexes every non-ASCII byte as an identifier character);
//   - only space, tab, CR and LF are whitespace; other ASCII controls
//     anywhere, '$', '`' and invalid UTF-8 are refused.
func scan(sql string) ([]token, error) {
	if strings.ContainsFunc(sql, isRefusedControl) {
		return nil, errUnscannable
	}
	var out []token
	for i := 0; i < len(sql); {
		r, size := utf8.DecodeRuneInString(sql[i:])
		switch {
		case r == utf8.RuneError && size == 1:
			return nil, errUnscannable
		case r == ' ' || r == '\t' || r == '\n' || r == '\r':
			i += size
		case strings.HasPrefix(sql[i:], "--"):
			end := strings.IndexAny(sql[i:], "\r\n")
			if end < 0 {
				end = len(sql) - i
			}
			out = append(out, token{kind: kindComment, text: sql[i : i+end]})
			i += end
		case strings.HasPrefix(sql[i:], "/*"):
			n, err := blockCommentEnd(sql[i:])
			if err != nil {
				return nil, err
			}
			out = append(out, token{kind: kindComment, text: sql[i : i+n]})
			i += n
		case r == '\'':
			n, err := literalEnd(sql[i:])
			if err != nil {
				return nil, err
			}
			out = append(out, token{kind: kindString, text: sql[i : i+n]})
			i += n
		case r == '"':
			n, err := quotedEnd(sql[i:])
			if err != nil {
				return nil, err
			}
			out = append(out, token{kind: kindQuoted, text: sql[i : i+n]})
			i += n
		case r == ';':
			out = append(out, token{kind: kindSemicolon, text: ";"})
			i++
		case r == '$' || r == '`' || r >= utf8.RuneSelf:
			return nil, errUnscannable
		case isWordStart(r):
			n := wordEnd(sql[i:])
			out = append(out, token{kind: kindWord, text: strings.ToUpper(sql[i : i+n])})
			i += n
		case r >= '0' && r <= '9':
			n := 0
			for n < len(sql[i:]) && sql[i+n] >= '0' && sql[i+n] <= '9' {
				n++
			}
			out = append(out, token{kind: kindNumber, text: sql[i : i+n]})
			i += n
		default:
			out = append(out, token{kind: kindPunct, text: string(r)})
			i += size
		}
	}
	return out, nil
}

// literalEnd returns the length of the '…' literal at the start of s (” is an
// escaped quote). A backslash anywhere inside refuses the input.
func literalEnd(s string) (int, error) {
	for i := 1; i < len(s); i++ {
		switch s[i] {
		case '\\':
			return 0, errUnscannable
		case '\'':
			if i+1 < len(s) && s[i+1] == '\'' {
				i++
				continue
			}
			return i + 1, nil
		}
	}
	return 0, errUnscannable
}

// blockCommentEnd returns the length of the /* … */ comment at the start of
// s, reading left to right after the opener as a lexer does (so "/*/*" is two
// openers, never a "*/"). A nested "/*" refuses the input.
func blockCommentEnd(s string) (int, error) {
	for j := 2; j+1 < len(s); j++ {
		switch s[j : j+2] {
		case "/*":
			return 0, errUnscannable
		case "*/":
			return j + 2, nil
		}
	}
	return 0, errUnscannable
}

// isRefusedControl reports ASCII control characters other than tab, LF and
// CR (NUL, VT, FF, …), whose handling differs between lexers.
func isRefusedControl(r rune) bool {
	return (r < 0x20 && r != '\t' && r != '\n' && r != '\r') || r == 0x7f
}

// quotedEnd returns the length of the "…" identifier at the start of s ("" escapes).
func quotedEnd(s string) (int, error) {
	for i := 1; i < len(s); i++ {
		if s[i] == '"' {
			if i+1 < len(s) && s[i+1] == '"' {
				i++
				continue
			}
			return i + 1, nil
		}
	}
	return 0, errUnscannable
}

// Words are ASCII only; non-ASCII outside literals is refused before this.
func isWordStart(r rune) bool { return r == '_' || (r|0x20 >= 'a' && r|0x20 <= 'z') }

func wordEnd(s string) int {
	n := 0
	for n < len(s) && (isWordStart(rune(s[n])) || (s[n] >= '0' && s[n] <= '9')) {
		n++
	}
	return n
}
