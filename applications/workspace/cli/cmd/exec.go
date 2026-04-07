package cmd

import (
	"fmt"
	"os"
	"strings"

	"github.com/open-legal-rag/ws/api"
	"github.com/open-legal-rag/ws/config"
	"github.com/spf13/cobra"
)

var execCmd = &cobra.Command{
	Use:   "exec [command...]",
	Short: "Execute a bash command in the active session",
	Long:  `Run a bash command in the active workspace session. Alias: just type 'ws <command>'.`,
	Args:  cobra.MinimumNArgs(1),
	RunE: func(cmd *cobra.Command, args []string) error {
		command := strings.Join(args, " ")
		return execRemoteCommand(command)
	},
}

func execRemoteCommand(command string) error {
	token, err := config.GetToken()
	if err != nil {
		return err
	}
	serverURL, err := config.GetServerURL()
	if err != nil {
		return err
	}
	sessionID, err := config.GetSessionID()
	if err != nil {
		return err
	}

	client := api.NewClient(serverURL, token)
	result, err := client.ExecCommand(sessionID, command, 120)
	if err != nil {
		return fmt.Errorf("exec failed: %w", err)
	}

	if result.Stdout != "" {
		fmt.Print(result.Stdout)
	}
	if result.Stderr != "" {
		fmt.Fprint(os.Stderr, result.Stderr)
	}

	if result.ExitCode != 0 {
		os.Exit(result.ExitCode)
	}
	return nil
}

func init() {
	rootCmd.AddCommand(execCmd)
}
