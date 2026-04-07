package main

import (
	"database/sql"
	"encoding/binary"
	"fmt"
	"math"
	"os"
	"sort"
	"strings"

	_ "modernc.org/sqlite"
)

const (
	vectorWeight  = 0.7
	keywordWeight = 0.3
	maxResults    = 10
)

// SearchResult represents a single search hit.
type SearchResult struct {
	FilePath  string
	Line      int
	Text      string
	Score     float64
	MatchType string // "keyword", "vector", "hybrid"
}

func runQuery(dbPath, query string) error {
	db, err := sql.Open("sqlite", dbPath)
	if err != nil {
		return fmt.Errorf("cannot open database: %w", err)
	}
	defer db.Close()

	// BM25 keyword search via FTS5
	keywordResults, err := keywordSearch(db, query)
	if err != nil {
		return fmt.Errorf("keyword search failed: %w", err)
	}

	// Vector search (embed query, then cosine similarity)
	vectorResults, err := vectorSearch(db, query)
	if err != nil {
		// Fall back to keyword-only if embeddings fail
		fmt.Fprintln(os.Stderr, "Warning: vector search unavailable, using keyword-only")
		vectorResults = nil
	}

	// Fuse results
	results := fuseResults(keywordResults, vectorResults)

	if len(results) == 0 {
		fmt.Println("No results found.")
		return nil
	}

	// Print results
	for i, r := range results {
		if i >= maxResults {
			break
		}
		fmt.Printf("\n--- %s:%d (score: %.3f, %s) ---\n", r.FilePath, r.Line, r.Score, r.MatchType)
		// Show first ~300 chars of the chunk
		text := r.Text
		if len(text) > 300 {
			text = text[:297] + "..."
		}
		fmt.Println(text)
	}
	fmt.Printf("\n%d result(s) shown\n", min(len(results), maxResults))
	return nil
}

func keywordSearch(db *sql.DB, query string) ([]SearchResult, error) {
	// Use FTS5 MATCH with BM25 ranking
	rows, err := db.Query(`
		SELECT c.file_path, c.line_number, c.text, rank
		FROM chunks_fts
		JOIN chunks c ON chunks_fts.hash = c.hash
		WHERE chunks_fts MATCH ?
		ORDER BY rank
		LIMIT ?
	`, ftsEscapeQuery(query), maxResults*2)
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var results []SearchResult
	for rows.Next() {
		var r SearchResult
		var rank float64
		if err := rows.Scan(&r.FilePath, &r.Line, &r.Text, &rank); err != nil {
			return nil, err
		}
		// BM25 rank is negative (lower = better), normalize to 0-1
		r.Score = 1.0 / (1.0 + math.Abs(rank))
		r.MatchType = "keyword"
		results = append(results, r)
	}
	return results, nil
}

func vectorSearch(db *sql.DB, query string) ([]SearchResult, error) {
	// Embed the query
	queryEmb, err := embedSingle(query)
	if err != nil {
		return nil, err
	}

	// Load all embeddings and compute cosine similarity
	rows, err := db.Query("SELECT hash, file_path, line_number, text, embedding FROM chunks WHERE embedding IS NOT NULL")
	if err != nil {
		return nil, err
	}
	defer rows.Close()

	var results []SearchResult
	for rows.Next() {
		var hash, filePath, text string
		var line int
		var embBlob []byte
		if err := rows.Scan(&hash, &filePath, &line, &text, &embBlob); err != nil {
			return nil, err
		}
		if embBlob == nil {
			continue
		}

		docEmb := bytesToFloat32s(embBlob)
		score := cosineSimilarity(queryEmb, docEmb)

		results = append(results, SearchResult{
			FilePath:  filePath,
			Line:      line,
			Text:      text,
			Score:     score,
			MatchType: "vector",
		})
	}

	// Sort by score descending
	sort.Slice(results, func(i, j int) bool {
		return results[i].Score > results[j].Score
	})

	if len(results) > maxResults*2 {
		results = results[:maxResults*2]
	}
	return results, nil
}

func fuseResults(keyword, vector []SearchResult) []SearchResult {
	type fusedEntry struct {
		result SearchResult
		kScore float64
		vScore float64
	}

	byKey := make(map[string]*fusedEntry) // key = filepath:line

	for _, r := range keyword {
		key := fmt.Sprintf("%s:%d", r.FilePath, r.Line)
		byKey[key] = &fusedEntry{result: r, kScore: r.Score}
	}

	for _, r := range vector {
		key := fmt.Sprintf("%s:%d", r.FilePath, r.Line)
		if entry, exists := byKey[key]; exists {
			entry.vScore = r.Score
			entry.result.MatchType = "hybrid"
		} else {
			byKey[key] = &fusedEntry{result: r, vScore: r.Score}
		}
	}

	// Compute fused scores
	var results []SearchResult
	for _, entry := range byKey {
		entry.result.Score = vectorWeight*entry.vScore + keywordWeight*entry.kScore
		results = append(results, entry.result)
	}

	sort.Slice(results, func(i, j int) bool {
		return results[i].Score > results[j].Score
	})

	return results
}

func cosineSimilarity(a, b []float32) float64 {
	if len(a) != len(b) || len(a) == 0 {
		return 0
	}

	var dot, normA, normB float64
	for i := range a {
		dot += float64(a[i]) * float64(b[i])
		normA += float64(a[i]) * float64(a[i])
		normB += float64(b[i]) * float64(b[i])
	}

	if normA == 0 || normB == 0 {
		return 0
	}
	return dot / (math.Sqrt(normA) * math.Sqrt(normB))
}

func float32sToBytes(floats []float32) []byte {
	buf := make([]byte, len(floats)*4)
	for i, f := range floats {
		binary.LittleEndian.PutUint32(buf[i*4:], math.Float32bits(f))
	}
	return buf
}

func bytesToFloat32s(data []byte) []float32 {
	floats := make([]float32, len(data)/4)
	for i := range floats {
		floats[i] = math.Float32frombits(binary.LittleEndian.Uint32(data[i*4:]))
	}
	return floats
}

func ftsEscapeQuery(query string) string {
	// Simple tokenization for FTS5 -- OR each word
	words := strings.Fields(query)
	if len(words) == 0 {
		return query
	}
	// Quote each word to avoid FTS5 syntax issues
	var quoted []string
	for _, w := range words {
		// Remove FTS5 special chars
		w = strings.Map(func(r rune) rune {
			if r == '"' || r == '*' || r == '+' || r == '-' || r == '(' || r == ')' || r == ':' || r == '^' {
				return -1
			}
			return r
		}, w)
		if w != "" {
			quoted = append(quoted, `"`+w+`"`)
		}
	}
	return strings.Join(quoted, " OR ")
}
