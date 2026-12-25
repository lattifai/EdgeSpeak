# Installing the EdgeSpeak MCP server

EdgeSpeak runs speech models on the user's own computer. The MCP server is part of `edgespeak-cli` and uses stdio.

## 1. Install the CLI

macOS on Apple silicon or Linux on x86_64:

```bash
curl -fsSL https://edgespeak.com/install.sh | sh
```

Windows 10/11 on x86_64 (PowerShell):

```powershell
irm https://edgespeak.com/install.ps1 | iex
```

## 2. Sign in

Ask the user to run this command and approve the device in the browser. The Free plan does not require a purchase.

```bash
edgespeak-cli login
edgespeak-cli status
```

## 3. Start a local gateway

The stdio server forwards calls to a local gateway and does not start one itself. Use one of these:

- **Desktop app (macOS, Windows):** open EdgeSpeak. No extra setting is needed.
- **Without the app (including Linux):** keep `edgespeak-cli serve` running in another terminal, and set `EDGESPEAK_BASE_URL` to `http://127.0.0.1:1118/v1` in the MCP configuration.

## 4. Add the MCP server

With the desktop app open:

```json
{
  "mcpServers": {
    "edgespeak": {
      "command": "edgespeak-cli",
      "args": ["mcp"]
    }
  }
}
```

With `edgespeak-cli serve`:

```json
{
  "mcpServers": {
    "edgespeak": {
      "command": "edgespeak-cli",
      "args": ["mcp"],
      "env": { "EDGESPEAK_BASE_URL": "http://127.0.0.1:1118/v1" }
    }
  }
}
```

## 5. Check that it works

Call `edgespeak_segment_sentences` with `{"text": "Hello world. Let us begin."}`. It should return two sentences.

If the result says `could not reach gateway`, go back to step 3. File paths passed to the tools must be absolute.

Full tool reference: https://edgespeak.com/docs/mcp
