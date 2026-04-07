package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"
)

var (
	embeddingEndpoint   = os.Getenv("AZURE_OPENAI_ENDPOINT") // e.g., https://<azure-openai-resource>.openai.azure.com
	embeddingModel      = "text-embedding-3-small"
	embeddingAPIVersion = "2024-10-21"
	maxBatchSize        = 16
)

type embeddingRequest struct {
	Input []string `json:"input"`
	Model string   `json:"model"`
}

type embeddingResponse struct {
	Data []struct {
		Embedding []float32 `json:"embedding"`
		Index     int       `json:"index"`
	} `json:"data"`
	Error *struct {
		Message string `json:"message"`
	} `json:"error"`
}

func getEmbeddingEndpoint() string {
	if embeddingEndpoint != "" {
		return embeddingEndpoint
	}
	// Default fallback
	return "https://REDACTED.openai.azure.com"
}

func embedChunks(chunks []Chunk) ([][]float32, error) {
	if len(chunks) == 0 {
		return nil, nil
	}

	endpoint := getEmbeddingEndpoint()
	if endpoint == "" {
		return nil, fmt.Errorf("AZURE_OPENAI_ENDPOINT not set")
	}

	// Get access token via managed identity
	token, err := getAccessToken()
	if err != nil {
		return nil, fmt.Errorf("cannot get access token: %w", err)
	}

	results := make([][]float32, len(chunks))

	// Process in batches
	for i := 0; i < len(chunks); i += maxBatchSize {
		end := i + maxBatchSize
		if end > len(chunks) {
			end = len(chunks)
		}

		batch := chunks[i:end]
		texts := make([]string, len(batch))
		for j, c := range batch {
			// Truncate to ~8000 tokens (~32000 chars) for the model
			text := c.Text
			if len(text) > 32000 {
				text = text[:32000]
			}
			texts[j] = text
		}

		embeddings, err := callEmbeddingAPI(endpoint, token, texts)
		if err != nil {
			return nil, fmt.Errorf("embedding batch %d failed: %w", i/maxBatchSize, err)
		}

		for j, emb := range embeddings {
			results[i+j] = emb
		}

		fmt.Printf("  Embedded %d/%d chunks\n", min(end, len(chunks)), len(chunks))
	}

	return results, nil
}

func embedSingle(text string) ([]float32, error) {
	endpoint := getEmbeddingEndpoint()
	token, err := getAccessToken()
	if err != nil {
		return nil, err
	}

	embeddings, err := callEmbeddingAPI(endpoint, token, []string{text})
	if err != nil {
		return nil, err
	}
	if len(embeddings) == 0 {
		return nil, fmt.Errorf("no embedding returned")
	}
	return embeddings[0], nil
}

func callEmbeddingAPI(endpoint, token string, texts []string) ([][]float32, error) {
	const maxRetries = 3

	url := fmt.Sprintf("%s/openai/deployments/%s/embeddings?api-version=%s",
		endpoint, embeddingModel, embeddingAPIVersion)

	reqBody := embeddingRequest{Input: texts, Model: embeddingModel}
	data, err := json.Marshal(reqBody)
	if err != nil {
		return nil, err
	}

	client := &http.Client{Timeout: 30 * time.Second}

	var lastErr error
	for attempt := 0; attempt <= maxRetries; attempt++ {
		req, err := http.NewRequest("POST", url, bytes.NewReader(data))
		if err != nil {
			return nil, err
		}
		req.Header.Set("Content-Type", "application/json")
		req.Header.Set("Authorization", "Bearer "+token)

		resp, err := client.Do(req)
		if err != nil {
			lastErr = err
			if attempt < maxRetries {
				backoff := time.Duration(1<<uint(attempt)) * time.Second
				time.Sleep(backoff)
				continue
			}
			return nil, err
		}

		body, err := io.ReadAll(resp.Body)
		resp.Body.Close()
		if err != nil {
			return nil, err
		}

		// Retry on 429 (rate limit) or 5xx (server error)
		if resp.StatusCode == 429 || resp.StatusCode >= 500 {
			lastErr = fmt.Errorf("API error %d: %s", resp.StatusCode, string(body))
			if attempt < maxRetries {
				backoff := time.Duration(1<<uint(attempt)) * time.Second
				// Respect Retry-After header if present
				if ra := resp.Header.Get("Retry-After"); ra != "" {
					if secs, parseErr := time.ParseDuration(ra + "s"); parseErr == nil {
						backoff = secs
					}
				}
				fmt.Printf("  Embedding API returned %d, retrying in %v (attempt %d/%d)\n",
					resp.StatusCode, backoff, attempt+1, maxRetries)
				time.Sleep(backoff)
				continue
			}
			return nil, lastErr
		}

		if resp.StatusCode != 200 {
			return nil, fmt.Errorf("API error %d: %s", resp.StatusCode, string(body))
		}

		var embResp embeddingResponse
		if err := json.Unmarshal(body, &embResp); err != nil {
			return nil, fmt.Errorf("cannot parse response: %w", err)
		}

		if embResp.Error != nil {
			return nil, fmt.Errorf("API error: %s", embResp.Error.Message)
		}

		results := make([][]float32, len(texts))
		for _, d := range embResp.Data {
			results[d.Index] = d.Embedding
		}
		return results, nil
	}

	return nil, lastErr
}

