# Public Release Checklist

**English** · [简体中文](RELEASING.zh-CN.md)

This checklist covers publication to `lattifai/EdgeSpeak`. Build, signing,
notarization, and product-level validation happen in the private development
repositories before these steps begin.

## Release order

1. Complete the upstream build and release validation.
2. Create a draft GitHub Release, upload the required desktop attachments, and
   verify the uploaded bytes without publishing the draft.
3. Publish or promote the corresponding validated artifacts through the app
   updater, website download, and CLI installer.
4. Verify every public surface separately. A successful GitHub upload does not
   prove that the updater, website, or install script serves the new version.
5. Publish the GitHub Release from draft only after all required public surfaces
   pass verification.

## Prepare the GitHub Release

- Use a semantic version tag: `vMAJOR.MINOR.PATCH`.
- Use the title `EdgeSpeak MAJOR.MINOR.PATCH`.
- Start as a draft. Do not publish while any required package is still missing.
- Write user-facing outcomes rather than internal implementation details.
- Put English first in the release body, followed by a `## 简体中文` section.
- Mark a release as a prerelease only when it is not intended for the stable
  channel.

## Required assets

Attach all of the following to each GitHub Release:

| Asset | Required |
| --- | --- |
| `EdgeSpeak_<version>_aarch64.dmg` | Yes |
| `EdgeSpeak_<version>_aarch64.dmg.sha256` | Yes |
| `EdgeSpeak_<version>_windows-preview_cpu-cuda-vulkan_x64_setup.exe` | Yes |
| `EdgeSpeak_<version>_windows-preview_cpu-cuda-vulkan_x64_setup.exe.sha256` | Yes |

GitHub Releases contain desktop installers only. CLI and MCP runtimes are
distributed through `install.sh`, `install.ps1`, and their configured download
sources. Do not attach CLI archives, CUDA vendor runtimes, build intermediates,
debug symbols, credentials, logs, or private model sources.

## Verify before publishing

- Confirm the tag, the app inside the DMG, and the Windows installer use the
  same version.
- Verify every checksum against the exact uploaded file.
- Verify the macOS app signature, notarization, installation, and first launch.
- Confirm the Windows release is described as an unsigned Preview with manual
  updates and that its Windows 10/11 validation boundary is disclosed.
- Verify the CLI distribution independently through `install.sh` and
  `install.ps1`, including `edgespeak-cli --version` and `edgespeak-cli status`.
- Download every asset back from the draft or published release and confirm it
  is byte-for-byte identical to the validated local artifact.
- Confirm the English and Chinese notes describe the same user-visible changes.

## After publishing

- Verify the Stable / Preview platform labels and download entry points in both
  READMEs; keep exact version numbers in Releases and the changelog.
- Confirm the public EdgeSpeak Skills repository link is valid; keep the current
  capability catalog in that repository instead of duplicating it in the READMEs.
- Recheck the website download, app updater, `install.sh`, `install.ps1`, and
  their customer-visible version independently.
- Link the GitHub Release from the public changelog.
- Keep old stable releases available unless a security or legal reason requires
  removal.

## Adding another documentation language

English remains the default. Add a translated README as
`README.<locale>.md`, add its link to every README's language switch, and keep
release notes in the same order: English first, then translated sections.

## Codex and Antigravity direct installs

- Codex reads `.claude-plugin/marketplace.json` and needs no manifest of its own. When you add a skill, list it under one plugin's `skills` there.
- Antigravity reads `.antigravity-plugin/plugin.json`, treats the repository root as one plugin, and loads every skill under `skills/`. Increment its `version` whenever a skill changes: installed clients use it to detect updates.
- Antigravity loads only the first 24000 bytes of each `SKILL.md` body and drops the rest without an error. When a body nears the limit, move detail into that skill's `references/`.
- Gemini CLI reads `gemini-extension.json` and loads every skill under `skills/`. Keep its `name` equal to the Antigravity plugin's, and bump its `version` with it. The extension gallery lists the repository through the `gemini-cli-extension` GitHub topic.
- `server.json` is the MCP Registry entry for the local MCP server. It points to the documentation with `websiteUrl` because `edgespeak-cli` is not on a package registry. Republish it with `mcp-publisher publish` after a CLI release and set `version` to that release.
- `node --test scripts/check-plugin-manifests.test.mjs` checks all of these. Before a release, also run `agy plugin validate .`; the warning about the root `AGENTS.md` is expected.

## Claude directory listing

Anthropic's Claude plugin directory tracks the `claude-directory` branch, not
`main`. That branch holds only the three script-free core skills (transcribe,
align, segment) plus the files in `directory-listing/`. The directory rejects
script files and non-standard frontmatter keys from unverified organizations, so
the build script leaves out every skill that ships helper scripts and nests
`minCliVersion` under `metadata`. Its automatic policy review also refuses environment
variables, package code, raw API calls, and install commands, so the build drops the
remote-gateway, Python SDK, and raw gateway-API sections and the `/plugin install` lines.
The other skills ship through the marketplace's
`edgespeak` and `edgespeak-extras` plugins.

1. Merge the skill changes to `main` first.
2. Run `scripts/build-directory-branch.sh`. It rebuilds the branch from `main`
   using an allowlist, checks that no excluded-skill terms or installer pipes
   remain, runs `claude plugin validate`, and commits locally.
3. Pushing `claude-directory` publishes a new directory version. Push only after
   an explicit release decision, then check the version's scan result in the
   developer portal at claude.ai/directory/manage.
