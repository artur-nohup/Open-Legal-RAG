package cmd

import (
	"fmt"
	"strings"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var validateCmd = &cobra.Command{
	Use:   "validate",
	Short: "Validate task content",
	Long:  `Run validation checks on a task's content. Uses the active session's task unless --task is specified.`,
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

		result, err := client.ValidateTask(taskID)
		if err != nil {
			return fmt.Errorf("cannot validate task: %w", err)
		}

		for _, r := range result.Results {
			status := r.Status
			fmt.Printf("  %-8s %s\n", status, r.Path)
			for _, e := range r.Errors {
				fmt.Printf("           ERROR: %s\n", e)
			}
			for _, w := range r.Warnings {
				fmt.Printf("           WARN:  %s\n", w)
			}
		}

		fmt.Println()
		parts := []string{fmt.Sprintf("Total: %d", result.Total)}
		if result.OK > 0 {
			parts = append(parts, fmt.Sprintf("OK: %d", result.OK))
		}
		if result.Errors > 0 {
			parts = append(parts, fmt.Sprintf("Errors: %d", result.Errors))
		}
		fmt.Println(strings.Join(parts, "  "))

		return nil
	},
}

func init() {
	validateCmd.Flags().String("task", "", "Task ID (defaults to active session's task)")
	rootCmd.AddCommand(validateCmd)
}
