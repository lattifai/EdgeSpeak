# Installing the EdgeSpeak MCP server

This guide is for AI agents and people who set up the EdgeSpeak MCP server. Follow the steps in order.

EdgeSpeak runs speech models on the user's own computer. The MCP server is part of `edgespeak-cli` and uses stdio. There is no npm or PyPI package and no hosted endpoint.

## Requirements

| Platform | MCP server | Gateway it can use |
| --- | --- | --- |
| macOS on Apple silicon | `edgespeak-cli` | Desktop app or `edgespeak-cli serve` |
| Windows 10/11 on x86_64 | `edgespeak-cli` | Desktop app or `edgespeak-cli serve` |
| Linux on x86_64 | `edgespeak-cli` | `edgespeak-cli serve` |

The user also needs an EdgeSpeak account. The Free plan does not require a purchase.

## 1. Install the CLI

Check first. If this prints a version, go to step 2:

```bash
edgespeak-cli --version
```

macOS or Linux:

```bash
curl -fsSL https://edgespeak.com/install.sh | sh
```

On Linux, the installer picks the CUDA build when it finds an NVIDIA driver, and the CPU build otherwise.

Windows (PowerShell, no administrator rights needed):

```powershell
irm https://edgespeak.com/install.ps1 | iex
```

Windows uses the CPU build by default. For CUDA, set this in the same window before installing:

```powershell
$env:EDGESPEAK_WINDOWS_ACCELERATOR = "cuda"
```

Installed locations:

| Platform | Full path to the executable |
| --- | --- |
| macOS, Linux | `~/.local/bin/edgespeak-cli` |
| Windows | `%USERPROFILE%\.edgespeak\runtime\Resources\edgespeak-cli.exe` |

If the command is not found right after installation, open a new terminal or use the full path.

## 2. Sign in

The user must do this step. The command opens the EdgeSpeak website, where they sign in and approve the device:

```bash
edgespeak-cli login
```

On a machine without a browser, `edgespeak-cli login --no-browser` prints the link instead. Do not ask the user to paste a license key or password into the chat.

Check the result:

```bash
edgespeak-cli status
```

The `license` line should say `authorized`.

## 3. Start a local gateway

The MCP server forwards every call to a gateway on the same computer and never starts one itself. Choose one option.

### Option A: desktop app (macOS, Windows)

Open EdgeSpeak and leave it running. It serves `http://127.0.0.1:1117/v1`, which is the default address, so the MCP configuration needs no environment variables.

### Option B: `edgespeak-cli serve` (all platforms)

Download the default speech models once. This needs the desktop app to be closed:

```bash
edgespeak-cli models download --all
```

Then start the service and keep that terminal open:

```bash
edgespeak-cli serve
```

It listens on `http://127.0.0.1:1118/v1`. Because this is not the default address, the MCP configuration must set `EDGESPEAK_BASE_URL`.

### Check the gateway

Use port 1117 for option A and 1118 for option B:

```bash
curl http://127.0.0.1:1117/v1/health
```

The response should contain `"status":"ok"`.

## 4. Add the MCP server to the client

Each example shows option A first. For option B, add the environment variable as shown.

### Claude Code

```bash
# Option A
claude mcp add edgespeak -- edgespeak-cli mcp

# Option B
claude mcp add edgespeak --env EDGESPEAK_BASE_URL=http://127.0.0.1:1118/v1 -- edgespeak-cli mcp
```

Add `--scope user` before `--` to use the server in every project.

### Codex

```bash
# Option A
codex mcp add edgespeak -- edgespeak-cli mcp

# Option B
codex mcp add edgespeak --env EDGESPEAK_BASE_URL=http://127.0.0.1:1118/v1 -- edgespeak-cli mcp
```

Codex stops a tool call after 60 seconds by default, which is too short for long recordings. Raise the limit in `~/.codex/config.toml`:

```toml
[mcp_servers.edgespeak]
command = "edgespeak-cli"
args = ["mcp"]
tool_timeout_sec = 600
```

### Gemini CLI

```bash
# Option A
gemini mcp add edgespeak edgespeak-cli mcp

# Option B
gemini mcp add -e EDGESPEAK_BASE_URL=http://127.0.0.1:1118/v1 edgespeak edgespeak-cli mcp
```

### VS Code

Run **MCP: Add Server** from the Command Palette, choose **Command (stdio)**, enter `edgespeak-cli mcp`, and use `edgespeak` as the server ID.

### Claude Desktop, Cline, and other clients that use `mcpServers`

| Client | Configuration file |
| --- | --- |
| Claude Desktop on macOS | `~/Library/Application Support/Claude/claude_desktop_config.json` |
| Claude Desktop on Windows | `%APPDATA%\Claude\claude_desktop_config.json` |
| Cline in an editor | **MCP Servers** icon > **Configure** > **Configure MCP Servers** |
| Cline CLI | `~/.cline/data/settings/cline_mcp_settings.json` |

Merge the `edgespeak` entry into the existing file and keep the other servers. Desktop applications often do not read the shell's `PATH`, so use the full path to the executable. Replace `USERNAME`; `~` and `%USERPROFILE%` are not expanded here.

