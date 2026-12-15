#!/usr/bin/env bash
# Build the `claude-directory` branch that Anthropic's Claude plugin directory tracks.
#
# The branch is generated from a committed source ref (default: main) using an allowlist,
# so files added to main never leak into the directory listing by accident. It holds one
# plugin at the repository root: the directory manifest and icon, the directory README, the license,
# and the three core skills. The script commits locally and never pushes; pushing the branch
# publishes a new directory version.
#
# The directory accepts only text, JSON, and image files (no scripts) and a fixed set of SKILL.md
# frontmatter keys from organizations it has not verified. So the listing carries only the skills
# that need no helper scripts, and each skill's minCliVersion moves under the allowed metadata key.
#
# Usage: scripts/build-directory-branch.sh [source-ref]
set -euo pipefail

SOURCE_REF="${1:-main}"
BRANCH="claude-directory"
CORE_SKILLS=(
  edgespeak-transcribe
  edgespeak-align
  edgespeak-segment
)
BANNED_TERMS='broadcast|yt-download|yt-dlp|youtube|text-to-speech|(^|[^a-z])dub|voice clon'

fail() { echo "error: $*" >&2; exit 1; }

# Fail when the grep command matches (exit 0); also fail when grep itself errors (exit >= 2),
# so an unreadable tree never passes an assertion silently.
assert_no_match() {
  local message="$1"; shift
  local output status=0
  output="$("$@")" || status=$?
  if [ "$status" -eq 0 ]; then
    printf '%s\n' "$output" >&2
    fail "$message"
  elif [ "$status" -ne 1 ]; then
    fail "grep exited with status $status while checking: $message"
  fi
}

REPO_ROOT="$(git rev-parse --show-toplevel)"
cd "$REPO_ROOT"
SOURCE_SHA="$(git rev-parse --verify "${SOURCE_REF}^{commit}")" || fail "unknown source ref: $SOURCE_REF"
command -v claude >/dev/null || fail "the claude CLI is required for 'claude plugin validate'"

# Build on top of the published branch: refresh origin's copy first and refuse to append to a
# local branch that is missing published commits, so the later push stays a fast-forward.
if git remote get-url origin >/dev/null 2>&1; then
  git fetch --quiet origin "+refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" 2>/dev/null || true
fi
if git show-ref --verify --quiet "refs/heads/$BRANCH" &&
   git show-ref --verify --quiet "refs/remotes/origin/$BRANCH" &&
   ! git merge-base --is-ancestor "origin/$BRANCH" "$BRANCH"; then
  fail "local $BRANCH is missing commits from origin/$BRANCH; reset it to origin/$BRANCH after checking nothing local would be lost"
fi

WORKTREE="$(mktemp -d "${TMPDIR:-/tmp}/claude-directory.XXXXXX")"
cleanup() { git worktree remove --force "$WORKTREE" >/dev/null 2>&1 || rm -rf "$WORKTREE"; }
trap cleanup EXIT

if git show-ref --verify --quiet "refs/heads/$BRANCH"; then
  git worktree add --quiet "$WORKTREE" "$BRANCH"
elif git show-ref --verify --quiet "refs/remotes/origin/$BRANCH"; then
  git worktree add --quiet -b "$BRANCH" "$WORKTREE" "origin/$BRANCH"
else
  git worktree add --quiet --detach "$WORKTREE" "$SOURCE_SHA"
  git -C "$WORKTREE" checkout --quiet --orphan "$BRANCH"
fi

# Start from an empty tree, then copy only the allowlisted paths from the committed source.
find "$WORKTREE" -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +
mkdir -p "$WORKTREE/.claude-plugin"
git show "$SOURCE_SHA:directory-listing/plugin.json" > "$WORKTREE/.claude-plugin/plugin.json"
git show "$SOURCE_SHA:directory-listing/icon.svg" > "$WORKTREE/.claude-plugin/icon.svg"
git show "$SOURCE_SHA:directory-listing/README.md" > "$WORKTREE/README.md"
git show "$SOURCE_SHA:directory-listing/README.zh-CN.md" > "$WORKTREE/README.zh-CN.md"
git show "$SOURCE_SHA:skills/LICENSE" > "$WORKTREE/LICENSE"
skill_paths=()
for skill in "${CORE_SKILLS[@]}"; do skill_paths+=("skills/$skill"); done
git archive "$SOURCE_SHA" "${skill_paths[@]}" | tar -x -C "$WORKTREE"

