import json
import unittest
from email.parser import BytesParser
from email.policy import default

import httpx

from edgespeak import AsyncEdgeSpeak, EdgeSpeak, EdgeSpeakError


URL = "http://localhost:18119/v1"
TIMELINE = {"speakers": ["A"], "segments": [{"speaker": "A", "start": 0, "end": 2}]}
DIFF = "A: hi {/2/there|you}\nB: ok"
OVERLAP = "0.1-0.6 A: first words\n0.4-0.9 B: second words"


class Gateway081(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.capabilities = [
            "transcription_pause_options", "transcription_diarization_options",
            "alignment_diarization_options", "alignment_languages", "diff_alignment",
            "diff_alignment_compact", "overlap_alignment", "overlap_alignment_compact",
        ]
        self.posts = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request):
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"capabilities": self.capabilities})
        message = BytesParser(policy=default).parsebytes(
            b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n" + request.content)
        fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True).decode()
                  for p in message.iter_parts()}
        self.posts.append(fields)
        if fields.get("response_format") in ("srt", "vtt"):
            return httpx.Response(200, text="caption")
        if request.url.path.endswith("/speaker/diarizations"):
            return httpx.Response(200, json={**TIMELINE, "duration": 2.0})
        if fields.get("text") == "fail":
            failure = {"error": {"code": "internal_error"}, "partial_result": {"text": "private words"}}
            if request.headers.get("progress") == "1":
                return httpx.Response(200, text='{"progress":0.5}\n' + json.dumps(failure) + "\n")
            return httpx.Response(500, json=failure)
        return httpx.Response(200, json={"diarization": TIMELINE})

    def test_legacy_diarized_format_with_forwarded_false(self):
        self.capabilities = []
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            sdk.transcribe(b"x", response_format="diarized_json", diarize=False)
            self.assertNotIn("diarize", self.posts[-1])
            with self.assertRaises(ValueError):
                sdk.transcribe(b"x", response_format="diarized_json", diarize=False, diarization=TIMELINE)
            self.assertEqual(len(self.posts), 1)

    def test_overlap_languages_allow_default_pronunciation_only(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            with self.assertRaises(ValueError):
                sdk.overlap_align(b"x", text=OVERLAP, languages=["en"], pronunciation_mode="mandarin_cantonese")
            sdk.overlap_align(b"x", text=OVERLAP, languages=["en"], pronunciation_mode="default")
            self.assertEqual(self.posts[-1]["pronunciation_mode"], "default")
            self.assertEqual(len(self.posts), 1)

    async def test_language_union_inputs_on_all_alignment_routes(self):
        tags = ["zh", "en", "ja", "ko"]
        with EdgeSpeak(base_url=URL, transport=self.transport) as sync:
            async with AsyncEdgeSpeak(base_url=URL, transport=self.transport) as asynchronous:
                for sdk in (sync, asynchronous):
                    for method, text in [(sdk.align, "hello"), (sdk.diff_align, DIFF), (sdk.overlap_align, OVERLAP)]:
                        result = method(b"x", text=text, language="zh-Hant", languages=iter(tags))
                        if sdk is asynchronous:
                            await result
                        self.assertEqual(self.posts[-1]["language"], "zh-Hant")
                        self.assertEqual(json.loads(self.posts[-1]["languages"]), tags)
                for tags in ([], ["auto"], ["und"], ["en", "EN"]):
                    with self.assertRaises(ValueError):
                        await asynchronous.align(b"x", text="hi", languages=tags)
                self.assertEqual(len(self.posts), 6)

    def test_pause_capability_depends_on_output(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            self.capabilities = ["transcription_diarization_options"]
            sdk.transcribe(b"x", diarize=True, max_pause=1)
            with self.assertRaises(EdgeSpeakError):
                sdk.transcribe(b"x", max_pause=1)
            self.capabilities = ["transcription_pause_options"]
            sdk.transcribe(b"x", max_pause=1)
            sdk.transcribe(b"x", diarization=TIMELINE)
            self.assertEqual(len(self.posts), 3)

    def test_alignment_model_requires_segmented_output(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            for options in [dict(response_format="json"), dict(response_format="text"), dict(stream=True)]:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    sdk.transcribe(b"x", alignment_model="EdgeSpeak/Lattice-3", **options)
            self.assertFalse(self.posts)

    async def test_fractional_seconds_are_decimal_on_the_wire(self):
        from fractions import Fraction
        seconds = Fraction(1, 2)
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            sdk.transcribe(b"x", max_pause=seconds)
            sdk.align(b"x", text="hi", max_pause=Fraction(1, 5), start=seconds, end=Fraction(3, 2))
            sdk.overlap_align(b"x", text=OVERLAP, time_tolerance=seconds, offset=seconds)
        async with AsyncEdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            await sdk.transcribe(b"x", max_pause=seconds)
            await sdk.align(b"x", text="hi", max_pause=Fraction(1, 5), start=seconds, end=Fraction(3, 2))
            await sdk.overlap_align(b"x", text=OVERLAP, time_tolerance=seconds, offset=seconds)
        self.assertEqual([fields.get("max_pause", fields.get("time_tolerance")) for fields in self.posts],
                         ["0.5", "0.2", "0.5"] * 2)
        for fields in self.posts[1::3]:
            self.assertEqual((fields["start"], fields["end"]), ("0.5", "1.5"))
        for fields in self.posts[2::3]:
            self.assertEqual(fields["offset"], "0.5")

    def test_timeline_numeric_conversion_and_invalid_input(self):
        from fractions import Fraction
        turn = dict(speaker="A", start=0, end=Fraction(1, 2))
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            with self.assertRaises(ValueError):
                sdk.align(b"x", text="hi", diarization={"segments": [object()]})
            sdk.transcribe(b"x", diarization={"segments": [turn]})
            self.assertEqual(json.loads(self.posts[-1]["diarization"])["segments"][0]["end"], 0.5)
            self.assertEqual(len(self.posts), 1)

    async def test_reuse_standalone_and_nested_timelines(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            standalone = sdk.diarize(b"x")
            self.assertEqual(standalone["duration"], 2)
            nested = sdk.transcribe(b"x", diarization=standalone)["diarization"]
            self.assertNotIn("duration", nested)
            sdk.align(b"x", text="hi", diarization=nested)
            self.assertEqual(json.loads(self.posts[-1]["diarization"]), TIMELINE)
        async with AsyncEdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            standalone = await sdk.diarize(b"x")
            self.assertEqual(standalone["duration"], 2)
            nested = (await sdk.align(b"x", text="hi", diarization=standalone))["diarization"]
            self.assertNotIn("duration", nested)
            await sdk.transcribe(b"x", diarization=nested)
            self.assertEqual(json.loads(self.posts[-1]["diarization"]), TIMELINE)

    async def test_partial_result_in_alignment_progress(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            with sdk.align(b"x", text="fail", progress=True, diarize=True) as events:
                self.assertEqual(next(events)["progress"], .5)
                with self.assertRaises(EdgeSpeakError) as sync:
                    next(events)
        async with AsyncEdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            async with sdk.align(b"x", text="fail", progress=True, diarize=True) as events:
                self.assertEqual((await anext(events))["progress"], .5)
                with self.assertRaises(EdgeSpeakError) as asynchronous:
                    await anext(events)
        for error in (sync.exception, asynchronous.exception):
            self.assertEqual(error.partial_result, {"text": "private words"})
            self.assertNotIn("private words", str(error))
            self.assertNotIn("private words", repr(error))

    def test_sync(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            for fmt in ("vtt", "srt"):
                self.assertEqual(sdk.transcribe(b"x", response_format=fmt, diarize=True,
                    num_speakers=2, max_pause=0, alignment_model="EdgeSpeak/Lattice-3"), "caption")
                self.assertEqual(self.posts[-1]["diarize"], "true")
                self.assertEqual(self.posts[-1]["num_speakers"], "2")
                self.assertEqual(self.posts[-1]["max_pause"], "0")
                self.assertEqual(self.posts[-1]["alignment_model"], "EdgeSpeak/Lattice-3")
            sdk.align(b"x", text="你好", languages=["zh", "en"], language="ja", diarization=TIMELINE)
            self.assertEqual(json.loads(self.posts[-1]["diarization"]), TIMELINE)
            self.assertEqual(json.loads(self.posts[-1]["languages"]), ["zh", "en"])
            self.assertEqual(self.posts[-1]["language"], "ja")
            sdk.diff_align(b"x", text=DIFF, speakers="auto", languages=["en"])
            self.assertEqual(self.posts[-1]["text"], DIFF)
            self.assertEqual(self.posts[-1]["speakers"], "auto")
            self.assertNotIn("reference_segments", self.posts[-1])
            sdk.overlap_align(b"x", text=OVERLAP, time_tolerance=0, languages=["en"])
            self.assertEqual(self.posts[-1]["time_tolerance"], "0")
            self.assertNotIn("segments", self.posts[-1])

    def test_partial_result_is_not_logged(self):
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            with self.assertRaises(EdgeSpeakError) as exc:
                sdk.align(b"x", text="fail", diarize=True)
            self.assertEqual(exc.exception.partial_result, {"text": "private words"})
            self.assertNotIn("private words", str(exc.exception))

    async def test_async(self):
        async with AsyncEdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            result = await sdk.align(b"x", text="hello", diarize=True, num_speakers=2, max_pause=.2,
                                     languages=["en"])
            self.assertEqual(self.posts[-1]["num_speakers"], "2")
            self.assertEqual(await sdk.transcribe(b"x", diarization=result["diarization"],
                                                  response_format="vtt"), "caption")
            self.assertEqual(json.loads(self.posts[-1]["diarization"]), TIMELINE)
            await sdk.diff_align(b"x", text=DIFF, languages=["en"], speakers="required")
            self.assertEqual(self.posts[-1]["speakers"], "required")
            await sdk.overlap_align(b"x", text=OVERLAP, time_tolerance=60)
            self.assertEqual(self.posts[-1]["text"], OVERLAP)

    def test_invalid_and_unsupported_never_upload(self):
        self.capabilities = ["diff_alignment", "overlap_alignment"]
        with EdgeSpeak(base_url=URL, transport=self.transport) as sdk:
            for method, options in [
                (sdk.transcribe, dict(diarization=TIMELINE, num_speakers=2)),
                (sdk.transcribe, dict(diarization=TIMELINE, diarize=False)),
                (sdk.transcribe, dict(max_pause=.1)), (sdk.transcribe, dict(num_speakers=2)),
                (sdk.transcribe, dict(max_pause=0, candidates=2)),
                (sdk.align, dict(text="x", languages=["en"]*2)),
                (sdk.align, dict(text="x", languages=["zh", "ja", "en", "ko", "de"])),
                (sdk.align, dict(text="x", diarize=True, num_speakers=33)),
                (sdk.diff_align, dict(text=DIFF, reference_segments=[])),
                (sdk.overlap_align, dict(text=OVERLAP, time_tolerance=61)),
                (sdk.overlap_align, dict(text=OVERLAP, segments=[])),
            ]:
                with self.subTest(options=options), self.assertRaises(ValueError):
                    method(b"x", **options)
            for method, options in [(sdk.align, dict(text="a", languages=["en"])),
                                    (sdk.transcribe, dict(response_format="srt")),
                                    (sdk.diff_align, dict(text=DIFF)),
                                    (sdk.overlap_align, dict(text=OVERLAP))]:
                with self.assertRaises(EdgeSpeakError):
                    method(b"x", **options)
            self.assertFalse(self.posts)
