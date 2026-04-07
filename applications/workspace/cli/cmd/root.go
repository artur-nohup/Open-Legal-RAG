package cmd

import (
	"fmt"
	"os"
	"strings"

	"github.com/spf13/cobra"
)

var rootCmd = &cobra.Command{
	Use:   "ws",
	Short: "Workspace CLI -- remote bash on AI agent workspaces",
	Long: `ws is a CLI tool for interacting with workspace sessions.

Start a session, execute bash commands remotely, and manage tasks.

Usage:
  ws start --task <id>     Start a new session
  ws <command>             Execute a bash command in the active session
  ws done                  Close the active session
  ws tasks [search]        List available tasks
  ws skills [--task <id>]  List skills for a task
  ws memories [--task <id>] List memories for a task
  ws guide [--task <id>]   Show workspace and task guide
  ws validate [--task <id>] Validate task content
  ws shell [--task <id>]   Interactive shell mode`,

	// When args don't match a subcommand, treat them as a remote bash command
	Args:               cobra.ArbitraryArgs,
	DisableFlagParsing: false,
	RunE: func(cmd *cobra.Command, args []string) error {
		if len(args) == 0 {
			return cmd.Help()
		}
		// Join all args as a single bash command
		command := strings.Join(args, " ")
		return execRemoteCommand(command)
	},
}

func Execute() {
	if err := rootCmd.Execute(); err != nil {
		os.Exit(1)
	}
}

func init() {
	// Global persistent flags could go here (e.g., --verbose, --server)
}

func exitError(msg string, args ...interface{}) {
	fmt.Fprintf(os.Stderr, "Error: "+msg+"\n", args...)
	os.Exit(1)
}