func getAccessToken() (string, error) {
	// Try managed identity first (Azure environment)
	token, err := getManagedIdentityToken()
	if err == nil {
		return token, nil
	}

	// Fall back to AZURE_OPENAI_API_KEY env var (for local dev)
	if key := os.Getenv("AZURE_OPENAI_API_KEY"); key != "" {
		return key, nil
	}

	return "", fmt.Errorf("no authentication available: managed identity failed (%v) and AZURE_OPENAI_API_KEY not set", err)
}

func getManagedIdentityToken() (string, error) {
	// Try Container Apps identity endpoint first (IDENTITY_ENDPOINT env var).
	// Azure Container Apps do NOT have the VM IMDS endpoint (169.254.169.254).
	// Instead, Azure injects IDENTITY_ENDPOINT and IDENTITY_HEADER env vars.
	// See: https://learn.microsoft.com/en-us/azure/container-apps/managed-identity#rest-endpoint-reference
	if identityEndpoint := os.Getenv("IDENTITY_ENDPOINT"); identityEndpoint != "" {
		identityHeader := os.Getenv("IDENTITY_HEADER")
		return getContainerAppsToken(identityEndpoint, identityHeader)
	}

	// Fall back to VM IMDS endpoint (for Azure VMs, VMSS, etc.)
	return getIMDSToken()
}

// getContainerAppsToken retrieves a managed identity token using the Container Apps
// REST endpoint. The platform injects IDENTITY_ENDPOINT (a local URL) and
// IDENTITY_HEADER (a GUID rotated by the platform to mitigate SSRF).
func getContainerAppsToken(identityEndpoint, identityHeader string) (string, error) {
	tokenURL := fmt.Sprintf("%s?resource=%s&api-version=2019-08-01",
		identityEndpoint, "https://cognitiveservices.azure.com/")

	req, err := http.NewRequest("GET", tokenURL, nil)
	if err != nil {
		return "", fmt.Errorf("container apps token request: %w", err)
	}
	req.Header.Set("X-IDENTITY-HEADER", identityHeader)

	client := &http.Client{Timeout: 5 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return "", fmt.Errorf("container apps token request failed: %w", err)
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return "", fmt.Errorf("container apps token response read: %w", err)
	}

	if resp.StatusCode != 200 {
		return "", fmt.Errorf("container apps identity endpoint returned %d: %s", resp.StatusCode, string(body))
	}

	var tokenResp struct {
		AccessToken string `json:"access_token"`
	}
	if err := json.Unmarshal(body, &tokenResp); err != nil {
		return "", fmt.Errorf("container apps token parse: %w", err)
	}
	if tokenResp.AccessToken == "" {
		return "", fmt.Errorf("container apps identity endpoint returned empty access_token")
	}
	return tokenResp.AccessToken, nil
}

// getIMDSToken retrieves a managed identity token from the Azure VM Instance
// Metadata Service (IMDS) at 169.254.169.254. This works on VMs and VMSS but
// NOT on Container Apps.
func getIMDSToken() (string, error) {
	url := "http://169.254.169.254/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https://cognitiveservices.azure.com/"

	req, err := http.NewRequest("GET", url, nil)
	if err != nil {
		return "", err
	}
	req.Header.Set("Metadata", "true")

	client := &http.Client{Timeout: 5 * time.Second}
	resp, err := client.Do(req)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()

	if resp.StatusCode != 200 {
		return "", fmt.Errorf("IMDS returned %d", resp.StatusCode)
	}

	var tokenResp struct {
		AccessToken string `json:"access_token"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&tokenResp); err != nil {
		return "", err
	}
	return tokenResp.AccessToken, nil
}
