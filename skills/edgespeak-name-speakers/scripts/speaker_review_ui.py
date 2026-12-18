"""Local loopback web review & voiceprint metadata adjustment UI for edgespeak-name-speakers."""

from __future__ import annotations

import argparse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable
import unicodedata
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import Request, urlopen
import webbrowser


_FORBIDDEN_SEGMENT_CHARS = ("/", "\\", "?", "#", "%")
_IDENTITY_EDGE_TRIM_RE = re.compile(r"^[\s\ufeff\u0085\u001c-\u001f]+|[\s\ufeff\u0085\u001c-\u001f]+$")


def _normalize_identity_key(value: Any) -> str:
    return _IDENTITY_EDGE_TRIM_RE.sub("", unicodedata.normalize("NFKC", str(value or ""))).lower()


def _validate_id(value: Any, label: str = "profile_id") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    if (
        value in {".", ".."}
        or ".." in value
        or any(ch in value for ch in _FORBIDDEN_SEGMENT_CHARS)
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError(f"{label} contains forbidden characters")
    return value


def validate_gateway_url(raw_url: str | None) -> str | None:
    """Validate and normalize the EdgeSpeak Gateway base URL (loopback HTTP or HTTPS only)."""
    if not raw_url:
        return None
    url = raw_url.strip().rstrip("/")
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"invalid gateway URL: {raw_url}")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("gateway URL must not contain embedded credentials, queries, or fragments")
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "http" and host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("plaintext http gateway URL is restricted to loopback hosts")
    if url.endswith("/v1"):
        url = url[:-3]
    return url


