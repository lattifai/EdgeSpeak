---
name: edgespeak-name-speakers
version: 0.5.0
description: Resolve anonymous speaker_N labels in an EdgeSpeak diarized transcript to evidence-backed real names using structured evidence graphs, public metadata, optional encrypted EdgeSpeak voiceprint matching, and a local loopback review UI, while preserving original cluster IDs and protecting brief inserts or audience voices from false attribution.
---

# EdgeSpeak Name Speakers

Turn an existing diarized transcript from anonymous labels into a traceable named copy. This is an **identity-enrichment step**, not speaker diarization: `edgespeak-transcribe --diarize` decides which voice spoke each segment, while this skill combines metadata extraction, structured transcript evidence, deterministic guards, optional encrypted EdgeSpeak voiceprint matching, and human review to associate voice clusters with real people.

## Inputs to confirm

- The diarized EdgeSpeak JSON. If only media is available, first use `edgespeak-transcribe --diarize -o transcript.json`.
- The best available participant metadata: a user-confirmed roster, official episode/show notes, chapters, or public channel/video metadata JSON.
- Optionally, a running EdgeSpeak Gateway (`http://127.0.0.1:1118` or HTTPS remote gateway + `EDGESPEAK_GATEWAY_KEY`) when matching or saving long-term encrypted speaker voiceprint profiles. Never store a second unencrypted biometric database on disk.
- A new output path, normally `<stem>.named.json`. Never overwrite the anonymous master transcript.

If the agent cannot access the source page, ask the user to paste its title, description, and participant roster. Do not download the media merely to obtain metadata; for a video-platform source, use a metadata-only flow from a media-acquisition skill, if one is installed, when needed.

## Workflow

### 1. Validate the master transcript

The input must have a `segments` array and every segment must contain `speaker` with either an anonymous string such as `speaker_0` or `null`. If no speaker keys exist, stop and request a diarized JSON; naming a plain transcript would be guesswork.

### 2. Extract metadata, inspect evidence, and run the solver / voiceprint pipeline

Normalize source metadata before reading a long transcript. The bundled CLI supports the full staged workflow:

- `extract-meta <metadata.json>`: extract a clean candidate roster (handles `<Org>'s <Name>`, `<Role> <Name>`, `@handles`, host lists, `joins` lists, chapters, and filters non-person prose nouns).
- `inspect <transcript.json> [--roster ... | --candidate ...]`: produce `candidate_evidence`, `evidence_packet` (`score_matrix`, `exclusion_matrix`), `cluster_diagnostics` (`high_insert`, `high_audience`, `low`), ASR phonetic alias matches, and `speaker_leads`.
- `solve <transcript.json> [--metadata ... | --roster ...]`: run deterministic evidence-graph resolution.
- `run <transcript.json> [--metadata ...] [--roster ...] [--gateway-url ...] [--voiceprint-matches ...] [--emit-prompt]`: combine metadata extraction, evidence inspection, optional EdgeSpeak Gateway `/v1/speaker/name` or `/v1/speaker/profiles` context, deterministic resolution, and compact LLM prompt payload generation in one command.
- `review <transcript.json> [--inspection ...] [--prediction ...] [--media ...] [--gateway-url ...]`: launch the local loopback review UI (`speaker_review_ui.py`) bound to `127.0.0.1` with session token protection, HTTP Range audio excerpt playback, prediction/role editing, atomic `.named.json` export, and optional encrypted profile updates/enrollment through the EdgeSpeak Gateway API.

```json
{
  "speakers": [
    {
      "name": "Joon Sung Park",
      "role": "guest",
      "kind": "person",
      "aliases": ["June"]
    },
    {
      "name": "Sonya Huang",
      "role": "host",
      "kind": "person",
      "aliases": []
    }
  ]
}
```

`name` is required. `role`, `affiliation`, `kind`, and `aliases` are optional. Use `kind` to distinguish a person from a synthetic/production voice such as `ChatGPT`, `Intro`, or `Narrator`; do not force every anonymous cluster to be a person. Add an ASR spelling to `aliases` only when it is observed in the transcript or confirmed by source metadata. The canonical `name` remains the authoritative spelling.

Resolve this skill's installed directory as `<skill-dir>`, then create the compact evidence view with the roster in the same pass:

