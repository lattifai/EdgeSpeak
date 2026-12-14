import assert from "node:assert/strict";
import { access, readFile, readdir } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import { join } from "node:path";
import test from "node:test";

const root = fileURLToPath(new URL("../", import.meta.url));
const skillNames = (await readdir(join(root, "skills"), { withFileTypes: true }))
  .filter((entry) => entry.isDirectory())
  .map((entry) => entry.name)
  .sort();

// Antigravity loads only the first 24000 bytes of a skill body and drops the rest without an
// error, so a longer SKILL.md loses its closing guidance there. Move detail into references/.
const ANTIGRAVITY_SKILL_BODY_LIMIT = 24000;

function skillBodyBytes(source) {
  const bytes = Buffer.from(source, "utf8");
  const frontmatterEnd = bytes.indexOf("\n---", 4);
  assert.notEqual(frontmatterEnd, -1, "SKILL.md needs YAML frontmatter");
  const body = bytes.subarray(frontmatterEnd + 4).toString("utf8").replace(/^\n+/, "");
  return Buffer.byteLength(body, "utf8");
}

test("every skill body fits the Antigravity loader limit", async () => {
  for (const name of skillNames) {
    const path = `skills/${name}/SKILL.md`;
    const size = skillBodyBytes(await readFile(join(root, path), "utf8"));
    assert.ok(size <= ANTIGRAVITY_SKILL_BODY_LIMIT, `${path} body is ${size} bytes`);
  }
});

test("the Antigravity manifest carries every field its Marketplace requires", async () => {
  const manifest = JSON.parse(await readFile(join(root, ".antigravity-plugin/plugin.json"), "utf8"));
  for (const field of ["name", "displayName", "description", "version", "logo", "author"]) {
    assert.ok(manifest[field], `missing ${field}`);
  }
  assert.match(manifest.name, /^[a-z0-9]+(-[a-z0-9]+)*$/);
  assert.match(manifest.version, /^\d+\.\d+\.\d+$/);
  assert.doesNotMatch(manifest.displayName, /^(Antigravity|Gemini|Claude|Cursor)\b/i);
  assert.ok(manifest.suggestedPrompts.length >= 1 && manifest.suggestedPrompts.length <= 3);
  assert.match(manifest.author.url, /^https:\/\//);
  await access(join(root, manifest.logo));
});

test("the Gemini CLI extension matches the Antigravity plugin identity", async () => {
  const gemini = JSON.parse(await readFile(join(root, "gemini-extension.json"), "utf8"));
  const antigravity = JSON.parse(await readFile(join(root, ".antigravity-plugin/plugin.json"), "utf8"));
  assert.equal(gemini.name, antigravity.name);
  assert.match(gemini.version, /^\d+\.\d+\.\d+$/);
  assert.ok(gemini.description);
  assert.equal(gemini.mcpServers, undefined, "a bundled MCP server would fail to start without edgespeak-cli");
});

test("the MCP Registry entry stays within the official registry limits", async () => {
  const server = JSON.parse(await readFile(join(root, "server.json"), "utf8"));
  assert.match(server.name, /^com\.edgespeak\/[a-z0-9-]+$/);
  assert.ok(Buffer.byteLength(server.description, "utf8") <= 100, "description is limited to 100 characters");
  assert.match(server.websiteUrl, /^https:\/\//);
});

test("the Claude and Codex marketplace lists each skill in exactly one plugin", async () => {
  const marketplace = JSON.parse(await readFile(join(root, ".claude-plugin/marketplace.json"), "utf8"));
  const listed = marketplace.plugins
    .flatMap((plugin) => plugin.skills)
    .map((path) => path.replace(/^\.\/skills\//, ""))
    .sort();
  assert.deepEqual(listed, skillNames);
});
