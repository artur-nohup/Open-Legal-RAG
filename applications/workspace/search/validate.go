package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

func runValidate(workspaceDir string, args []string) error {
	var files []string

	if len(args) == 0 {
		// Validate all .md files in skills/ and memories/
		for _, dir := range []string{"skills", "memories"} {
			dirPath := filepath.Join(workspaceDir, dir)
			entries, err := os.ReadDir(dirPath)
			if err != nil {
				continue // Directory may not exist
			}
			for _, e := range entries {
				if !e.IsDir() && strings.HasSuffix(e.Name(), ".md") {
					files = append(files, filepath.Join(dir, e.Name()))
				}
			}
		}
	} else {
		files = args
	}

	if len(files) == 0 {
		fmt.Println("No files to validate.")
		return nil
	}

	okCount := 0
	errCount := 0

	for _, relPath := range files {
		absPath := relPath
		if !filepath.IsAbs(relPath) {
			absPath = filepath.Join(workspaceDir, relPath)
		}

		content, err := os.ReadFile(absPath)
		if err != nil {
			fmt.Printf("%s: ERROR - cannot read file: %v\n", relPath, err)
			errCount++
			continue
		}

		fm, body, found := ParseFrontmatter(string(content))

		var validationErrors []string

		if !found {
			validationErrors = append(validationErrors, "missing or malformed frontmatter")
		} else {
			// Check name matches filename slug
			expectedSlug := strings.TrimSuffix(filepath.Base(relPath), ".md")
			if fm.Name != expectedSlug {
				validationErrors = append(validationErrors,
					fmt.Sprintf("'name' is %q but expected %q (from filename)", fm.Name, expectedSlug))
			}

			// Check description present and non-empty
			if strings.TrimSpace(fm.Description) == "" {
				validationErrors = append(validationErrors, "missing 'description' field")
			}

			// For memories: warn if body > 500 chars
			if strings.HasPrefix(relPath, "memories") && len(body) > 500 {
				fmt.Printf("%s: WARNING - body exceeds 500 characters (%d chars)\n", relPath, len(body))
			}
		}

		if len(validationErrors) > 0 {
			fmt.Printf("%s: ERROR - %s\n", relPath, strings.Join(validationErrors, "; "))
			errCount++
			if found {
				injectValidationTag(fm, "error")
				if err := rewriteFile(absPath, fm, body); err != nil {
					fmt.Printf("%s: WARNING - cannot write validation tag: %v\n", relPath, err)
				}
			}
		} else {
			tagCount := len(fm.Tags)
			// Don't count the validation tag itself
			for _, t := range fm.Tags {
				if strings.HasPrefix(t, "validation:") {
					tagCount--
				}
			}
			fmt.Printf("%s: OK (%d tags)\n", relPath, tagCount)
			okCount++
			injectValidationTag(fm, "success")
			if err := rewriteFile(absPath, fm, body); err != nil {
				fmt.Printf("%s: WARNING - cannot write validation tag: %v\n", relPath, err)
			}
		}
	}

	total := okCount + errCount
	fmt.Printf("  %d files validated: %d OK, %d error\n", total, okCount, errCount)

	if errCount > 0 {
		return fmt.Errorf("%d validation errors", errCount)
	}
	return nil
}

// injectValidationTag sets the validation:* tag, removing any previous validation tag.
func injectValidationTag(fm *Frontmatter, status string) {
	var filtered []string
	for _, t := range fm.Tags {
		if !strings.HasPrefix(t, "validation:") {
			filtered = append(filtered, t)
		}
	}
	filtered = append(filtered, "validation:"+status)
	fm.Tags = filtered
}

// rewriteFile writes the frontmatter and body back to the file.
func rewriteFile(path string, fm *Frontmatter, body string) error {
	content := RenderFrontmatter(fm, body)
	return os.WriteFile(path, []byte(content), 0644)
}
