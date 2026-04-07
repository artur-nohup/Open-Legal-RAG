package main

import (
	"strings"

	"gopkg.in/yaml.v3"
)

// Frontmatter represents the YAML frontmatter of a skill or memory file.
type Frontmatter struct {
	Name        string   `yaml:"name"`
	Description string   `yaml:"description"`
	Tags        []string `yaml:"tags"`
}

// ParseFrontmatter extracts YAML frontmatter from markdown content.
// Returns the parsed frontmatter, the body (without frontmatter), and whether frontmatter was found.
func ParseFrontmatter(content string) (*Frontmatter, string, bool) {
	trimmed := strings.TrimLeft(content, "\n\r")
	if !strings.HasPrefix(trimmed, "---") {
		return nil, content, false
	}

	// Find the closing ---
	rest := trimmed[3:]
	// Skip the newline after opening ---
	if len(rest) > 0 && rest[0] == '\n' {
		rest = rest[1:]
	} else if len(rest) > 1 && rest[0] == '\r' && rest[1] == '\n' {
		rest = rest[2:]
	}

	closeIdx := strings.Index(rest, "\n---")
	if closeIdx < 0 {
		return nil, content, false
	}

	yamlBlock := rest[:closeIdx]
	body := rest[closeIdx+4:] // skip \n---
	// Strip leading newline from body
	if len(body) > 0 && body[0] == '\n' {
		body = body[1:]
	} else if len(body) > 1 && body[0] == '\r' && body[1] == '\n' {
		body = body[2:]
	}

	var fm Frontmatter
	if err := yaml.Unmarshal([]byte(yamlBlock), &fm); err != nil {
		return nil, content, false
	}

	return &fm, body, true
}

// RenderFrontmatter produces a complete markdown file with YAML frontmatter and body.
func RenderFrontmatter(fm *Frontmatter, body string) string {
	data, err := yaml.Marshal(fm)
	if err != nil {
		return body
	}
	var b strings.Builder
	b.WriteString("---\n")
	b.Write(data)
	b.WriteString("---\n")
	if body != "" {
		b.WriteString(body)
	}
	// Ensure trailing newline (POSIX convention)
	s := b.String()
	if len(s) > 0 && s[len(s)-1] != '\n' {
		s += "\n"
	}
	return s
}
