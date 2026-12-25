# EdgeSpeak

**English** · [简体中文](README.zh-CN.md)

Private, on-device transcription, alignment, segmentation, and speech tools for
desktop, CLI, MCP, and AI agent workflows.

[Releases](https://github.com/lattifai/EdgeSpeak/releases) ·
[Website](https://edgespeak.com) ·
[Changelog](https://edgespeak.com/changelog) ·
[Agent Skills](skills/README.md)

## Desktop downloads

| Platform | Availability |
| --- | --- |
| macOS on Apple silicon | Stable |
| Windows 10/11 on x86_64 | Unsigned Preview |

Download desktop installers and checksums from
[GitHub Releases](https://github.com/lattifai/EdgeSpeak/releases).

## Install the CLI

macOS on Apple silicon or Linux on x86_64:

```bash
curl -fsSL https://edgespeak.com/install.sh | sh
```

Windows 10/11 on x86_64:

```powershell
irm https://edgespeak.com/install.ps1 | iex
```

Windows uses CPU or Vulkan by default. To enable CUDA:

```powershell
$env:EDGESPEAK_WINDOWS_ACCELERATOR = "cuda"
irm https://edgespeak.com/install.ps1 | iex
```

Sign in on the official website and approve this device to sync your Free, subscription, or historical buyout plan. Free does not require a purchase. Then verify the runtime:

```bash
edgespeak-cli login # or: edgespeak-cli activate <KEY>
edgespeak-cli status
```

## CLI and MCP

```bash
edgespeak-cli transcribe meeting.m4a -o meeting.json
edgespeak-cli align meeting.m4a --text-file transcript.txt -o aligned.json
edgespeak-cli segment --file transcript.txt -o sentences.json
claude mcp add edgespeak -- edgespeak-cli mcp
```

The MCP server forwards calls to a local gateway, so keep the EdgeSpeak desktop
app open while you use it. Without the app (for example on Linux), run
`edgespeak-cli serve` in another terminal and register the server with its address:

```bash
claude mcp add edgespeak --env EDGESPEAK_BASE_URL=http://127.0.0.1:1118/v1 -- edgespeak-cli mcp
```

For other clients, checks, and troubleshooting, see [llms-install.md](llms-install.md).
The [MCP setup guide](https://edgespeak.com/docs/mcp) lists all tool parameters.

New installations use Lattice-3 for alignment with a 20 ms frame shift. Upgrades keep the selected model. For lyrics, include every repeated line in sung order and add `--lyric-input` when the reference has no section headers.

## Agent Skills

See [EdgeSpeak Skills](skills/README.md) for the current agent skill catalog and
installation instructions. Claude Code users can also install the skills as
plugins: `edgespeak` for transcription, alignment, and captions, and
`edgespeak-extras` for speech synthesis, video voice-overs, and YouTube acquisition.

```
/plugin marketplace add lattifai/EdgeSpeak
/plugin install edgespeak@edgespeak
/plugin install edgespeak-extras@edgespeak
```

Codex reads the same marketplace. Antigravity and Gemini CLI install all nine
skills as one plugin or extension:

```bash
# Codex
codex plugin marketplace add lattifai/EdgeSpeak
codex plugin add edgespeak@edgespeak
codex plugin add edgespeak-extras@edgespeak

# Antigravity
agy plugin install https://github.com/lattifai/EdgeSpeak

# Gemini CLI
gemini extensions install https://github.com/lattifai/EdgeSpeak --ref main
```

## Repository

This repository contains public documentation, Agent Skills, and GitHub
Releases. Product source code and build outputs are maintained elsewhere.

[Release checklist](docs/RELEASING.md) ·
[Support](https://github.com/lattifai/EdgeSpeak/issues)
