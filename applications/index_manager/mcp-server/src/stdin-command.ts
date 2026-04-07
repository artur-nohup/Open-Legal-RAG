export async function execPipedCommand(
  command: string,
  stdinValue: string,
  timeout: number,
): Promise<{ stdout: string; stderr: string }> {
  const { spawn } = await import("node:child_process");

  return new Promise<{ stdout: string; stderr: string }>((resolve, reject) => {
    const child = spawn("sh", ["-c", command], {
      stdio: ["pipe", "pipe", "pipe"],
      timeout,
    });

    const outChunks: Buffer[] = [];
    const errChunks: Buffer[] = [];
    let totalBytes = 0;
    const maxBuffer = 10 * 1024 * 1024;

    child.stdout.on("data", (chunk: Buffer) => {
      totalBytes += chunk.length;
      if (totalBytes <= maxBuffer) outChunks.push(chunk);
    });

    child.stderr.on("data", (chunk: Buffer) => {
      totalBytes += chunk.length;
      if (totalBytes <= maxBuffer) errChunks.push(chunk);
    });

    child.on("error", reject);
    child.on("close", (code) => {
      if (code !== 0) {
        reject(new Error(`Process exited with code ${code}\n${Buffer.concat(errChunks).toString("utf-8")}`));
        return;
      }

      resolve({
        stdout: Buffer.concat(outChunks).toString("utf-8"),
        stderr: Buffer.concat(errChunks).toString("utf-8"),
      });
    });

    // Commands like head may close stdin early. That should not fail the overall run.
    child.stdin.on("error", () => {});
    child.stdin.write(stdinValue);
    child.stdin.end();
  });
}
