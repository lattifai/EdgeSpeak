"""Tests for persistent speaker profile, voiceprint identification, and naming SDK APIs."""
from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import httpx

from edgespeak import AsyncEdgeSpeak, EdgeSpeak, EdgeSpeakError


class SpeakerProfilesSdkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.audio = Path(self.tmpdir.name) / "clip.wav"
        self.audio.write_bytes(b"RIFF-clip-data")
        self.requests: list[httpx.Request] = []

    def _sync_client(self, responder):
        def handle(request: httpx.Request) -> httpx.Response:
            self.requests.append(request)
            return responder(request)

        client = EdgeSpeak(
            base_url="http://127.0.0.1:1118/v1",
            gateway_key="test-token",
            transport=httpx.MockTransport(handle),
        )
        self.addCleanup(client.close)
        return client

    async def _async_client(self, responder):
        async def handle(request: httpx.Request) -> httpx.Response:
            await request.aread()
            self.requests.append(request)
            return responder(request)

        client = AsyncEdgeSpeak(
            base_url="http://127.0.0.1:1118/v1",
            gateway_key="test-token",
            transport=httpx.MockTransport(handle),
        )
        self.addAsyncCleanup(client.aclose)
        return client

    def _router_response(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/v1/speaker/profiles":
            return httpx.Response(200, json={"profiles": [{"id": "prof-1", "name": "Boris Cherny"}]})
        if request.method == "POST" and path == "/v1/speaker/profiles":
            return httpx.Response(200, json={"id": "prof-1", "name": "Boris Cherny", "aliases": ["@bcherny"]})
        if path == "/v1/speaker/profiles/prof-1":
            if request.method == "DELETE":
                return httpx.Response(200, json={"deleted": True, "profile_id": "prof-1"})
            return httpx.Response(200, json={"id": "prof-1", "name": "Boris Cherny"})
        if request.method == "POST" and path == "/v1/speaker/profiles/prof-1/references":
            return httpx.Response(200, json={"id": "prof-1", "reference_count": 2})
        if request.method == "DELETE" and path == "/v1/speaker/profiles/prof-1/references/ref-1":
            return httpx.Response(200, json={"id": "prof-1", "reference_count": 1})
        if request.method == "POST" and path == "/v1/speaker/identify":
            return httpx.Response(200, json={"model": "EdgeSpeak/Lattice-2", "matches": [], "top_margin": 0.0})
        if request.method == "POST" and path == "/v1/speaker/name":
            return httpx.Response(200, json={"speakers": {}, "evidence_items": []})
        return httpx.Response(404, json={"error": {"code": "speaker_profile_not_found", "message": "not found"}})

    def test_sync_crud_identify_name_and_reference_modes(self):
        client = self._sync_client(self._router_response)

        listed = client.speaker_profiles_list()
        self.assertEqual(listed["profiles"][0]["id"], "prof-1")

        created = client.speaker_profiles_create(
            "Boris Cherny",
            embeddings=[[1.0, 0.0]],
            aliases=["@bcherny"],
            affiliation="Anthropic",
            channels=["Sequoia"],
            notes="Claude Code creator",
            source="sdk_test",
        )
        self.assertEqual(created["id"], "prof-1")
        create_body = json.loads(self.requests[-1].content)
        self.assertEqual(create_body["affiliation"], "Anthropic")
        self.assertEqual(create_body["channels"], ["Sequoia"])

        got = client.speaker_profiles_get("prof-1")
        self.assertEqual(got["name"], "Boris Cherny")

        client.speaker_profiles_update("prof-1", affiliation=None, notes="Updated", aliases=["Boris"])
        update_body = json.loads(self.requests[-1].content)
        self.assertIn("affiliation", update_body)
        self.assertIsNone(update_body["affiliation"])
        self.assertNotIn("color", update_body)
        self.assertEqual(update_body["notes"], "Updated")

        # Embedding JSON mode
        client.speaker_profile_add_reference(
            "prof-1",
            embedding=[0.6, 0.8],
            model="EdgeSpeak/Lattice-2",
            source_episode_id="ep-1",
        )
        self.assertEqual(self.requests[-1].headers["content-type"], "application/json")
        self.assertEqual(json.loads(self.requests[-1].content)["model_id"], "EdgeSpeak/Lattice-2")

        # Audio multipart mode
        client.speaker_profile_add_reference(
            "prof-1",
            audio=self.audio,
            model="EdgeSpeak/Lattice-2",
            source_episode_id="ep-2",
        )
        self.assertIn(b"RIFF-clip-data", self.requests[-1].content)
        self.assertIn(b'name="model"', self.requests[-1].content)

        client.speaker_profile_delete_reference("prof-1", "ref-1")
        self.assertEqual(self.requests[-1].method, "DELETE")

        client.identify_speakers([0.5, 0.5], channel="Sequoia", top_k=3, t_high=0.90, t_mid=0.84, margin_min=0.08)
        id_body = json.loads(self.requests[-1].content)
        self.assertEqual(id_body["channel"], "Sequoia")
        self.assertEqual(id_body["top_k"], 3)

        client.name_speakers(
            [{"start": 0.0, "end": 2.0, "speaker": "speaker_0", "text": "My name is Boris Cherny."}],
            candidates=[{"name": "Boris Cherny", "role": "guest"}],
            total_duration=2.0,
        )
        name_body = json.loads(self.requests[-1].content)
        self.assertEqual(name_body["total_duration"], 2.0)

        deleted = client.speaker_profiles_delete("prof-1")
        self.assertTrue(deleted["deleted"])

    async def test_async_parity_roundtrip(self):
        client = await self._async_client(self._router_response)
        self.assertEqual((await client.speaker_profiles_list())["profiles"][0]["id"], "prof-1")
        await client.speaker_profiles_create("Lauren Reeder", affiliation="Sequoia", embeddings=[[0.2, 0.8]])
        await client.speaker_profiles_get("prof-1")
        await client.speaker_profiles_update("prof-1", channels=["Sequoia"], notes=None)
        await client.speaker_profile_add_reference("prof-1", embedding=[0.1, 0.9])
        await client.speaker_profile_add_reference("prof-1", audio=self.audio)
        await client.speaker_profile_delete_reference("prof-1", "ref-1")
        await client.identify_speakers([0.1, 0.9], top_k=2)
        await client.name_speakers([{"start": 0.0, "end": 1.0, "speaker": "speaker_0", "text": "Hi."}])
        res = await client.speaker_profiles_delete("prof-1")
        self.assertTrue(res["deleted"])

    def test_rejects_traversal_and_invalid_inputs_without_http(self):
        client = self._sync_client(self._router_response)
        for bad in ("", " ", "../other", "a/b", "a\\b", "id?x=1", "id#frag", "a b", "%2e%2e", "a%2fb"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    client.speaker_profiles_get(bad)
                with self.assertRaises(ValueError):
                    client.speaker_profile_delete_reference("prof-1", bad)
        with self.assertRaises(ValueError):
            client.speaker_profile_add_reference("prof-1")
        with self.assertRaises(ValueError):
            client.speaker_profile_add_reference("prof-1", audio=self.audio, embedding=[1.0])
        with self.assertRaises(ValueError):
            client.identify_speakers([float("nan")])
        self.assertEqual(self.requests, [])

    def test_maps_gateway_error_cleanly(self):
        client = self._sync_client(self._router_response)
        with self.assertRaises(EdgeSpeakError) as ctx:
            client.speaker_profiles_get("missing-id")
        self.assertEqual(ctx.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()
