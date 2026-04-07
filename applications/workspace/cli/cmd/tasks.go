package cmd

import (
	"fmt"
	"strings"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var tasksCmd = &cobra.Command{
	Use:   "tasks [search-term]",
	Short: "List available tasks",
	Long:  `List all tasks or search for specific ones by keyword.`,
	Args:  cobra.MaximumNArgs(1),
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

		search := ""
		if len(args) > 0 {
			search = args[0]
		}

		tasks, err := client.ListTasks(search)
		if err != nil {
			return fmt.Errorf("cannot list tasks: %w", err)
		}

		if len(tasks) == 0 {
			fmt.Println("No tasks found.")
			return nil
		}

		for _, t := range tasks {
			// Show first line of description as summary
			desc := t.Description
			if idx := strings.Index(desc, "\n"); idx > 0 {
				desc = desc[:idx]
			}
			desc = strings.TrimPrefix(desc, "# ")
			if len(desc) > 80 {
				desc = desc[:77] + "..."
			}
			fmt.Printf("  %-30s %s\n", t.TaskID, desc)
		}

		return nil
	},
}

func init() {
	rootCmd.AddCommand(tasksCmd)
}