macOS:

```json
{
  "mcpServers": {
    "edgespeak": {
      "command": "/Users/USERNAME/.local/bin/edgespeak-cli",
      "args": ["mcp"]
    }
  }
}
```

Windows:

```json
{
  "mcpServers": {
    "edgespeak": {
      "command": "C:\\Users\\USERNAME\\.edgespeak\\runtime\\Resources\\edgespeak-cli.exe",
      "args": ["mcp"]
    }
  }
}
```

On Windows, point to `edgespeak-cli.exe` as shown. The `edgespeak-cli` command on `PATH` is a `.cmd` file, which some clients cannot start directly.

Option B, on any platform, adds `env`:

```json
{
  "mcpServers": {
    "edgespeak": {
      "command": "/home/USERNAME/.local/bin/edgespeak-cli",
      "args": ["mcp"],
      "env": { "EDGESPEAK_BASE_URL": "http://127.0.0.1:1118/v1" }
    }
  }
}
```

Restart the client after editing its file.

### Environment variables

| Variable | When to set it |
| --- | --- |
| `EDGESPEAK_BASE_URL` | The gateway is not at `http://127.0.0.1:1117/v1` |
| `EDGESPEAK_API_KEY` | `serve` was started with its own `EDGESPEAK_API_KEY`. Use the same value |

With the desktop app, no key is needed even when local authentication is on: the MCP server reads the key that the app saved on this computer. The API key is not the license key.

## 5. Check that it works

1. Call `edgespeak_segment_sentences` with `{"text": "Hello world. Let us begin."}`. It should return two sentences.
2. Call `edgespeak_transcribe_file` with the absolute path of a short recording the user chooses, for example `{"path": "/Users/USERNAME/Desktop/hello.wav"}`. It should return the text. The first call takes longer while the model loads, and it may also have to download the model.

## Tools

| Tool | What it does |
| --- | --- |
| `edgespeak_transcribe_file` | Transcribe a local audio or video file, with optional timestamps and speaker labels |
| `edgespeak_transcribe` | Transcribe audio sent as base64, up to 50 MB decoded |
| `edgespeak_diarize_file` | Find who speaks when |
| `edgespeak_align` | Align a known transcript to audio and return word-level timestamps |
| `edgespeak_segment_sentences` | Split text or timed segments into sentences |
| `edgespeak_create_speech` | Generate speech and save it as a local WAV file |
| `edgespeak_speech_examples` | Look up voice and style examples for the speech models |
| `edgespeak_list_voices` | List available voices |
| `edgespeak_add_voice` | Add a reusable voice from a recording. Requires `consent: true` |
| `edgespeak_delete_voice` | Delete a voice the user created |
| `edgespeak_create_response` | Generate text with an installed language or vision model |
| `edgespeak_list_models` | List models |
| `edgespeak_usage_summary` | Show the plan and remaining usage |

This list describes version 0.8.0. Later versions may add tools; `tools/list` returns the current set. `edgespeak_create_speech`, `edgespeak_add_voice`, and `edgespeak_delete_voice` change local files. The others are marked read-only.

Notes for agents:

- File paths must be absolute and must exist on the computer that runs the gateway.
- Text longer than 2,000 characters is saved to a local file. The result then has `"truncated": true`, a preview, and `artifact_path`. Read that file for the full text.
- Call `edgespeak_add_voice` only when the speaker has agreed to the use of their voice.
- Speech generation and language models can be large separate downloads. Ask the user before downloading one.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `could not reach gateway` | Open the desktop app, or start `edgespeak-cli serve` and set `EDGESPEAK_BASE_URL`. See step 3 |
| `invalid_api_key` | Set `EDGESPEAK_API_KEY` to the value that `serve` was started with |
| `license_required` | Ask the user to run `edgespeak-cli login`. The gateway does not need a restart |
| `path must be absolute` | Pass the full path, without `~` or `..` |
| `could not read audio file` | Check that the file exists on the computer that runs the gateway |
| The client cannot find or start `edgespeak-cli` | Use the full path to the executable from step 1 |
| A long recording times out | Raise the client's tool timeout, or run `edgespeak-cli transcribe FILE -o result.json` in a terminal |
| Usage is exhausted | Call `edgespeak_usage_summary` for the remaining amount and reset time |

## Privacy

With local models, source audio, transcripts, prompts, and generated audio stay on the computer. A request goes to an outside provider only when the user has configured a remote model and that model is selected. Signing in and syncing usage need a network connection.

## Update or remove

Close the desktop app, `serve`, and MCP sessions before updating:

```bash
edgespeak-cli update
```

To remove the server from a client, run `claude mcp remove edgespeak` or `codex mcp remove edgespeak`, or delete the `edgespeak` entry from the configuration file.

## More information

- [MCP guide and full parameters](https://edgespeak.com/docs/mcp)
- [CLI guide](https://edgespeak.com/docs/cli)
- [Report a problem](https://github.com/lattifai/EdgeSpeak/issues)
