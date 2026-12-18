"""Tests for the local loopback speaker review server and Gateway API proxy."""
from __future__ import annotations

import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.parse import quote


UI_SCRIPT = Path(__file__).with_name("speaker_review_ui.py")
SPEC = importlib.util.spec_from_file_location("speaker_review_ui", UI_SCRIPT)
assert SPEC is not None and SPEC.loader is not None
speaker_review_ui = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(speaker_review_ui)


class SpeakerReviewUiTests(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.root = Path(self.tmpdir.name)
        self.transcript_path = self.root / "ep.json"
        self.output_path = self.root / "ep.named.json"
        self.media_path = self.root / "ep.wav"
        self.media_path.write_bytes(b"0123456789ABCDEFGHIJ")
        self.master = {
            "segments": [
                {"id": "0", "start": 0.0, "end": 4.0, "speaker": "speaker_0", "text": "My name is Boris Cherny."},
                {"id": "1", "start": 5.0, "end": 7.0, "speaker": "speaker_1", "text": "Hello Boris."},
            ]
        }
        self.transcript_path.write_text(json.dumps(self.master), encoding="utf-8")
        self.inspection = {
            "speakers": {
                "speaker_0": {"speaking_seconds": 4.0, "turn_count": 1, "samples": [{"start": 0.0, "end": 4.0, "text": "My name is Boris Cherny."}]},
                "speaker_1": {"speaking_seconds": 2.0, "turn_count": 1, "samples": [{"start": 5.0, "end": 7.0, "text": "Hello Boris."}]},
            },
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}, "speaker_1": {"risk_label": "low"}},
        }
        self.prediction = {
            "speakers": {
                "speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "Boris Cherny"},
                "speaker_1": {"role": "unknown", "identity_status": "unresolved", "display_name": None},
            }
        }

        self.gw_calls: list[tuple[str, str, dict]] = []
        outer = self

        class MockGatewayHandler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                return

            def do_GET(self):
                outer.gw_calls.append(("GET", self.path, {}))
                raw = json.dumps({"profiles": [{"id": "prof-1", "name": "Boris Cherny", "aliases": [], "channels": []}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or "0")
                data = json.loads(self.rfile.read(length).decode("utf-8"))
                outer.gw_calls.append(("POST", self.path, data))
                raw = json.dumps({"id": "prof-1", "name": data.get("name", "Boris Cherny")}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.mock_gw = ThreadingHTTPServer(("127.0.0.1", 0), MockGatewayHandler)
        gw_port = int(self.mock_gw.server_address[1])
        threading.Thread(target=self.mock_gw.serve_forever, daemon=True).start()
        self.addCleanup(self.mock_gw.shutdown)
        self.addCleanup(self.mock_gw.server_close)

        self.app = speaker_review_ui.ReviewAppState(
            transcript_path=self.transcript_path,
            output_path=self.output_path,
            master_transcript=self.master,
            inspection=self.inspection,
            prediction=self.prediction,
            media_path=self.media_path,
            gateway=speaker_review_ui.GatewayApiClient(f"http://127.0.0.1:{gw_port}", gateway_key="gw-secret"),
            embeddings_by_speaker={"speaker_0": [1.0, 0.0], "speaker_1": [0.0, 1.0]},
            token="unit-test-token-123",
        )
        self.httpd, self.port = speaker_review_ui.create_review_server(self.app)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.shutdown)
        self.addCleanup(self.httpd.server_close)

    def _conn(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)

    def test_security_guards_host_token_and_origin(self):
        c = self._conn()
        # Wrong Host -> 403
        c.putrequest("GET", f"/?token={quote(self.app.token)}", skip_host=True)
        c.putheader("Host", "evil.attacker:9999")
        c.endheaders()
        self.assertEqual(c.getresponse().status, 403)
        c.close()

        # Missing or wrong token on / -> 403
        c = self._conn()
        c.request("GET", "/")
        self.assertEqual(c.getresponse().status, 403)
        c.close()

        # Missing X-Review-Token on POST /api/save -> 403
        c = self._conn()
        c.request("POST", "/api/save", body=b"{}", headers={"Content-Type": "application/json"})
        self.assertEqual(c.getresponse().status, 403)
        c.close()

        # Bad Origin on POST /api/save -> 403
        c = self._conn()
        c.request(
            "POST",
            "/api/save",
            body=b"{}",
            headers={
                "Content-Type": "application/json",
                "X-Review-Token": self.app.token,
                "Origin": "http://evil.com",
            },
        )
        self.assertEqual(c.getresponse().status, 403)
        c.close()

        # Remote plaintext HTTP gateway URL rejected
        for bad_url in ("http://example.com:1118", "https://user:pw@example.com", "https://example.com?q=1"):
            with self.assertRaises(ValueError):
                speaker_review_ui.validate_gateway_url(bad_url)

    def test_html_range_audio_save_and_gateway_enroll(self):
        c = self._conn()
        c.request("GET", f"/?token={quote(self.app.token)}")
        resp = c.getresponse()
        body = resp.read().decode("utf-8")
        self.assertEqual(resp.status, 200)
        self.assertIn("EdgeSpeak Speaker Review", body)
        self.assertIn("Boris Cherny", body)
        c.close()

        # Range request on /audio
        c = self._conn()
        c.request("GET", f"/audio?token={quote(self.app.token)}", headers={"Range": "bytes=0-9"})
        aresp = c.getresponse()
        self.assertEqual(aresp.status, 206)
        self.assertEqual(aresp.read(), b"0123456789")
        self.assertEqual(aresp.getheader("Content-Range"), "bytes 0-9/20")
        c.close()

        c = self._conn()
        c.request(
            "POST",
            "/api/profile/enroll",
            body=json.dumps(
                {
                    "speaker_id": "speaker_0",
                    "name": "\ufeff\u0085Ｂoris Cherny\ufeff",
                    "affiliation": "Anthropic",
                    "aliases": ["@bcherny"],
                    "channels": ["Sequoia"],
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Review-Token": self.app.token},
        )
        eresp = c.getresponse()
        ejson = json.loads(eresp.read().decode("utf-8"))
        self.assertEqual(eresp.status, 200)
        self.assertTrue(ejson["enrolled_voiceprint"])
        self.assertEqual(
            self.gw_calls[-3:],
            [
                ("POST", "/v1/speaker/profiles/prof-1", {"aliases": ["@bcherny"], "affiliation": "Anthropic", "channels": ["Sequoia"]}),
                ("POST", "/v1/speaker/profiles/prof-1/references", {"embedding": [1.0, 0.0], "source_episode_id": "ep"}),
                ("GET", "/v1/speaker/profiles", {}),
            ],
        )
        c.close()

        # Metadata-only save when neither media nor embedding exists reports enrolled_voiceprint=False
        orig_media = self.app.media_path
        orig_embs = dict(self.app.embeddings_by_speaker)
        calls_before = len(self.gw_calls)
        self.app.media_path = None
        self.app.embeddings_by_speaker = {}
        try:
            c = self._conn()
            c.request(
                "POST",
                "/api/profile/enroll",
                body=json.dumps({"speaker_id": "speaker_1", "name": "Metadata Only", "affiliation": "Acme"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-Review-Token": self.app.token},
            )
            mresp = c.getresponse()
            mjson = json.loads(mresp.read().decode("utf-8"))
            self.assertEqual(mresp.status, 200)
            self.assertFalse(mjson["enrolled_voiceprint"])
            new_calls = [p for _, p, _ in self.gw_calls[calls_before:]]
            self.assertFalse(any("/references" in p for p in new_calls))
            c.close()
        finally:
            self.app.media_path = orig_media
            self.app.embeddings_by_speaker = orig_embs

        # Verify public_state exposes per-speaker voiceprint availability and UI isolates drafts per identity
        orig_media = self.app.media_path
        orig_embs = dict(self.app.embeddings_by_speaker)
        self.app.media_path = None
        self.app.embeddings_by_speaker = {"speaker_0": [1.0, 0.0]}
        try:
            pub = self.app.public_state()
            self.assertEqual(pub["speaker_voiceprint_available"], {"speaker_0": True, "speaker_1": False})
        finally:
            self.app.media_path = orig_media
            self.app.embeddings_by_speaker = orig_embs
        c = self._conn()
        c.request("GET", f"/?token={quote(self.app.token)}")
        html_body = c.getresponse().read().decode("utf-8")
        c.close()
        self.assertIn("draftsByIdentity", html_body)
        self.assertIn("speaker_voiceprint_available", html_body)
        self.assertIn("setCardControlsDisabled", html_body)
        self.assertIn("profileSaveQueue", html_body)
        self.assertIn("cardSyncCallbacks.length = 0", html_body)
        with self.assertRaises(ValueError):
            speaker_review_ui._validate_id("a%2fb")
        self.assertEqual(speaker_review_ui._normalize_identity_key("\u001cAlice\u001f"), "alice")

        # Save named transcript
        c = self._conn()
        c.request(
            "POST",
            "/api/save",
            body=json.dumps({"prediction": self.prediction}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Review-Token": self.app.token},
        )
        sresp = c.getresponse()
        sjson = json.loads(sresp.read().decode("utf-8"))
        self.assertEqual(sresp.status, 200)
        self.assertTrue(sjson["saved"])
        saved_doc = json.loads(self.output_path.read_text(encoding="utf-8"))
        self.assertEqual(saved_doc["segments"][0]["speaker"], "Boris Cherny")
        self.assertEqual(saved_doc["segments"][0]["speaker_id"], "speaker_0")
        self.assertEqual(saved_doc["segments"][1]["speaker"], "speaker_1")
        self.assertEqual(saved_doc["unresolved_speakers"], ["speaker_1"])
        c.close()

    def test_rendered_js_identity_parity_and_partial_field_concurrent_saves(self) -> None:
        import re
        import shutil
        import subprocess

        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node not available to verify rendered JS")
        c = self._conn()
        c.request("GET", f"/?token={quote(self.app.token)}")
        html_body = c.getresponse().read().decode("utf-8")
        c.close()
        m_state = re.search(r'<script id="review-state" type="application/json">(.*?)</script>', html_body, re.S)
        m_script = re.search(r"<script>\s*(.*?)\s*</script>", html_body, re.S)
        self.assertIsNotNone(m_state)
        self.assertIsNotNone(m_script)
        raw_state_json = m_state.group(1).replace("<\\/", "</")
        script_src = m_script.group(1)
        script_body = re.sub(r"\nrender\(\);\s*$", "\n", script_src)
        py_expected = speaker_review_ui._normalize_identity_key("\ufeff\u0085\u001cＢoris Cherny\u001f\ufeff")
        js_harness = f"""
function makeEl(tag) {{
  const el = {{
    tagName: tag.toUpperCase(),
    children: [],
    listeners: new Map(),
    value: "",
    textContent: "",
    disabled: false,
    selected: false,
    className: "",
    classList: {{ add() {{}}, remove() {{}} }},
    style: {{}},
    innerHTML: "",
    append(...nodes) {{ this.children.push(...nodes); }},
    appendChild(node) {{ this.children.push(node); return node; }},
    addEventListener(type, fn) {{
      if (!this.listeners.has(type)) this.listeners.set(type, []);
      this.listeners.get(type).push(fn);
    }},
    dispatch(type) {{
      for (const fn of (this.listeners.get(type) || [])) fn({{ target: this }});
    }},
  }};
  return el;
}}
const statusEl = makeEl("span");
const cardsRoot = makeEl("div");
const saveAllEl = makeEl("button");
const reviewStateEl = makeEl("script");
reviewStateEl.textContent = {json.dumps(raw_state_json)};
const elsById = new Map([
  ["status-msg", statusEl],
  ["cards", cardsRoot],
  ["save-btn", saveAllEl],
  ["review-state", reviewStateEl],
]);
globalThis.document = {{
  createElement: makeEl,
  getElementById(id) {{
    if (!elsById.has(id)) elsById.set(id, makeEl("div"));
    return elsById.get(id);
  }},
}};
let serverProfile = {{ id: "p1", name: "Alice", affiliation: "Old", aliases: ["Alias"], channels: ["Chan"] }};
const posted = [];
globalThis.fetch = async (url, opts) => {{
  const body = JSON.parse((opts && opts.body) || "{{}}");
  const idx = posted.length;
  posted.push({{ affiliation: body.affiliation, aliases: body.aliases, channels: body.channels }});
  if (idx === 0) await new Promise(r => setTimeout(r, 20));
  serverProfile = {{ ...serverProfile, affiliation: body.affiliation, aliases: body.aliases, channels: body.channels }};
  return {{
    ok: true,
    status: 200,
    async json() {{
      return {{ enrolled_voiceprint: false, profiles: [{{ ...serverProfile }}] }};
    }},
  }};
}};
{script_body}
if (normalizeIdentityKey("\\ufeff\\u0085\\u001cＢoris Cherny\\u001f\\ufeff") !== {json.dumps(py_expected)}) process.exit(2);
if (normalizeIdentityKey("\\u001cAlice\\u001f") !== "alice") process.exit(3);
STATE.inspection = {{
  speakers: {{
    spk_0: {{ speaking_seconds: 20, turn_count: 2, samples: [] }},
    spk_1: {{ speaking_seconds: 20, turn_count: 2, samples: [] }},
  }},
  cluster_diagnostics: {{ spk_0: {{ risk_label: "low" }}, spk_1: {{ risk_label: "low" }} }},
}};
STATE.prediction = {{
  speakers: {{
    spk_0: {{ role: "host", identity_status: "confirmed", display_name: "Alice" }},
    spk_1: {{ role: "host", identity_status: "confirmed", display_name: "Alice" }},
  }},
}};
STATE.gateway_connected = true;
STATE.profiles = [{{ ...serverProfile }}];
STATE.speaker_voiceprint_available = {{}};
STATE.has_media = false;
render();
const findInputs = (card) => {{
  const out = [];
  const walk = (n) => {{
    if (!n || typeof n !== "object") return;
    if (n.tagName === "INPUT" || n.tagName === "BUTTON") out.push(n);
    for (const ch of (n.children || [])) walk(ch);
  }};
  walk(card);
  return out;
}};
const c0 = findInputs(cardsRoot.children[0]);
const c1 = findInputs(cardsRoot.children[1]);
const c0Aff = c0.find(e => e.placeholder === "Affiliation (e.g. Anthropic)");
const c0Save = c0.find(e => e.textContent && e.textContent.includes("Profile"));
const c1Name = c1.find(e => e.placeholder && e.placeholder.startsWith("Leave empty"));
const c1Aff = c1.find(e => e.placeholder === "Affiliation (e.g. Anthropic)");
const c1Alias = c1.find(e => e.placeholder === "Aliases (comma-separated)");
const c1Save = c1.find(e => e.textContent && e.textContent.includes("Profile"));
// First test switch-away-and-back with partial dirty draft: Card 1 edits ONLY aliases, switches to Bob,
// Card 0 saves affiliation -> "New", Card 1 switches back to Alice and sees "New" affiliation + "B" aliases.
c1Alias.value = "B"; c1Alias.dispatch("input");
c1Name.value = "Bob"; c1Name.dispatch("input");
c0Aff.value = "New"; c0Aff.dispatch("input");
c0Save.dispatch("click");
profileSaveQueue.then(async () => {{
  c1Name.value = "Alice"; c1Name.dispatch("input");
  if (c1Aff.value !== "New" || c1Alias.value !== "B") process.exit(8);
  // Now also test concurrent queued saves on partial dirty fields (Card 0 updates "New2", Card 1 saves "B2" aliases only).
  c0Aff.value = "New2"; c0Aff.dispatch("input");
  c1Alias.value = "B2"; c1Alias.dispatch("input");
  c0Save.dispatch("click");
  c1Save.dispatch("click");
  await profileSaveQueue;
  if (posted.length !== 3) process.exit(4);
  if (posted[1].affiliation !== "New2" || posted[2].affiliation !== "New2") process.exit(5);
  if (JSON.stringify(posted[2].aliases) !== JSON.stringify(["B2"])) process.exit(6);
  if (serverProfile.affiliation !== "New2" || JSON.stringify(serverProfile.aliases) !== JSON.stringify(["B2"])) process.exit(7);
}});
"""
        proc = subprocess.run([node_bin, "-e", js_harness], check=False, timeout=10)
        self.assertEqual(proc.returncode, 0)


if __name__ == "__main__":
    unittest.main()