```bash
python3 <skill-dir>/scripts/speaker_names.py inspect /path/to/transcript.json \
  --roster /path/to/participants.json \
  > /path/to/transcript.speaker-evidence.json
```

For a quick roster without roles or aliases, repeat `--candidate 'Full Name'` instead. The report includes:

- per-label speaking/turn/question-like statistics and representative samples;
- the opening dialogue and self-introduction/address candidates;
- full-transcript occurrences of every roster name and alias;
- the nearest different-speaker segment before and after every occurrence;
- strong/medium/weak match counts, shared name parts omitted from matching, and
  same-role ambiguity risks;
- conservative candidate-to-label `speaker_lead` scores derived from
  self-introductions, opening direct addresses, introductions, and repeated
  named-question responses;
- unattributed counts and roster candidates with no textual mention.

This directly exposes patterns such as “host names Ari, then `speaker_1` answers” without requiring a blind scan through hundreds of segments. A mention plus its neighboring speaker is still a lead, not proof: an introduction may name several people before anyone answers. Compare multiple occurrences and the actual response content.

The report does not modify the transcript. Do not overwrite an existing report without the user's approval. If a canonical name has no matches because ASR rendered it differently, add the observed rendering as an alias and rerun **inspect only**; transcription does not need to run again.

Read each candidate's `match_details`, `match_summary`, and `risks` before drawing a conclusion. A full canonical name or confirmed alias is a strong lexical match, a family name is medium, and another name part is weak. A self-introduction promotes the matched occurrence to strong evidence. Shared name parts such as `David` in a roster containing both `David Friedberg` and `David Sacks` are omitted because they cannot distinguish the candidates. The report flags `shared_roster_name_parts`, `same_role_candidates`, `partial_name_only`, `weak_name_parts_only`, and `no_text_matches`; these are decision warnings, not identity predictions. A partial-name-only match can also be an ordinary word, so it must never assign a label by itself.

Use `speaker_lead` to prioritize the next passages to audit. It scores all matching segments even when `--mentions-per-candidate` limits the displayed examples. Self-introductions point to the current label; a name used as an opening direct address, in an introduction, or in a named question points to the next different-speaker turn. A single named question is deliberately below the proposal threshold; it must repeat consistently or agree with stronger evidence. If two candidates lead to the same anonymous label, both leads are blocked with `speaker_lead_collision`. A surviving lead is structured evidence, not permission to skip the surrounding transcript or the confidence rules below.

Start with the top-level `speaker_leads` summary, then open the matching candidate's event list and surrounding turns. The summary also exposes blocked collisions so they cannot disappear inside a long report.

For a short transcript, also read every segment. For a long transcript, inspect additional passages around direct address, introductions, job/company references, and speaker switches only where the report leaves ambiguity.

Rank evidence in this order:

1. The user's explicit identification of a label or voice.
2. A self-introduction or unambiguous direct address in the transcript.
3. Official source metadata, show notes, chapters, or an on-page participant list.
4. Multiple transcript details matching a candidate's role, affiliation, or biography.
5. Conversation-role heuristics such as host/guest turn patterns.

Metadata can establish who participated, but it cannot assign labels by itself when several candidates remain possible. The report's speaking share and question-like rate help test a known `host`/`guest` role, but do not establish identity. Long-form guests often dominate speaking time while panelists may have similar shares; apparent gender, accent, pitch, label order, and “the host usually speaks first” are never sufficient identity evidence.

Apply a strict ambiguity gate when two or more candidates have the same role. Do not distinguish them using topic familiarity, speaking share, conversational style, or expected panel order alone. Unless each inferred mapping has a self-identification, an unambiguous direct response, or another candidate-specific signal, leave those labels unresolved. One-to-one elimination is acceptable only when every other mapping is independently confirmed, the roster is known to be exhaustive, label and participant counts agree, and there are no extra guest, audience, narrator, clip, or production clusters. Otherwise elimination is still a guess. A biographical signal must be distinctive to the candidate and corroborated; generic subject expertise is not enough.

Use the name spelling from an authoritative source. ASR may render a name phonetically (`June` instead of `Joon`); use the rendering only as a search alias, not as the output name.

### 3. Protection gates, negative self-exclusion, and voiceprint fusion

Before writing or accepting any name mapping, enforce these mandatory gates (also enforced post-LLM by `verify_and_ground_prediction`):

