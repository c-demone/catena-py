# AI Assistants (catena mcp)

`catena mcp` lets an AI assistant look at your runs: Claude, ChatGPT, Gemini, GitHub
Copilot in VS Code or code-server, or anything else that speaks the
[Model Context Protocol](https://modelcontextprotocol.io). Ask it "why did last night's
run fail?" and it reads the run, finds the job that failed first, and reads that job's
error log and events.

```console
$ pip install "catena[mcp] @ git+https://github.com/c-demone/catena-py@v0.8.0"
```

## Tools

All of them only read. To change something the assistant tells you what to run
(`catena retry …`); tools that submit, retry or cancel come in a later release, as
separate tools your client asks you to confirm.

| Tool | What it gives the assistant |
| --- | --- |
| `list_runs` | recent runs, filtered by cluster or status |
| `get_run` | a run (or `latest`): every job's state, Slurm id, exit code, dependencies, the first job that failed |
| `job_details` | a job's resources, partition, nodes, times |
| `job_logs` | the end of a job's `out` or `err` log (a job array: one task) |
| `job_events` | state changes and the job driver's steps, in order |
| `job_metrics` | CPU, memory and GPU samples next to what the job asked for |
| `run_outputs`, `preview_output` | the data a run produced, and the first rows of a table |
| `list_clusters`, `cluster_partitions` | the clusters, their partitions and idle nodes |
| `list_pipelines`, `pipeline_insights` | per job of a pipeline: requested against used over recent runs, and recommendations ([insights](insights.md)) |
| `validate_manifest`, `plan_manifest` | check a manifest, or see what it would submit, without running it |

## Connecting a client

The client starts `catena mcp` itself. With no options it uses this machine's catena:
the same runs, clusters and settings as the `catena` command.

**Claude Desktop** (`claude_desktop_config.json`) and most other clients:

```json
{
  "mcpServers": {
    "catena": { "command": "catena", "args": ["mcp"] }
  }
}
```

**VS Code / code-server** (`.vscode/mcp.json`):

```json
{
  "servers": {
    "catena": { "type": "stdio", "command": "catena", "args": ["mcp"] }
  }
}
```

If `catena` was installed in a virtual environment, give the full path to it
(`/home/me/.venvs/catena/bin/catena`).

## On a team server

Point it at the server with its URL and your token. Every tool goes through the
server's API as you, with your roles, so the assistant sees your runs and nothing you
couldn't see yourself.

```json
{
  "mcpServers": {
    "catena": {
      "command": "catena",
      "args": ["mcp", "--server", "https://catena.example.org"],
      "env": { "CATENA_SERVER_TOKEN": "<your token>" }
    }
  }
}
```

`--server` and `--token` can also come from `CATENA_SERVER_URL` and
`CATENA_SERVER_TOKEN`. Any running `catena serve` works the same way, with the token it
printed at start (or from `~/.catena/serve.json`).
