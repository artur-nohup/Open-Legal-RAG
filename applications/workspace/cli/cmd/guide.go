package cmd

import (
	"fmt"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var guideCmd = &cobra.Command{
	Use:   "guide",
	Short: "Show workspace and task guide",
	Long:  `Print the system guide and task-specific guide. Uses the active session's task unless --task is specified.`,
	RunE: func(cmd *cobra.Command, args []string) error {
		token, err := config.GetToken()
		if err != nil {
			return err
		}
		serverURL, err := config.GetServerURL()
		if err != nil {
			return err
		}

		client := api.NewClient(serverURL, token)

		taskID, err := resolveTaskID(cmd, client)
		if err != nil {
			return err
		}

		guide, err := client.GetTaskGuide(taskID)
		if err != nil {
			return fmt.Errorf("cannot get guide: %w", err)
		}

		printGuide(guide, taskID)
		return nil
	},
}

func printGuide(guide *api.GuideResponse, taskID string) {
	if guide.SystemGuide != "" {
		fmt.Println("=== Workspace Guide ===")
		fmt.Println(guide.SystemGuide)
		fmt.Println()
	}

	if guide.TaskGuide != "" {
		fmt.Printf("=== Task: %s ===\n", taskID)
		fmt.Println(guide.TaskGuide)
		fmt.Println()
	}
}

func init() {
	guideCmd.Flags().String("task", "", "Task ID (defaults to active session's task)")
	rootCmd.AddCommand(guideCmd)
}