1. **Non-Principal Protection (`insert` / `audience` / `mixed`)**: Short isolated intros/outros/promos/clips (`risk_label="high_insert"`) and late sparse Q&A clusters (`risk_label="high_audience"`) must default to `role="insert"|"audience"`, `identity_status="protected"`, `display_name=null`. Only direct self-identification or overwhelming direct evidence (`score >= 8`) may override a structural risk flag.
2. **Brief Unflagged Cluster Guard**: Clusters under 15 seconds and at most 2 turns stay unresolved unless backed by strong direct evidence (`score >= 8`), preventing passing mentions or secondary voices from absorbing a principal speaker's name.
3. **Negative Self-Exclusion**: If `speaker_X` introduces or directly addresses `Candidate Y` (`exclusion_matrix[speaker_X][Y] > 0`), exclude `speaker_X` from being `Y` unless contradicted by explicit self-introduction.
4. **Zero-Guessing Ambiguity Gate**: Same-role ambiguity without candidate-specific direct address, self-introduction, bio-ownership, role-matched elimination with zero contradictions, or verified voiceprint evidence must remain `unresolved`.
5. **Encrypted Voiceprint Fusion**: When connected to EdgeSpeak Gateway (`POST /v1/speaker/identify` / `/v1/speaker/profiles`), high-confidence standalone voiceprint matches or medium-confidence channel/LLM-corroborated matches can pre-ground clusters and sync aliases/affiliation/channels back to EdgeSpeak's encrypted `speaker-profiles.enc` store (or `edgespeak-cli speakers ...` / Desktop `Speakers` tab). Auto-enrollment into persistent profiles is permitted **only** when `identity_status="confirmed"` and `risk_label="low"`.

Audit every label in a compact table with `speaker ID`, proposed name, role, confidence (`confirmed` / `strong` / `unresolved` / `protected`), and concrete evidence before writing.

If one anonymous label appears to contain two different people, or one person is split across multiple labels without a defensible merge, report a diarization/clustering problem. Identity naming cannot repair it; rerun diarization with a known speaker-count hint through the supported MCP/API path described in `edgespeak-transcribe` when appropriate.

### 4. Write a named copy

Apply only confirmed or accepted strong mappings:

```bash
python3 <skill-dir>/scripts/speaker_names.py apply /path/to/transcript.json \
  -o /path/to/transcript.named.json \
  --map 'speaker_0=Joon Sung Park' \
  --map 'speaker_1=Sonya Huang'
```

The helper refuses to overwrite files and rejects labels absent from the input. In the named copy it:

- replaces mapped `segments[].speaker` values with the real name;
- adds `segments[].speaker_id` with the original anonymous label for every attributed segment;
- adds a top-level `speaker_mapping` object;
- preserves text, timing, words, usage, `null` speakers, and unresolved labels.

The result is enriched EdgeSpeak JSON, not the original `diarized_json` wire shape. Consumers that require the exact API response should use the anonymous master plus `speaker_mapping` separately.

### 5. Verify the result

- Read the helper's `mapped_segment_counts` and `unresolved_speakers` summary.
- Compare the named copy's text, segment count, timestamps, word arrays, and usage with the master; only identity fields should differ.
- Review at least the first and last occurrence of every mapped speaker and any identity-clue segment.
- Report unresolved labels honestly. Do not silently omit them from the deliverable.

The bundled helper tests run with:

```bash
python3 -m unittest discover -s <skill-dir>/scripts -p 'test_*.py'
```

## Cross-file and privacy boundaries

- `speaker_0` is local to one media file. Never reuse a mapping across episodes based on label number.
- Do not identify someone from voice similarity unless an EdgeSpeak Gateway (`--gateway-url` / `edgespeak-cli` / Python SDK) produces a verified match against EdgeSpeak's encrypted profile store (`speaker-profiles.enc`). All voiceprint templates stay inside EdgeSpeak's encrypted store; never create a second plaintext embedding database.
- Local transcript inspection and the `127.0.0.1` review server run entirely offline on-device. Fetching external video-platform metadata or connecting to a remote HTTPS EdgeSpeak gateway are explicit actions; announce when used.
- Source URLs, titles, and public rosters are metadata. Cookies, private meeting links, access tokens, and private participant details are sensitive: never print, persist in reports, or commit them.