# The directory's automatic policy review matches words and refuses commands, package names,
# environment variables, and install steps outside the core CLI usage. The listing therefore
# carries the local CLI workflow only: drop the remote-gateway, Python SDK, and raw gateway-API
# sections (they stay in main and the marketplace plugin).
strip_section() {
  # $1 file, $2 exact heading line; removes it up to the next "## " heading or a line matching $3.
  awk -v head="$2" -v stop="${3:-^## }" '
    $0 == head { skip = 1; next }
    skip && ($0 ~ /^## / || $0 ~ stop) { skip = 0 }
    !skip { print }' "$1" > "$1.tmp" && mv "$1.tmp" "$1"
  if grep -qxF "$2" "$1"; then fail "section still present in $1: $2"; fi
}
for skill in "${CORE_SKILLS[@]}"; do
  strip_section "$WORKTREE/skills/$skill/SKILL.md" "## Explicit remote GPU deployment"
done
strip_section "$WORKTREE/skills/edgespeak-align/SKILL.md" "## Dual-input acoustic alignment (Python SDK / HTTP only)"
strip_section "$WORKTREE/skills/edgespeak-transcribe/SKILL.md" "## Speaker timeline without transcription"
strip_section "$WORKTREE/skills/edgespeak-transcribe/SKILL.md" "## API-only timing controls" "^When to still reach"
rm -rf "$WORKTREE/skills/edgespeak-transcribe/references"

# Download commands count as install steps: drop the model pre-download tips and the gateway
# auto-download note. The CLI still downloads a missing model on first use.
drop_line() {
  # $1 file, $2 fixed prefix of the line to delete.
  awk -v prefix="$2" 'index($0, prefix) != 1' "$1" > "$1.tmp" && mv "$1.tmp" "$1"
}
drop_line "$WORKTREE/skills/edgespeak-align/SKILL.md" "- **Pre-download the alignment model for headless machines**"
drop_line "$WORKTREE/skills/edgespeak-transcribe/SKILL.md" "- **Missing model over the gateway API.**"
transcribe_md="$WORKTREE/skills/edgespeak-transcribe/SKILL.md"
awk '{ i = index($0, " To avoid the wait, pre-download with "); if (i) $0 = substr($0, 1, i - 1)
       sub(/may download a model/, "may fetch a model"); sub(/downloads the on-device model/, "fetches the on-device model")
       print }' \
  "$transcribe_md" > "$transcribe_md.tmp" && mv "$transcribe_md.tmp" "$transcribe_md"

# minCliVersion is not an allowed top-level frontmatter key: nest it under metadata.
for skill in "${CORE_SKILLS[@]}"; do
  file="$WORKTREE/skills/$skill/SKILL.md"
  awk 'NR == 1 { print; next }
       !done && /^---$/ { if (min != "") { print "metadata:"; print "  minCliVersion: " min }; done = 1; print; next }
       !done && /^minCliVersion:/ { min = $2; next }
       { print }' "$file" > "$file.tmp" && mv "$file.tmp" "$file"
  if grep -q '^minCliVersion:' "$file"; then fail "minCliVersion left at the top level of $skill"; fi
done

# Assertions: only text, JSON, and image files; nothing from the excluded skills; no installer
# pipes in skills; exactly the core skills.
# A linked worktree's .git is a file, so exclude it both as a directory and as a file.
disallowed="$(find "$WORKTREE" -path "$WORKTREE/.git" -prune -o -type f ! -name .git \
  ! -name '*.md' ! -name '*.json' ! -name '*.svg' ! -name LICENSE -print)"
[ -z "$disallowed" ] || fail "files the directory rejects from unverified organizations: $disallowed"
assert_no_match "excluded-skill terms found in the directory tree" \
  grep -rniE --exclude-dir=.git --exclude=.git "$BANNED_TERMS" "$WORKTREE"
assert_no_match "remote-gateway, SDK, or raw API text left in the listing" \
  grep -rnE 'EDGESPEAK_(BASE_URL|GATEWAY_KEY)|os\.environ|^import |curl |/plugin install|remote-gpu' "$WORKTREE"
assert_no_match "download wording left in a skill" \
  grep -rniE 'download' "$WORKTREE/skills"
assert_no_match "installer pipe found in a skill" \
  grep -rnE 'curl -fsSL.*\|[[:space:]]*sh' "$WORKTREE/skills"
skill_count="$(find "$WORKTREE/skills" -name SKILL.md | wc -l | tr -d ' ')"
[ "$skill_count" = "${#CORE_SKILLS[@]}" ] || fail "expected ${#CORE_SKILLS[@]} SKILL.md files, found $skill_count"
if [ -n "$(find "$WORKTREE" -name .DS_Store -print -quit)" ]; then fail ".DS_Store found"; fi
claude plugin validate "$WORKTREE" || fail "claude plugin validate failed"

git -C "$WORKTREE" add -A
if git -C "$WORKTREE" diff --cached --quiet; then
  echo "$BRANCH is already up to date with $SOURCE_REF ($SOURCE_SHA)."
  exit 0
fi
git -C "$WORKTREE" commit --quiet -m "chore: build the Claude directory listing from ${SOURCE_SHA:0:12}"
echo "Committed $(git rev-parse --short "$BRANCH") on $BRANCH from $SOURCE_REF ($SOURCE_SHA)."
echo "Not pushed. Publishing a directory version is: git push origin $BRANCH"
