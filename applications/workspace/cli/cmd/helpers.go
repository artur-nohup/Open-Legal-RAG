package cmd

import (
	"fmt"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

func resolveTaskID(cmd *cobra.Command, client *api.Client) (string, error) {
	taskID, _ := cmd.Flags().GetString("task")
	if taskID != "" {
		return taskID, nil
	}

	sessionID, err := config.GetSessionID()
	if err == nil && sessionID != "" {
		session, err := client.GetSession(sessionID)
		if err == nil && session.TaskID != "" {
			return session.TaskID, nil
		}
	}

	return "", fmt.Errorf("no task specified -- use --task or start a session first")
}
