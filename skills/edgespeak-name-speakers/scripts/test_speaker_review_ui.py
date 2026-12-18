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

        # Execute rendered JS normalizeIdentityKey & serialized enqueue-time-free payload read directly in Node
        import re
        import shutil
        import subprocess
        self.assertEqual(speaker_review_ui._normalize_identity_key("\u001cAlice\u001f"), "alice")
        node_bin = shutil.which("node")
        if not node_bin:
            self.skipTest("node not available to verify rendered JS identity helper")
        m = re.search(r"function normalizeIdentityKey\(v\) \{.*?\}", html_body, re.S)
        self.assertIsNotNone(m)
        py_expected = speaker_review_ui._normalize_identity_key("\ufeff\u0085\u001cＢoris Cherny\u001f\ufeff")
        js_code = (
            m.group(0)
            + '\n'
            + f'const expected = {json.dumps(py_expected)};\n'
            + 'const a = normalizeIdentityKey("\\ufeff\\u0085\\u001cＢoris Cherny\\u001f\\ufeff");\n'
            + 'if (a !== expected) process.exit(2);\n'
            + 'if (normalizeIdentityKey("\\u001cAlice\\u001f") !== "alice") process.exit(3);\n'
            + '(async () => {\n'
            + '  let queue = Promise.resolve();\n'
            + '  let sharedProfile = { affiliation: "Old" };\n'
            + '  let cleanAff = "Old";\n'
            + '  const posted = [];\n'
            + '  const syncAll = () => { cleanAff = sharedProfile.affiliation; };\n'
            + '  const enqueue = (getAff, nextVal) => {\n'
            + '    const run = async () => {\n'
            + '      const aff = getAff();\n'
            + '      posted.push(aff);\n'
            + '      await new Promise(r => setTimeout(r, nextVal === "New" ? 15 : 1));\n'
            + '      sharedProfile = { affiliation: aff };\n'
            + '      syncAll();\n'
            + '    };\n'
            + '    const q = queue.then(run, run);\n'
            + '    queue = q.catch(() => {});\n'
            + '    return q;\n'
            + '  };\n'
            + '  await Promise.all([enqueue(() => "New", "New"), enqueue(() => cleanAff, "Old")]);\n'
            + '  if (posted[0] !== "New" || posted[1] !== "New" || sharedProfile.affiliation !== "New") process.exit(4);\n'
            + '})();\n'
        )
        proc = subprocess.run([node_bin, "-e", js_code], check=False, timeout=10)
        self.assertEqual(proc.returncode, 0)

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


if __name__ == "__main__":
    unittest.main()