class GatewayApiClient:
    """Thin stdlib HTTP client wrapping EdgeSpeak Gateway speaker endpoints."""

    def __init__(self, base_url: str | None, gateway_key: str | None = None, timeout: float = 15.0):
        self.base_url = validate_gateway_url(base_url)
        self.gateway_key = gateway_key
        self.timeout = timeout

    @property
    def enabled(self) -> bool:
        return self.base_url is not None

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.gateway_key:
            headers["Authorization"] = f"Bearer {self.gateway_key}"
        if extra:
            headers.update(extra)
        return headers

    def request_json(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.base_url:
            raise RuntimeError("EdgeSpeak gateway URL is not configured")
        url = f"{self.base_url}{path}"
        data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers = self._headers({"Content-Type": "application/json"} if body is not None else None)
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"gateway HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"gateway connection failed: {exc.reason}") from exc

    def upload_reference_wav(
        self,
        profile_id: str,
        wav_bytes: bytes,
        *,
        filename: str = "reference.wav",
        model: str | None = None,
        source_episode_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.base_url:
            raise RuntimeError("EdgeSpeak gateway URL is not configured")
        pid = _validate_id(profile_id, "profile_id")
        boundary = f"----EdgeSpeakBoundary{secrets.token_hex(12)}"
        parts: list[bytes] = []

        def add_field(name: str, val: str) -> None:
            parts.append(
                (
                    f"--{boundary}\r\n"
                    f'Content-Disposition: form-data; name="{name}"\r\n\r\n'
                    f"{val}\r\n"
                ).encode("utf-8")
            )

        if model:
            add_field("model", model)
        if source_episode_id:
            add_field("source_episode_id", source_episode_id)
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
                f"Content-Type: audio/wav\r\n\r\n"
            ).encode("utf-8")
            + wav_bytes
            + b"\r\n"
            + f"--{boundary}--\r\n".encode("utf-8")
        )
        payload = b"".join(parts)
        req = Request(
            f"{self.base_url}/v1/speaker/profiles/{pid}/references",
            data=payload,
            headers=self._headers({"Content-Type": f"multipart/form-data; boundary={boundary}"}),
            method="POST",
        )
        try:
            with urlopen(req, timeout=max(self.timeout, 30.0)) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"gateway HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"gateway connection failed: {exc.reason}") from exc

    def list_profiles(self) -> list[dict[str, Any]]:
        if not self.base_url:
            return []
        res = self.request_json("GET", "/v1/speaker/profiles")
        return list(res.get("profiles") or [])

    def create_profile(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self.request_json("POST", "/v1/speaker/profiles", payload)

    def update_profile(self, profile_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        pid = _validate_id(profile_id, "profile_id")
        return self.request_json("POST", f"/v1/speaker/profiles/{pid}", payload)

    def identify(self, embedding: list[float], *, channel: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"embedding": embedding}
        if channel:
            body["channel"] = channel
        return self.request_json("POST", "/v1/speaker/identify", body)


def extract_wav_clip(media_path: Path, start_sec: float, end_sec: float) -> bytes:
    """Extract a transient 16 kHz mono WAV clip into memory for Gateway upload (never stored on disk)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg is required to extract non-WAV speaker clips for voiceprint enrollment")
    start = max(0.0, float(start_sec))
    dur = max(1.0, min(30.0, float(end_sec) - start))
    proc = subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            "-t",
            f"{dur:.3f}",
            "-i",
            str(media_path),
            "-ac",
            "1",
            "-ar",
            "16000",
            "-f",
            "wav",
            "pipe:1",
        ],
        capture_output=True,
        timeout=30,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace").strip() or "ffmpeg clip extraction failed")
    return proc.stdout


def apply_speaker_mappings(
    master_transcript: dict[str, Any],
    mappings: dict[str, str],
) -> dict[str, Any]:
    """Build enriched named transcript while preserving original speaker_id and unmapped labels."""
    segments = []
    mapped_counts: dict[str, int] = {}
    unresolved: set[str] = set()
    for seg in master_transcript.get("segments", []):
        copy = dict(seg)
        spk = copy.get("speaker")
        if spk is not None:
            copy["speaker_id"] = spk
            target = mappings.get(spk)
            if target:
                copy["speaker"] = target
                mapped_counts[spk] = mapped_counts.get(spk, 0) + 1
            else:
                unresolved.add(spk)
        segments.append(copy)
    out = dict(master_transcript)
    out["segments"] = segments
    out["speaker_mapping"] = dict(sorted(mappings.items()))
    out["mapped_segment_counts"] = dict(sorted(mapped_counts.items()))
    out["unresolved_speakers"] = sorted(unresolved)
    return out


def _safe_json_for_script(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>EdgeSpeak Speaker Review</title>
<style>
  :root {
    --bg: #f6f7f9; --surface: #ffffff; --surface2: #f0f2f5;
    --ink: #111318; --ink2: #4a5260; --line: #d9dee7;
    --accent: #1d4ed8; --accent-soft: #e8efff; --ok: #047857;
    --warn: #b45309; --danger: #b91c1c;
  }
  @media (prefers-color-scheme: dark) {
    :root {
      --bg: #0e1116; --surface: #161b22; --surface2: #1f2630;
      --ink: #e6edf3; --ink2: #9aa6b8; --line: #2d3644;
      --accent: #60a5fa; --accent-soft: #172554; --ok: #34d399;
      --warn: #fbbf24; --danger: #f87171;
    }
  }
  * { box-sizing: border-box; }
  body { margin: 0; font: 14px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: var(--bg); color: var(--ink); }
  header { position: sticky; top: 0; z-index: 10; background: var(--surface); border-bottom: 1px solid var(--line); padding: 12px 20px; display: flex; flex-wrap: wrap; align-items: center; gap: 12px; }
  header h1 { font-size: 16px; margin: 0; }
  .pill { font-size: 12px; padding: 3px 9px; border-radius: 999px; background: var(--surface2); color: var(--ink2); border: 1px solid var(--line); }
  .pill.ok { color: var(--ok); border-color: var(--ok); }
  .pill.warn { color: var(--warn); border-color: var(--warn); }
  .spacer { margin-left: auto; }
  button { font: inherit; padding: 6px 12px; border-radius: 8px; border: 1px solid var(--line); background: var(--surface); color: var(--ink); cursor: pointer; }
  button.primary { background: var(--accent); color: #fff; border-color: transparent; font-weight: 600; }
  button:disabled { opacity: 0.5; cursor: default; }
  main { max-width: 1120px; margin: 18px auto; padding: 0 18px 60px; display: grid; gap: 14px; }
  .player-bar { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 12px 16px; display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .card { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; padding: 14px 16px; display: grid; gap: 10px; }
  .card-head { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
  .spk-id { font-weight: 700; font-family: ui-monospace, SFMono-Regular, monospace; padding: 2px 8px; border-radius: 6px; background: var(--accent-soft); color: var(--accent); }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 8px; }
  label { display: grid; gap: 3px; font-size: 12px; color: var(--ink2); }
  input, select, textarea { font: inherit; color: var(--ink); background: var(--surface2); border: 1px solid var(--line); border-radius: 7px; padding: 6px 8px; width: 100%; }
  .samples { display: grid; gap: 6px; }
  .sample { font-size: 13px; background: var(--surface2); border-radius: 8px; padding: 7px 10px; display: flex; gap: 8px; align-items: flex-start; }
  .ts { font-family: ui-monospace, monospace; font-size: 12px; color: var(--accent); cursor: pointer; white-space: nowrap; }
  .clues { font-size: 12px; color: var(--ink2); }
  .toast { font-size: 13px; color: var(--ok); font-weight: 500; }
</style>
</head>
<body>
<header>
  <h1>EdgeSpeak Speaker Review</h1>
  <span class="pill" id="ep-title"></span>
  <span class="pill" id="gw-status"></span>
  <span class="spacer"></span>
  <span class="toast" id="status-msg"></span>
  <button class="primary" id="save-btn">Save Named Transcript</button>
</header>
<main>
  <div class="player-bar" id="player-bar" style="display:none">
    <strong>Audio:</strong>
    <audio id="audio" controls preload="metadata" style="flex:1;min-width:240px"></audio>
    <span id="clip-label" class="clues"></span>
  </div>
  <div id="cards"></div>
</main>
<script id="review-state" type="application/json">__STATE_JSON__</script>
<script>
const STATE = JSON.parse(document.getElementById("review-state").textContent);
const TOKEN = STATE.token;
const audioEl = document.getElementById("audio");
if (STATE.has_media) {
  document.getElementById("player-bar").style.display = "flex";
  audioEl.src = "/audio?token=" + encodeURIComponent(TOKEN);
}
document.getElementById("ep-title").textContent = STATE.transcript_name || "transcript.json";
const gwBadge = document.getElementById("gw-status");
if (STATE.gateway_connected) {
  gwBadge.textContent = "Gateway Connected (" + STATE.profiles.length + " profiles)";
  gwBadge.classList.add("ok");
} else {
  gwBadge.textContent = STATE.gateway_url ? "Gateway Offline (Transcript-Only Mode)" : "Transcript-Only Mode";
  gwBadge.classList.add("warn");
}

function playAt(startSec, label) {
  if (!STATE.has_media) return;
  audioEl.currentTime = Math.max(0, Number(startSec) || 0);
  document.getElementById("clip-label").textContent = label || "";
  void audioEl.play().catch(() => {});
}

async function apiPost(path, payload) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Review-Token": TOKEN },
    body: JSON.stringify(payload),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || ("HTTP " + res.status));
  return data;
}

function setMsg(text, isErr = false) {
  const el = document.getElementById("status-msg");
  el.textContent = text;
  el.style.color = isErr ? "var(--danger)" : "var(--ok)";
}

function normalizeIdentityKey(v) {
  return String(v || "").normalize("NFKC").replace(/^[\\s\\uFEFF\\u0085\\u001c-\\u001f]+|[\\s\\uFEFF\\u0085\\u001c-\\u001f]+$/g, "").toLowerCase();
}
let profileSaveQueue = Promise.resolve();
const cardSyncCallbacks = [];

function render() {
  cardSyncCallbacks.length = 0;
  const root = document.getElementById("cards");
  root.innerHTML = "";
  const speakers = STATE.inspection.speakers || {};
  const diag = STATE.inspection.cluster_diagnostics || {};
  const predictions = (STATE.prediction && STATE.prediction.speakers) || {};
  const vpMatches = STATE.voiceprint_matches || {};

  for (const spkId of Object.keys(speakers).sort()) {
    const info = speakers[spkId];
    const d = diag[spkId] || {};
    const pred = predictions[spkId] || (predictions[spkId] = { role: "unknown", identity_status: "unresolved", display_name: null });
    const card = document.createElement("section");
    card.className = "card";

    const head = document.createElement("div");
    head.className = "card-head";
    head.innerHTML = `<span class="spk-id">${spkId}</span>
      <span class="pill">${Number(info.speaking_seconds || 0).toFixed(1)}s · ${info.turn_count || 0} turns</span>
      <span class="pill">risk: ${d.risk_label || "low"}</span>`;
    card.appendChild(head);

    const grid = document.createElement("div");
    grid.className = "grid";

    const nameInput = document.createElement("input");
    nameInput.value = pred.display_name || "";
    nameInput.placeholder = "Leave empty if unresolved / protected";
    nameInput.addEventListener("input", () => {
      const v = nameInput.value.trim();
      pred.display_name = v || null;
      if (v && (pred.identity_status === "unresolved" || pred.identity_status === "protected")) {
        pred.identity_status = "confirmed";
        statusSelect.value = "confirmed";
      }
    });

    const roleSelect = document.createElement("select");
    for (const r of ["host", "guest", "person", "insert", "audience", "mixed", "unknown"]) {
      const opt = document.createElement("option");
      opt.value = r; opt.textContent = r;
      if ((pred.role || "unknown") === r) opt.selected = true;
      roleSelect.appendChild(opt);
    }
    roleSelect.addEventListener("change", () => {
      pred.role = roleSelect.value;
      if (["insert", "audience", "mixed"].includes(pred.role)) {
        pred.display_name = null; nameInput.value = "";
        pred.identity_status = "protected"; statusSelect.value = "protected";
        if (typeof card._syncProfileFields === "function") {
          card._syncProfileFields("");
        }
      }
    });

    const statusSelect = document.createElement("select");
    for (const st of ["confirmed", "strong", "unresolved", "protected"]) {
      const opt = document.createElement("option");
      opt.value = st; opt.textContent = st;
      if ((pred.identity_status || "unresolved") === st) opt.selected = true;
      statusSelect.appendChild(opt);
    }
    statusSelect.addEventListener("change", () => {
      pred.identity_status = statusSelect.value;
      if (["unresolved", "protected"].includes(pred.identity_status)) {
        pred.display_name = null; nameInput.value = "";
        if (typeof card._syncProfileFields === "function") {
          card._syncProfileFields("");
        }
      }
    });

    for (const [lbl, el] of [["Display Name", nameInput], ["Role", roleSelect], ["Status", statusSelect]]) {
      const wrap = document.createElement("label");
      wrap.textContent = lbl;
      wrap.appendChild(el);
      grid.appendChild(wrap);
    }
    card.appendChild(grid);

    const vpButtons = [];
    const matches = vpMatches[spkId] || [];
    if (matches.length > 0) {
      const mRow = document.createElement("div");
      mRow.className = "clues";
      mRow.textContent = "Voiceprint candidates: ";
      for (const m of matches.slice(0, 3)) {
        const b = document.createElement("button");
        b.textContent = `${m.name} (${Number(m.score || 0).toFixed(3)})`;
        b.style.marginRight = "6px";
        b.addEventListener("click", () => {
          nameInput.value = m.name;
          pred.display_name = m.name;
          pred.identity_status = "confirmed";
          statusSelect.value = "confirmed";
          if (typeof card._syncProfileFields === "function") {
            card._syncProfileFields(m.name);
          }
        });
        vpButtons.push(b);
        mRow.appendChild(b);
      }
      card.appendChild(mRow);
    }

    if (STATE.gateway_connected) {
      const profRow = document.createElement("div");
      profRow.className = "grid";
      const affIn = document.createElement("input");
      affIn.placeholder = "Affiliation (e.g. Anthropic)";
      const alIn = document.createElement("input");
      alIn.placeholder = "Aliases (comma-separated)";
      const chIn = document.createElement("input");
      chIn.placeholder = "Channels (comma-separated)";
      const matchProfile = (targetName) => {
        const key = normalizeIdentityKey(targetName);
        return key ? STATE.profiles.find(p => p.name && normalizeIdentityKey(p.name) === key) : undefined;
      };
      const hasVpSource = Boolean((STATE.speaker_voiceprint_available || {})[spkId] || STATE.has_media);
      const draftsByIdentity = new Map();
      let activeIdentityKey = normalizeIdentityKey(nameInput.value);
      let dirtyFields = { affiliation: false, aliases: false, channels: false };
      const hasAnyDirty = () => dirtyFields.affiliation || dirtyFields.aliases || dirtyFields.channels;
      let saveSeq = 0;

      const labelForBtn = (matched) => matched
        ? (hasVpSource ? "Update / Add Clip to Profile" : "Update Profile Metadata")
        : (hasVpSource ? "Save Voiceprint to EdgeSpeak" : "Save Metadata to EdgeSpeak");

      const loadFieldsForKey = (key, fields = ["affiliation", "aliases", "channels"]) => {
        const draft = (key && fields.length === 3 && draftsByIdentity.has(key)) ? draftsByIdentity.get(key) : null;
        const matched = matchProfile(key);
        if (fields.includes("affiliation")) {
          if (draft && draft.dirty && draft.dirty.affiliation) {
            affIn.value = draft.affiliation;
            dirtyFields.affiliation = true;
          } else {
            affIn.value = matched ? (matched.affiliation || "") : "";
            dirtyFields.affiliation = false;
          }
        }
        if (fields.includes("aliases")) {
          if (draft && draft.dirty && draft.dirty.aliases) {
            alIn.value = draft.aliases;
            dirtyFields.aliases = true;
          } else {
            alIn.value = matched ? (matched.aliases || []).join(", ") : "";
            dirtyFields.aliases = false;
          }
        }
        if (fields.includes("channels")) {
          if (draft && draft.dirty && draft.dirty.channels) {
            chIn.value = draft.channels;
            dirtyFields.channels = true;
          } else {
            chIn.value = matched ? (matched.channels || []).join(", ") : "";
            dirtyFields.channels = false;
          }
        }
      };

      const syncProfileFields = (targetName) => {
        const nextKey = normalizeIdentityKey(targetName);
        if (nextKey !== activeIdentityKey) {
          if (activeIdentityKey && hasAnyDirty()) {
            draftsByIdentity.set(activeIdentityKey, {
              affiliation: affIn.value,
              aliases: alIn.value,
              channels: chIn.value,
              dirty: { ...dirtyFields },
            });
          }
          activeIdentityKey = nextKey;
          loadFieldsForKey(nextKey);
        }
        enrollBtn.textContent = labelForBtn(matchProfile(targetName));
      };
      affIn.addEventListener("input", () => { dirtyFields.affiliation = true; });
      alIn.addEventListener("input", () => { dirtyFields.aliases = true; });
      chIn.addEventListener("input", () => { dirtyFields.channels = true; });
      nameInput.addEventListener("input", () => syncProfileFields(nameInput.value.trim()));
      const existing = matchProfile(pred.display_name);
      if (existing) {
        affIn.value = existing.affiliation || "";
        alIn.value = (existing.aliases || []).join(", ");
        chIn.value = (existing.channels || []).join(", ");
      }
      for (const [lbl, el] of [["Affiliation", affIn], ["Aliases", alIn], ["Channels", chIn]]) {
        const wrap = document.createElement("label"); wrap.textContent = lbl; wrap.appendChild(el); profRow.appendChild(wrap);
      }
      const enrollBtn = document.createElement("button");
      enrollBtn.textContent = labelForBtn(existing);
      const setCardControlsDisabled = (disabled) => {
        for (const el of [nameInput, roleSelect, statusSelect, affIn, alIn, chIn, enrollBtn, ...vpButtons]) {
          el.disabled = disabled;
        }
      };
      const refreshIfClean = () => {
        const curKey = normalizeIdentityKey(nameInput.value);
        const cleanFields = ["affiliation", "aliases", "channels"].filter(f => !dirtyFields[f]);
        if (cleanFields.length > 0) loadFieldsForKey(curKey, cleanFields);
        enrollBtn.textContent = labelForBtn(matchProfile(nameInput.value));
      };
      cardSyncCallbacks.push(refreshIfClean);
      enrollBtn.addEventListener("click", () => {
        const targetName = nameInput.value.trim();
        if (!targetName) return setMsg("Set a display name before saving profile.", true);
        const mySeq = ++saveSeq;
        setCardControlsDisabled(true);
        const sample = (info.samples || [])[0] || {};
        const run = async () => {
          // Read current metadata inputs at dequeue time so an earlier queued save for the same
          // identity can refresh unedited fields on this card before sending the update payload.
          const payload = {
            speaker_id: spkId,
            name: targetName,
            affiliation: affIn.value.trim() || null,
            aliases: alIn.value.split(",").map(s => s.trim()).filter(Boolean),
            channels: chIn.value.split(",").map(s => s.trim()).filter(Boolean),
            start: sample.start || 0,
            end: sample.end || ((sample.start || 0) + 12),
          };
          const res = await apiPost("/api/profile/enroll", payload);
          if (res.profiles) {
            STATE.profiles = res.profiles;
            for (const fn of cardSyncCallbacks) fn();
          }
          const savedKey = normalizeIdentityKey(targetName);
          draftsByIdentity.delete(savedKey);
          if (mySeq === saveSeq && normalizeIdentityKey(nameInput.value) === savedKey) {
            dirtyFields = { affiliation: false, aliases: false, channels: false };
            loadFieldsForKey(savedKey);
            enrollBtn.textContent = labelForBtn(matchProfile(targetName));
          }
          setMsg(
            res.enrolled_voiceprint
              ? "Saved voiceprint profile for " + targetName
              : "Saved speaker metadata (no audio/embedding attached) for " + targetName
          );
        };
        const queued = profileSaveQueue.then(run, run);
        profileSaveQueue = queued.catch(() => {});
        queued.catch(err => setMsg(err.message, true)).finally(() => {
          setCardControlsDisabled(false);
        });
      });
      profRow.appendChild(enrollBtn);
      card.appendChild(profRow);
      card._syncProfileFields = syncProfileFields;
    }

    const samplesDiv = document.createElement("div");
    samplesDiv.className = "samples";
    for (const sm of (info.samples || []).slice(0, 3)) {
      const row = document.createElement("div");
      row.className = "sample";
      const ts = document.createElement("span");
      ts.className = "ts";
      ts.textContent = `[${Number(sm.start || 0).toFixed(1)}s]`;
      ts.addEventListener("click", () => playAt(sm.start || 0, `${spkId} @ ${Number(sm.start || 0).toFixed(1)}s`));
      const txt = document.createElement("span");
      txt.textContent = sm.text || "";
      row.append(ts, txt);
      samplesDiv.appendChild(row);
    }
    card.appendChild(samplesDiv);
    root.appendChild(card);
  }
}

document.getElementById("save-btn").addEventListener("click", async () => {
  const btn = document.getElementById("save-btn");
  btn.disabled = true;
  try {
    const out = await apiPost("/api/save", { prediction: STATE.prediction });
    setMsg("Saved named transcript -> " + out.output_path);
  } catch (err) {
    setMsg(err.message, true);
  } finally {
    btn.disabled = false;
  }
});

render();
</script>
</body>
</html>
"""


class ReviewAppState:
    """In-memory state for a single local speaker review session."""

    def __init__(
        self,
        *,
        transcript_path: Path,
        output_path: Path,
        master_transcript: dict[str, Any],
        inspection: dict[str, Any],
        prediction: dict[str, Any],
        media_path: Path | None = None,
        gateway: GatewayApiClient | None = None,
        voiceprint_matches: dict[str, Any] | None = None,
        embeddings_by_speaker: dict[str, list[float]] | None = None,
        token: str | None = None,
        save_callback: Callable[[Path, dict[str, Any]], None] | None = None,
    ):
        self.transcript_path = transcript_path.resolve()
        self.output_path = output_path.resolve()
        self.master_transcript = master_transcript
        self.inspection = inspection
        self.prediction = prediction
        self.media_path = media_path.resolve() if media_path and media_path.exists() else None
        self.gateway = gateway or GatewayApiClient(None)
        self.voiceprint_matches = voiceprint_matches or {}
        self.embeddings_by_speaker = embeddings_by_speaker or {}
        self.token = token or secrets.token_urlsafe(24)
        self.save_callback = save_callback

    def public_state(self) -> dict[str, Any]:
        profiles: list[dict[str, Any]] = []
        gateway_connected = False
        if self.gateway.enabled:
            try:
                profiles = self.gateway.list_profiles()
                gateway_connected = True
            except Exception:
                profiles = []
                gateway_connected = False
        return {
            "token": self.token,
            "transcript_name": self.transcript_path.name,
            "output_path": str(self.output_path),
            "has_media": self.media_path is not None,
            "speaker_voiceprint_available": {
                spk: bool(self.media_path is not None or spk in self.embeddings_by_speaker)
                for spk in sorted((self.inspection.get("speakers") or {}).keys())
            },
            "gateway_url": self.gateway.base_url,
            "gateway_connected": gateway_connected,
            "profiles": profiles,
            "inspection": self.inspection,
            "prediction": self.prediction,
            "voiceprint_matches": self.voiceprint_matches,
        }

    def save_named_transcript(self, prediction_payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if isinstance(prediction_payload, dict):
            self.prediction = prediction_payload
        mappings: dict[str, str] = {}
        for spk_id, entry in (self.prediction.get("speakers") or {}).items():
            if not isinstance(entry, dict):
                continue
            status = str(entry.get("identity_status", "unresolved")).lower()
            role = str(entry.get("role", "unknown")).lower()
            name = entry.get("display_name")
            if (
                isinstance(name, str)
                and name.strip()
                and status in {"confirmed", "strong"}
                and role not in {"insert", "audience", "mixed"}
            ):
                mappings[spk_id] = name.strip()
        named = apply_speaker_mappings(self.master_transcript, mappings)
        if self.save_callback is not None:
            self.save_callback(self.output_path, named)
        else:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(self.output_path.parent), prefix=f".{self.output_path.name}.", suffix=".tmp"
            )
            tmp_path = Path(tmp_name)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    json.dump(named, handle, ensure_ascii=False, indent=2)
                    handle.write("\n")
                os.replace(tmp_path, self.output_path)
            except BaseException:
                tmp_path.unlink(missing_ok=True)
                raise
        return {"saved": True, "output_path": str(self.output_path), "speaker_mapping": mappings}

    def enroll_profile(self, body: dict[str, Any]) -> dict[str, Any]:
        if not self.gateway.enabled:
            raise RuntimeError("EdgeSpeak gateway is not configured")
        name = str(body.get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        speaker_id = str(body.get("speaker_id") or "")
        aliases = [str(a).strip() for a in (body.get("aliases") or []) if str(a).strip()]
        channels = [str(c).strip() for c in (body.get("channels") or []) if str(c).strip()]
        affiliation = str(body.get("affiliation") or "").strip() or None
        ep_id = str(self.transcript_path.stem)

        profiles = self.gateway.list_profiles()
        target_key = _normalize_identity_key(name)
        existing = next(
            (p for p in profiles if _normalize_identity_key(p.get("name", "")) == target_key),
            None,
        )
        emb = self.embeddings_by_speaker.get(speaker_id)
        enrolled_voiceprint = False

        if existing is not None:
            pid = _validate_id(existing["id"], "profile_id")
            self.gateway.update_profile(
                pid,
                {
                    "aliases": aliases,
                    "affiliation": affiliation,
                    "channels": channels,
                },
            )
            if emb is not None:
                self.gateway.request_json(
                    "POST",
                    f"/v1/speaker/profiles/{pid}/references",
                    {"embedding": emb, "source_episode_id": ep_id},
                )
                enrolled_voiceprint = True
            elif self.media_path is not None:
                wav = extract_wav_clip(
                    self.media_path,
                    float(body.get("start") or 0.0),
                    float(body.get("end") or 12.0),
                )
                self.gateway.upload_reference_wav(pid, wav, source_episode_id=ep_id)
                enrolled_voiceprint = True
        else:
            if emb is not None:
                self.gateway.create_profile(
                    {
                        "name": name,
                        "embeddings": [emb],
                        "aliases": aliases,
                        "affiliation": affiliation,
                        "channels": channels,
                        "source": "review_ui",
                        "source_episode_id": ep_id,
                    }
                )
                enrolled_voiceprint = True
            else:
                created = self.gateway.create_profile(
                    {
                        "name": name,
                        "aliases": aliases,
                        "affiliation": affiliation,
                        "channels": channels,
                        "source": "review_ui",
                        "source_episode_id": ep_id,
                    }
                )
                if self.media_path is not None:
                    created_pid = _validate_id(created["id"], "profile_id")
                    wav = extract_wav_clip(
                        self.media_path,
                        float(body.get("start") or 0.0),
                        float(body.get("end") or 12.0),
                    )
                    self.gateway.upload_reference_wav(created_pid, wav, source_episode_id=ep_id)
                    enrolled_voiceprint = True
        return {"profiles": self.gateway.list_profiles(), "enrolled_voiceprint": enrolled_voiceprint}


def _is_allowed_origin(origin: str | None, port: int) -> bool:
    if not origin:
        return True
    parsed = urlsplit(origin)
    return parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"} and parsed.port == port


def _make_handler(app: ReviewAppState, bound_port: int) -> type[BaseHTTPRequestHandler]:
    allowed_hosts = {f"127.0.0.1:{bound_port}", f"localhost:{bound_port}"}

    class ReviewHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _check_host(self) -> bool:
            host = (self.headers.get("Host") or "").strip().lower()
            if host not in allowed_hosts:
                self.send_error(HTTPStatus.FORBIDDEN, "Forbidden Host header")
                return False
            return True

        def _valid_token(self, query_token: str | None = None) -> bool:
            header_tok = self.headers.get("X-Review-Token") or ""
            cand = query_token if query_token is not None else header_tok
            if not cand or not hmac.compare_digest(cand, app.token):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Invalid or missing session token"})
                return False
            return True

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            if not self._check_host():
                return
            parts = urlsplit(self.path)
            qs = parse_qs(parts.query)
            if parts.path == "/":
                tok = (qs.get("token") or [""])[0]
                if not self._valid_token(tok):
                    return
                page = _HTML_TEMPLATE.replace("__STATE_JSON__", _safe_json_for_script(app.public_state()))
                raw = page.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
                return

            if parts.path == "/audio":
                tok = (qs.get("token") or [""])[0]
                if not self._valid_token(tok):
                    return
                if app.media_path is None or not app.media_path.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND, "No media file available")
                    return
                self._serve_media_range(app.media_path)
                return

            if parts.path == "/api/profiles":
                if not self._valid_token():
                    return
                try:
                    self._send_json(HTTPStatus.OK, {"profiles": app.gateway.list_profiles()})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            if not self._check_host():
                return
            if not _is_allowed_origin(self.headers.get("Origin"), bound_port):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "Disallowed Origin"})
                return
            if not self._valid_token():
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length"})
                return
            if length < 0 or length > 4 * 1024 * 1024:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Payload too large"})
                return
            raw_body = self.rfile.read(length) if length > 0 else b"{}"
            try:
                body = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "JSON body must be an object"})
                return

            parts = urlsplit(self.path)
            if parts.path == "/api/save":
                try:
                    self._send_json(HTTPStatus.OK, app.save_named_transcript(body.get("prediction")))
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
                return

            if parts.path == "/api/profile/enroll":
                try:
                    self._send_json(HTTPStatus.OK, app.enroll_profile(body))
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"error": str(exc)})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def _serve_media_range(self, media_path: Path) -> None:
            size = media_path.stat().st_size
            ctype, _ = mimetypes.guess_type(str(media_path))
            content_type = ctype or "application/octet-stream"
            range_hdr = self.headers.get("Range")
            if range_hdr:
                m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_hdr.strip())
                if not m or (not m.group(1) and not m.group(2)):
                    self.send_error(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    return
                start = int(m.group(1)) if m.group(1) else 0
                end = int(m.group(2)) if m.group(2) else size - 1
                if start >= size or end < start or end >= size:
                    self.send_response(HTTPStatus.REQUESTED_RANGE_NOT_SATISFIABLE)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                chunk_len = end - start + 1
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self.send_header("Content-Type", content_type)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("Content-Length", str(chunk_len))
                self.end_headers()
                with media_path.open("rb") as f:
                    f.seek(start)
                    remaining = chunk_len
                    while remaining > 0:
                        buf = f.read(min(65536, remaining))
                        if not buf:
                            break
                        self.wfile.write(buf)
                        remaining -= len(buf)
                return

            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(size))
            self.end_headers()
            with media_path.open("rb") as f:
                while True:
                    buf = f.read(65536)
                    if not buf:
                        break
                    self.wfile.write(buf)

    return ReviewHandler


