package api

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"time"
)

type Client struct {
	BaseURL    string
	Token      string
	HTTPClient *http.Client
}

func NewClient(baseURL, token string) *Client {
	return &Client{
		BaseURL: baseURL,
		Token:   token,
		HTTPClient: &http.Client{
			Timeout: 300 * time.Second,
		},
	}
}

// Request types

type CreateSessionRequest struct {
	TaskID string `json:"task_id"`
}

type ExecRequest struct {
	Command string `json:"command"`
	Timeout int    `json:"timeout"`
}

// Response types

type SessionResponse struct {
	SessionID string `json:"session_id"`
	TaskID    string `json:"task_id"`
	Status    string `json:"status"`
	CreatedAt string `json:"created_at"`
}

type ExecResponse struct {
	Stdout     string `json:"stdout"`
	Stderr     string `json:"stderr"`
	ExitCode   int    `json:"exit_code"`
	DurationMs int    `json:"duration_ms"`
}

type TaskResponse struct {
	TaskID      string `json:"task_id"`
	Description string `json:"description"`
}

type ErrorResponse struct {
	Detail string `json:"detail"`
}

type SkillMemoryItem struct {
	Name        string   `json:"name"`
	Description string   `json:"description"`
	Tags        []string `json:"tags"`
	Type        string   `json:"type"`
}

type GuideResponse struct {
	SystemGuide string `json:"system_guide"`
	TaskGuide   string `json:"task_guide"`
}

type ValidationResultItem struct {
	Path     string   `json:"path"`
	Status   string   `json:"status"`
	Errors   []string `json:"errors"`
	Warnings []string `json:"warnings"`
}

type ValidationResult struct {
	Results []ValidationResultItem `json:"results"`
	Total   int                    `json:"total"`
	OK      int                    `json:"ok"`
	Errors  int                    `json:"errors"`
}

// API methods

func (c *Client) CreateSession(taskID string) (*SessionResponse, error) {
	body := CreateSessionRequest{TaskID: taskID}
	var resp SessionResponse
	if err := c.doJSON("POST", "/sessions", body, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

func (c *Client) ListSessions() ([]SessionResponse, error) {
	var resp []SessionResponse
	if err := c.doJSON("GET", "/sessions", nil, &resp); err != nil {
		return nil, err
	}
	return resp, nil
}

func (c *Client) GetSession(sessionID string) (*SessionResponse, error) {
	var resp SessionResponse
	if err := c.doJSON("GET", fmt.Sprintf("/sessions/%s", sessionID), nil, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

func (c *Client) ExecCommand(sessionID, command string, timeout int) (*ExecResponse, error) {
	body := ExecRequest{Command: command, Timeout: timeout}
	var resp ExecResponse
	if err := c.doJSON("POST", fmt.Sprintf("/sessions/%s/exec", sessionID), body, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

func (c *Client) DeleteSession(sessionID string) error {
	return c.doJSON("DELETE", fmt.Sprintf("/sessions/%s", sessionID), nil, nil)
}

func (c *Client) ListTasks(search string) ([]TaskResponse, error) {
	path := "/tasks"
	if search != "" {
		path = "/tasks?search=" + url.QueryEscape(search)
	}
	var resp []TaskResponse
	if err := c.doJSON("GET", path, nil, &resp); err != nil {
		return nil, err
	}
	return resp, nil
}

func (c *Client) GetTask(taskID string) (*TaskResponse, error) {
	var resp TaskResponse
	if err := c.doJSON("GET", fmt.Sprintf("/tasks/%s", taskID), nil, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

func (c *Client) ListSkills(taskID string) ([]SkillMemoryItem, error) {
	var resp []SkillMemoryItem
	if err := c.doJSON("GET", fmt.Sprintf("/tasks/%s/skills", taskID), nil, &resp); err != nil {
		return nil, err
	}
	return resp, nil
}

func (c *Client) ListMemories(taskID string) ([]SkillMemoryItem, error) {
	var resp []SkillMemoryItem
	if err := c.doJSON("GET", fmt.Sprintf("/tasks/%s/memories", taskID), nil, &resp); err != nil {
		return nil, err
	}
	return resp, nil
}

func (c *Client) GetTaskGuide(taskID string) (*GuideResponse, error) {
	var resp GuideResponse
	if err := c.doJSON("GET", fmt.Sprintf("/tasks/%s/guide", taskID), nil, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

func (c *Client) ValidateTask(taskID string) (*ValidationResult, error) {
	var resp ValidationResult
	if err := c.doJSON("POST", fmt.Sprintf("/tasks/%s/validate", taskID), nil, &resp); err != nil {
		return nil, err
	}
	return &resp, nil
}

// Internal helpers

func (c *Client) doJSON(method, path string, reqBody interface{}, respBody interface{}) error {
	url := c.BaseURL + path

	var bodyReader io.Reader
	if reqBody != nil {
		data, err := json.Marshal(reqBody)
		if err != nil {
			return fmt.Errorf("cannot marshal request: %w", err)
		}
		bodyReader = bytes.NewReader(data)
	}

	req, err := http.NewRequest(method, url, bodyReader)
	if err != nil {
		return fmt.Errorf("cannot create request: %w", err)
	}

	req.Header.Set("Authorization", "Bearer "+c.Token)
	if reqBody != nil {
		req.Header.Set("Content-Type", "application/json")
	}

	resp, err := c.HTTPClient.Do(req)
	if err != nil {
		return fmt.Errorf("request failed: %w", err)
	}
	defer resp.Body.Close()

	respData, err := io.ReadAll(resp.Body)
	if err != nil {
		return fmt.Errorf("cannot read response: %w", err)
	}

	if resp.StatusCode >= 400 {
		var errResp ErrorResponse
		if json.Unmarshal(respData, &errResp) == nil && errResp.Detail != "" {
			return fmt.Errorf("API error (%d): %s", resp.StatusCode, errResp.Detail)
		}
		return fmt.Errorf("API error (%d): %s", resp.StatusCode, string(respData))
	}

	if respBody != nil && len(respData) > 0 {
		if err := json.Unmarshal(respData, respBody); err != nil {
			return fmt.Errorf("cannot parse response: %w", err)
		}
	}

	return nil
}
