"""Verify timeout policy on requests without launching a real CLI."""
import os
import unittest
from unittest.mock import patch

import httpx

from edgespeak import AsyncEdgeSpeak, EdgeSpeak


URL = "http://localhost:1118/v1"
OWNED = (object(), os.getpid(), URL, "gateway")


class TimeoutTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_phases(self):
        for options, seconds, read in [
            ({}, 600, 3600),
            ({"base_url": URL}, 600, 600),
            ({"timeout": 600}, 600, 600),
            ({"timeout": 0.5}, 0.5, 0.5),
            ({"base_url": URL, "timeout": 7}, 7, 7),
        ]:
            def respond(request):
                self.assertEqual(request.extensions["timeout"], dict(
                    connect=seconds, read=read, write=seconds, pool=seconds))
                return httpx.Response(200, json={"status": "ok"})

            transport = httpx.MockTransport(respond)
            for module, client in [("_client", EdgeSpeak), ("_async_client", AsyncEdgeSpeak)]:
                with self.subTest(client=module, options=options), patch(
                    f"edgespeak.{module}.start_process", return_value=OWNED
                ) as start, patch(f"edgespeak.{module}.stop_process"):
                    if client is EdgeSpeak:
                        with client(transport=transport, **options) as sync:
                            sync.health()
                    else:
                        async with client(transport=transport, **options) as asynchronous:
                            await asynchronous.health()
                    if "base_url" not in options:
                        self.assertEqual(start.call_args.args[0], 30)

    def test_invalid_timeout_fails_before_start(self):
        for client in (EdgeSpeak, AsyncEdgeSpeak):
            for value in (None, True, 0, -1, float("inf"), float("nan")):
                with self.subTest(client=client, value=value), self.assertRaises(ValueError):
                    client(timeout=value, base_url=URL)