def create_review_server(app: ReviewAppState, port: int = 0) -> tuple[ThreadingHTTPServer, int]:
    """Create a loopback-bound ThreadingHTTPServer on 127.0.0.1:<ephemeral port>."""
    # Bind first to read actual ephemeral port for strict Host allowlist
    class _Placeholder(BaseHTTPRequestHandler):
        pass

    httpd = ThreadingHTTPServer(("127.0.0.1", port), _Placeholder)
    actual_port = int(httpd.server_address[1])
    httpd.RequestHandlerClass = _make_handler(app, actual_port)
    return httpd, actual_port


def serve_review_ui(app: ReviewAppState, *, port: int = 0, open_browser: bool = True) -> int:
    httpd, actual_port = create_review_server(app, port=port)
    url = f"http://127.0.0.1:{actual_port}/?token={quote(app.token)}"
    print(f"EdgeSpeak speaker review UI listening at {url}", file=sys.stderr, flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path, help="Diarized EdgeSpeak transcript JSON")
    parser.add_argument("--inspection", type=Path, help="Optional inspect/run JSON report")
    parser.add_argument("--prediction", type=Path, help="Optional predicted speaker mapping JSON")
    parser.add_argument("--output", "-o", type=Path, help="Named transcript output path (default: <stem>.named.json)")
    parser.add_argument("--media", type=Path, help="Optional local audio/video file for playback and enrollment")
    parser.add_argument("--gateway-url", default=os.environ.get("EDGESPEAK_GATEWAY_URL"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    master = json.loads(args.transcript.read_text(encoding="utf-8"))
    if args.inspection and args.inspection.exists():
        inspection = json.loads(args.inspection.read_text(encoding="utf-8"))
    else:
        import speaker_names as _sn  # type: ignore

        inspection = _sn.build_inspection(args.transcript, master, 6, 30)
    if args.prediction and args.prediction.exists():
        prediction = json.loads(args.prediction.read_text(encoding="utf-8"))
    else:
        prediction = {"speakers": {}}

    out_path = args.output or args.transcript.with_name(f"{args.transcript.stem}.named.json")
    gw = GatewayApiClient(args.gateway_url, gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY"))
    app = ReviewAppState(
        transcript_path=args.transcript,
        output_path=out_path,
        master_transcript=master,
        inspection=inspection,
        prediction=prediction,
        media_path=args.media,
        gateway=gw,
    )
    return serve_review_ui(app, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    raise SystemExit(main())
