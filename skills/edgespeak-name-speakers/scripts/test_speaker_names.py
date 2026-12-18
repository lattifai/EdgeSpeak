import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("speaker_names.py")
SPEC = importlib.util.spec_from_file_location("speaker_names", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
speaker_names = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(speaker_names)


class SpeakerNamesTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.directory = Path(self.temporary_directory.name)
        self.source = self.directory / "transcript.json"
        self.data = {
            "text": "Welcome, June. June founded the lab. My name is Joon.",
            "segments": [
                {
                    "id": "seg_0",
                    "start": 0.0,
                    "end": 1.0,
                    "text": "Welcome to the show with June.",
                    "speaker": "speaker_1",
                },
                {
                    "id": "seg_1",
                    "start": 1.0,
                    "end": 2.0,
                    "text": "June founded the lab.",
                    "speaker": "speaker_1",
                },
                {
                    "id": "seg_2",
                    "start": 2.0,
                    "end": 3.5,
                    "text": "My name is Joon.",
                    "speaker": "speaker_0",
                },
                {
                    "id": "seg_3",
                    "start": 3.5,
                    "end": 4.0,
                    "text": "Thanks.",
                    "speaker": None,
                },
            ],
            "usage": {"type": "duration", "seconds": 4.0},
        }
        self.source.write_text(json.dumps(self.data), encoding="utf-8")

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_inspection_summarizes_speakers_and_clues(self):
        loaded = speaker_names.load_transcript(self.source)
        result = speaker_names.build_inspection(self.source, loaded, 6, 30)
        self.assertEqual(set(result["speakers"]), {"speaker_0", "speaker_1"})
        self.assertEqual(result["unattributed_segment_count"], 1)
        self.assertEqual(result["identity_clues"][0]["segment"]["speaker"], "speaker_1")
        self.assertEqual(result["identity_clues"][1]["segment"]["speaker"], "speaker_0")
        self.assertEqual(result["speakers"]["speaker_0"]["samples"][0]["index"], 2)
        self.assertEqual(result["speakers"]["speaker_0"]["first_segment_index"], 2)
        self.assertEqual(result["speakers"]["speaker_0"]["turn_count"], 1)
        self.assertIn("question_like_rate", result["speakers"]["speaker_1"])
        self.assertFalse(speaker_names.is_identity_clue("I am somebody who likes science fiction."))

    def test_candidate_evidence_uses_aliases_and_adjacent_speaker_turns(self):
        loaded = speaker_names.load_transcript(self.source)
        candidates = [
            {
                "name": "Joon Sung Park",
                "aliases": ["June"],
                "role": "guest",
            },
            {"name": "Sonya Huang", "aliases": [], "role": "host"},
        ]
        result = speaker_names.build_inspection(
            self.source, loaded, 6, 30, candidates, 12
        )
        joon = result["candidate_evidence"][0]
        sonya = result["candidate_evidence"][1]
        self.assertEqual(joon["mentions"][0]["matched_terms"], ["June"])
        self.assertEqual(
            joon["mentions"][0]["next_other_speaker"]["speaker"], "speaker_0"
        )
        self.assertEqual(joon["mentions"][2]["segment"]["speaker"], "speaker_0")
        self.assertEqual(
            joon["mentions"][0]["match_details"][0]["strength"], "strong"
        )
        self.assertTrue(
            joon["mentions"][2]["match_details"][0]["self_introduction"]
        )
        self.assertFalse(
            speaker_names.is_self_introduction("I am speaking with Joon.", "Joon")
        )
        self.assertEqual(
            joon["match_summary"],
            {"strong": 3, "medium": 0, "weak": 0, "total": 3},
        )
        self.assertEqual(joon["speaker_lead"]["speaker"], "speaker_0")
        self.assertEqual(joon["speaker_lead"]["score"], 15)
        self.assertEqual(joon["speaker_lead"]["event_count"], 2)
        self.assertEqual(result["speaker_leads"][0]["candidate"], "Joon Sung Park")
        self.assertEqual(result["speaker_leads"][0]["speaker"], "speaker_0")
        self.assertEqual(sonya["mentions"], [])
        self.assertIn("no_text_matches", sonya["risks"])

        no_mentions = speaker_names.build_inspection(
            self.source, loaded, 6, 30, candidates, 0
        )
        self.assertEqual(no_mentions["candidate_evidence"][0]["mentions"], [])
        self.assertEqual(
            no_mentions["candidate_evidence"][0]["speaker_lead"]["speaker"],
            "speaker_0",
        )

    def test_candidate_evidence_ignores_shared_name_parts_and_flags_same_role(self):
        segments = [
            {
                "speaker": "speaker_0",
                "text": "David, what do you think?",
                "start": 0.0,
                "end": 1.0,
            },
            {
                "speaker": "speaker_1",
                "text": "I agree.",
                "start": 1.0,
                "end": 2.0,
            },
        ]
        candidates = [
            {"name": "David Friedberg", "aliases": [], "role": "host"},
            {"name": "David Sacks", "aliases": [], "role": "host"},
        ]

        evidence = speaker_names.build_candidate_evidence(segments, candidates, 12)

        for candidate, peer in zip(
            evidence, ["David Sacks", "David Friedberg"], strict=True
        ):
            self.assertEqual(candidate["ignored_shared_terms"], ["David"])
            self.assertNotIn("David", candidate["search_terms"])
            self.assertEqual(candidate["same_role_candidates"], [peer])
            self.assertEqual(candidate["mentions"], [])
            self.assertIn("shared_roster_name_parts", candidate["risks"])
            self.assertIn("same_role_candidates", candidate["risks"])

    def test_candidate_evidence_marks_unshared_name_part_as_weak(self):
        segments = [
            {
                "speaker": "speaker_0",
                "text": "David Sacks is not here.",
                "start": 0.0,
                "end": 1.0,
            }
        ]
        candidates = [{"name": "David Friedberg", "aliases": []}]

        evidence = speaker_names.build_candidate_evidence(segments, candidates, 12)[0]

        self.assertEqual(evidence["mentions"][0]["matched_terms"], ["David"])
        self.assertEqual(
            evidence["mentions"][0]["match_details"][0]["strength"], "weak"
        )
        self.assertEqual(
            evidence["match_summary"],
            {"strong": 0, "medium": 0, "weak": 1, "total": 1},
        )
        self.assertIn("partial_name_only", evidence["risks"])
        self.assertIn("weak_name_parts_only", evidence["risks"])

    def test_candidate_evidence_flags_family_name_only(self):
        segments = [
            {
                "speaker": "speaker_0",
                "text": "We met in the park yesterday.",
                "start": 0.0,
                "end": 1.0,
            }
        ]
        candidates = [{"name": "Joon Sung Park", "aliases": []}]

        evidence = speaker_names.build_candidate_evidence(segments, candidates, 12)[0]

        self.assertEqual(
            evidence["match_summary"],
            {"strong": 0, "medium": 1, "weak": 0, "total": 1},
        )
        self.assertIn("partial_name_only", evidence["risks"])
        self.assertNotIn("weak_name_parts_only", evidence["risks"])

    def test_speaker_lead_uses_opening_address_and_blocks_collisions(self):
        segments = [
            {
                "speaker": "speaker_0",
                "text": "Sonya, what do you think?",
                "start": 0.0,
                "end": 1.0,
            },
            {
                "speaker": "speaker_1",
                "text": "Here is my answer.",
                "start": 1.0,
                "end": 2.0,
            },
        ]
        candidate = {"name": "Sonya Huang", "aliases": ["Sonya"]}

        evidence = speaker_names.build_candidate_evidence(segments, [candidate], 12)[0]

        self.assertEqual(evidence["speaker_lead"]["speaker"], "speaker_1")
        self.assertEqual(
            evidence["speaker_lead"]["events"][0]["type"],
            "opening_address_response",
        )

        collision = speaker_names.build_candidate_evidence(
            segments,
            [candidate, {"name": "Sonia Park", "aliases": ["Sonya"]}],
            12,
        )
        self.assertIsNone(collision[0]["speaker_lead"]["speaker"])
        self.assertIsNone(collision[1]["speaker_lead"]["speaker"])
        self.assertEqual(collision[0]["speaker_lead"]["blocked_speaker"], "speaker_1")
        self.assertIn("speaker_lead_collision", collision[0]["risks"])

    def test_speaker_lead_requires_repeated_named_questions(self):
        one_question = [
            {
                "speaker": "speaker_0",
                "text": "What do you think, Sonya?",
                "start": 0.0,
                "end": 1.0,
            },
            {
                "speaker": "speaker_1",
                "text": "The first answer.",
                "start": 1.0,
                "end": 2.0,
            },
        ]
        candidate = {"name": "Sonya Huang", "aliases": ["Sonya"]}

        first = speaker_names.build_candidate_evidence(
            one_question, [candidate], 12
        )[0]

        self.assertIsNone(first["speaker_lead"]["speaker"])
        self.assertEqual(first["speaker_lead"]["ranked_scores"][0]["score"], 3)
        self.assertFalse(
            speaker_names.is_named_question(
                "What do you think about Bill's fund?", "Bill"
            )
        )

        repeated = [
            *one_question,
            {
                "speaker": "speaker_0",
                "text": "How would you approach it, Sonya?",
                "start": 2.0,
                "end": 3.0,
            },
            {
                "speaker": "speaker_1",
                "text": "The second answer.",
                "start": 3.0,
                "end": 4.0,
            },
        ]

        second = speaker_names.build_candidate_evidence(repeated, [candidate], 12)[0]

        self.assertEqual(second["speaker_lead"]["speaker"], "speaker_1")
        self.assertEqual(second["speaker_lead"]["score"], 6)
        self.assertEqual(
            second["speaker_lead"]["events"][0]["type"],
            "named_question_response",
        )

    def test_load_roster_normalizes_metadata(self):
        roster = self.directory / "roster.json"
        roster.write_text(
            json.dumps(
                {
                    "speakers": [
                        {
                            "name": " Joon Sung Park ",
                            "role": " guest ",
                            "affiliation": " Stanford ",
                            "aliases": [" June "],
                        }
                    ]
                }
            ),
            encoding="utf-8",
        )
        self.assertEqual(
            speaker_names.load_roster(roster),
            [
                {
                    "name": "Joon Sung Park",
                    "role": "guest",
                    "affiliation": "Stanford",
                    "aliases": ["June"],
                }
            ],
        )

    def test_apply_preserves_ids_and_unmapped_labels(self):
        destination = self.directory / "named.json"
        loaded = speaker_names.load_transcript(self.source)
        result = speaker_names.apply_mapping(
            self.source, destination, loaded, {"speaker_0": "Joon Sung Park"}
        )
        named = json.loads(destination.read_text(encoding="utf-8"))
        self.assertEqual(named["segments"][2]["speaker"], "Joon Sung Park")
        self.assertEqual(named["segments"][2]["speaker_id"], "speaker_0")
        self.assertEqual(named["segments"][0]["speaker"], "speaker_1")
        self.assertEqual(named["segments"][0]["speaker_id"], "speaker_1")
        self.assertNotIn("speaker_id", named["segments"][3])
        self.assertEqual(result["unresolved_speakers"], ["speaker_1"])
        self.assertEqual(named["text"], self.data["text"])
        self.assertEqual(named["usage"], self.data["usage"])

    def test_apply_rejects_unknown_label_and_overwrite(self):
        loaded = speaker_names.load_transcript(self.source)
        with self.assertRaisesRegex(speaker_names.TranscriptError, "not present"):
            speaker_names.apply_mapping(
                self.source,
                self.directory / "unknown.json",
                loaded,
                {"speaker_9": "Nobody"},
            )

        destination = self.directory / "existing.json"
        destination.write_text("keep", encoding="utf-8")
        with self.assertRaisesRegex(speaker_names.TranscriptError, "already exists"):
            speaker_names.apply_mapping(
                self.source, destination, loaded, {"speaker_0": "Joon Sung Park"}
            )
        self.assertEqual(destination.read_text(encoding="utf-8"), "keep")

    def test_load_requires_diarization(self):
        source = self.directory / "plain.json"
        source.write_text(json.dumps({"segments": [{"text": "hello"}]}), encoding="utf-8")
        with self.assertRaisesRegex(speaker_names.TranscriptError, "--diarize"):
            speaker_names.load_transcript(source)

    def test_extract_candidates_from_metadata_filters_noise_and_extracts_hosts(self):
        meta = {
            "title": "The SaaS Apocalypse Is a Goldmine With Figma’s Matt Colyer",
            "channel": "Every",
            "chapters": [{"title": "(0:00) Dan Shipper welcomes Matt Colyer", "start": 0.0}],
            "description": "Follow Matt Colyer: https://x.com/mcolyer\nFollow Dan Shipper: https://x.com/danshipper\n",
            "public_lookup": {"oembed_author": "Every", "channel_description": ""},
        }
        roster = speaker_names.extract_candidates_from_metadata(meta)
        names = [c["name"] for c in roster]
        self.assertIn("Matt Colyer", names)
        self.assertIn("Dan Shipper", names)
        self.assertNotIn("The SaaS Apocalypse", names)
        self.assertNotIn("SaaS Apocalypse", names)
        matt = next(c for c in roster if c["name"] == "Matt Colyer")
        self.assertEqual(matt.get("affiliation"), "Figma")

    def test_extract_candidates_handles_channel_host_lists_and_handles(self):
        meta = {
            "title": "Dan Loeb: The Lost Art of Short Selling",
            "channel": "Panel Show",
            "description": "Follow Dan Loeb:\nhttps://x.com/DanielSLoeb1\n",
            "public_lookup": {
                "oembed_author": "Panel Show",
                "channel_description": "Alice Smith, Bob Jones & Carol Lee cover tech. Follow on X.",
            },
        }
        roster = speaker_names.extract_candidates_from_metadata(meta)
        names = [c["name"] for c in roster]
        for expected in ("Dan Loeb", "Alice Smith", "Bob Jones", "Carol Lee"):
            self.assertIn(expected, names)
        self.assertNotIn("The Lost Art", names)

    def test_asr_phonetic_alias_and_negative_self_exclusion(self):
        segments = [
            {
                "id": "0",
                "start": 0.0,
                "end": 3.0,
                "speaker": "speaker_0",
                "text": "Dan Lope, welcome to the show! What did you learn at Third Point?",
            },
            {
                "id": "1",
                "start": 3.2,
                "end": 3.8,
                "speaker": "speaker_1",
                "text": "Yeah.",
            },
            {
                "id": "2",
                "start": 4.0,
                "end": 25.0,
                "speaker": "speaker_2",
                "text": "Thanks for having me. At Third Point, we started out focusing on event-driven trades.",
            },
        ]
        candidates = [
            {
                "name": "Dan Loeb",
                "role": "guest",
                "affiliation": "Third Point",
                "aliases": [],
            },
            {
                "name": "Jason Calacanis",
                "role": "host",
                "affiliation": "LAUNCH",
                "aliases": [],
            },
        ]
        report = speaker_names.build_inspection(
            self.source,
            {"segments": segments, "duration": 600.0},
            4,
            15,
            candidates,
            12,
        )
        # Phonetic alias "Lope" should be detected for Dan Loeb
        dan_ev = next(c for c in report["candidate_evidence"] if c["name"] == "Dan Loeb")
        self.assertIn("Lope", dan_ev.get("asr_aliases_detected", []))
        # Negative self-exclusion: speaker_0 addressed Dan Loeb, so speaker_0 cannot be Dan Loeb
        packet = report["evidence_packet"]
        dan_cid = next(c["id"] for c in packet["candidates"] if c["name"] == "Dan Loeb")
        self.assertGreater(packet["exclusion_matrix"]["speaker_0"].get(dan_cid, 0), 0)
        # Non-backchannel skip + bio ownership: speaker_2 gets Dan Loeb over backchannel speaker_1!
        solved = speaker_names.solve_deterministic(report)
        self.assertEqual(solved["speakers"]["speaker_2"]["display_name"], "Dan Loeb")
        self.assertNotEqual(solved["speakers"]["speaker_0"].get("display_name"), "Dan Loeb")

    def test_non_principal_risk_flags_short_isolated_insert_and_late_qa(self):
        segments = [
            {"id": "0", "start": 0.0, "end": 5.0, "speaker": "speaker_0", "text": "Previously on the show, brought to you by Acme."},
            {"id": "1", "start": 10.0, "end": 500.0, "speaker": "speaker_1", "text": "I'm Alice Smith and we are talking for a long time."},
            {"id": "2", "start": 500.0, "end": 980.0, "speaker": "speaker_2", "text": "Great point, Alice."},
            {"id": "3", "start": 985.0, "end": 992.0, "speaker": "speaker_3", "text": "Hi, quick question for the panel, how do you think about scaling?"},
        ]
        report = speaker_names.build_inspection(
            self.source,
            {"segments": segments, "duration": 1000.0},
            4,
            15,
            [{"name": "Alice Smith", "role": "host", "aliases": []}],
            12,
        )
        diag = report["cluster_diagnostics"]
        self.assertEqual(diag["speaker_0"]["risk_label"], "high_insert")
        self.assertEqual(diag["speaker_3"]["risk_label"], "high_audience")
        self.assertEqual(diag["speaker_1"]["risk_label"], "low")

    def test_extract_candidates_talked_with_and_shared_affiliation_guard(self):
        meta = {
            "title": "Product Chat With OrgX’s Pat Doe",
            "channel": "TechShow",
            "description": "Pat Doe talked with Sam Lee for TechShow about design.",
        }
        roster = speaker_names.extract_candidates_from_metadata(meta)
        names = [c["name"] for c in roster]
        self.assertIn("Pat Doe", names)
        self.assertIn("Sam Lee", names)

        # Shared affiliation keyword ("Acme Lab") must NOT give bio_ownership points
        segments = [
            {"id": "0", "start": 0.0, "end": 5.0, "speaker": "speaker_0", "text": "When we built Acme Lab, I liked it."},
            {"id": "1", "start": 5.5, "end": 10.0, "speaker": "speaker_1", "text": "At Acme Lab we launched it."},
        ]
        cands = [
            {"name": "Alice One", "affiliation": "Head of Acme Lab", "aliases": []},
            {"name": "Bob Two", "affiliation": "PM, Acme Lab", "aliases": []},
        ]
        rep = speaker_names.build_inspection(self.source, {"segments": segments, "duration": 100.0}, 4, 10, cands, 10)
        self.assertEqual(rep["evidence_packet"]["score_matrix"]["speaker_0"], {})
        self.assertEqual(rep["evidence_packet"]["score_matrix"]["speaker_1"], {})

    def test_solve_deterministic_rejects_two_speakers_tied_for_one_candidate(self):
        segments = [
            {"id": "0", "start": 0.0, "end": 2.0, "speaker": "speaker_0", "text": "Phil, what do you think?"},
            {"id": "1", "start": 2.1, "end": 4.0, "speaker": "speaker_1", "text": "I think yes."},
            {"id": "2", "start": 10.0, "end": 12.0, "speaker": "speaker_0", "text": "Phil, I liked that point."},
            {"id": "3", "start": 12.1, "end": 14.0, "speaker": "speaker_2", "text": "Thank you."},
        ]
        cands = [{"name": "Phil Trammell", "aliases": []}]
        rep = speaker_names.build_inspection(self.source, {"segments": segments, "duration": 100.0}, 4, 10, cands, 10)
        solved = speaker_names.solve_deterministic(rep)
        self.assertIsNone(solved["speakers"]["speaker_1"]["display_name"])
        self.assertIsNone(solved["speakers"]["speaker_2"]["display_name"])

    def test_verify_and_ground_blocks_high_insert_with_weak_positive_score(self):
        report = {
            "cluster_diagnostics": {
                "speaker_10": {"risk_label": "high_insert"},
                "speaker_6": {"risk_label": "low"},
            },
            "evidence_packet": {
                "candidates": [
                    {"id": "C1", "name": "Will Marshall", "role": "guest", "aliases": []}
                ],
                "score_matrix": {
                    "speaker_10": {"C1": 6},
                    "speaker_6": {"C1": 12},
                },
                "exclusion_matrix": {},
            },
            "identity_clues": [],
        }
        cands = [{"name": "Will Marshall", "role": "guest", "aliases": []}]
        parsed = {
            "speakers": {
                "speaker_10": {
                    "role": "guest",
                    "identity_status": "strong",
                    "display_name": "Will Marshall",
                    "confidence": "strong",
                    "evidence_ids": ["E8"],
                },
                "speaker_6": {
                    "role": "guest",
                    "identity_status": "confirmed",
                    "display_name": "Will Marshall",
                    "confidence": "confirmed",
                    "evidence_ids": ["E8", "E9"],
                },
            }
        }
        grounded = speaker_names.verify_and_ground_prediction(
            "ep1",
            ["speaker_6", "speaker_10"],
            parsed,
            report,
            cands,
        )
        self.assertEqual(grounded["speakers"]["speaker_6"]["display_name"], "Will Marshall")
        self.assertIsNone(grounded["speakers"]["speaker_10"]["display_name"])
        self.assertEqual(grounded["speakers"]["speaker_10"]["identity_status"], "protected")
        self.assertEqual(grounded["speakers"]["speaker_10"]["role"], "insert")

    def test_verify_and_ground_blocks_short_unflagged_cluster_without_strong_score(self):
        report = {
            "speakers": {
                "speaker_9": {"speaking_seconds": 8.2, "turn_count": 1},
            },
            "cluster_diagnostics": {
                "speaker_9": {"risk_label": "low"},
            },
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "David Friedberg", "role": "host", "aliases": []}],
                "score_matrix": {"speaker_9": {"C1": 4}},
                "exclusion_matrix": {},
            },
            "identity_clues": [],
        }
        grounded = speaker_names.verify_and_ground_prediction(
            "ep2",
            ["speaker_9"],
            {
                "speakers": {
                    "speaker_9": {
                        "role": "host",
                        "identity_status": "strong",
                        "display_name": "David Friedberg",
                        "confidence": "strong",
                        "evidence_ids": ["E11"],
                    }
                }
            },
            report,
            [{"name": "David Friedberg", "role": "host", "aliases": []}],
        )
        self.assertIsNone(grounded["speakers"]["speaker_9"]["display_name"])
        self.assertEqual(grounded["speakers"]["speaker_9"]["identity_status"], "unresolved")

    def test_extract_candidates_from_metadata_covers_rich_podcast_patterns_and_rejects_noise(self):
        meta_bloomberg = {
            "title": "Inside the Mind of Anthropic CEO Dario Amodei | The Circuit | Extended Interview",
            "channel": "Bloomberg Originals",
            "description": (
                "Emily Chang sits down with Anthropic CEO Dario Amodei in a wide-ranging interview.\n"
                "00:00 Inside Anthropic\n"
            ),
            "public_lookup": {
                "channel_description": (
                    "Hosted by experts covering stories you haven't seen. "
                    "Our slate includes entertainment, influencers, innovators, launches."
                ),
                "oembed_author": "Bloomberg Originals",
            },
        }
        names_b = {c["name"]: c.get("role", "") for c in speaker_names.extract_candidates_from_metadata(meta_bloomberg)}
        self.assertIn("Dario Amodei", names_b)
        self.assertIn("Emily Chang", names_b)
        for bad in ("entertainment", "influencers", "innovators", "launches", "Bloomberg Originals"):
            self.assertNotIn(bad, names_b)

        meta_ls = {
            "title": "When AI Agents Run Businesses — Lukas Petersson and Axel Backlund of Andon Labs",
            "channel": "Latent Space",
            "description": "In this episode, Andon Labs cofounders Lukas Petersson and Axel Backlund join swyx and Vibhu.",
            "public_lookup": {"oembed_author": "Latent Space"},
        }
        names_ls = {c["name"] for c in speaker_names.extract_candidates_from_metadata(meta_ls)}
        self.assertEqual(names_ls, {"Lukas Petersson", "Axel Backlund", "swyx", "Vibhu"})

        meta_other = {
            "title": "All-In's Best Ideas Pitch Competition",
            "channel": "All-In Podcast",
            "description": (
                "Sebastian Mallaby spent three years interviewing Demis Hassabis.\n"
                "Suvretta Capital Management's Aaron Cowen pitches MGM.\n"
                "Boris Cherny joins Sequoia partner Lauren Reeder at AI Ascent.\n"
            ),
        }
        names_o = {c["name"] for c in speaker_names.extract_candidates_from_metadata(meta_other)}
        self.assertTrue({"Sebastian Mallaby", "Aaron Cowen", "Boris Cherny", "Lauren Reeder"}.issubset(names_o))

    def test_verify_and_ground_accepts_public_meta_person_and_rejects_hallucination(self):
        report = {
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}, "speaker_1": {"risk_label": "low"}},
            "evidence_packet": {"candidates": [], "score_matrix": {}, "exclusion_matrix": {}},
            "identity_clues": [],
        }
        public_meta = {
            "title": "A Conversation With Demis Hassabis' Biographer",
            "description": "Sebastian Mallaby spent three years researching the book with Jacob Effron.",
        }
        grounded = speaker_names.verify_and_ground_prediction(
            "ep_meta",
            ["speaker_0", "speaker_1"],
            {
                "speakers": {
                    "speaker_0": {"role": "guest", "identity_status": "strong", "display_name": "Sebastian Mallaby", "confidence": "strong"},
                    "speaker_1": {"role": "host", "identity_status": "strong", "display_name": "Totally Invented Name", "confidence": "strong"},
                }
            },
            report,
            [],
            public_meta=public_meta,
        )
        self.assertEqual(grounded["speakers"]["speaker_0"]["display_name"], "Sebastian Mallaby")
        self.assertIsNone(grounded["speakers"]["speaker_1"]["display_name"])

    def test_run_pipeline_offline_and_review_parser(self):
        meta_path = self.directory / "meta.json"
        meta_path.write_text(
            json.dumps({
                "title": "AI Chat With Guest Joon Sung Park",
                "channel": "Tech Pod",
                "description": "Sonya Huang interviews Joon Sung Park.",
            }),
            encoding="utf-8",
        )
        vp_path = self.directory / "vp.json"
        vp_path.write_text(
            json.dumps({"speaker_0": [{"profile_id": "p1", "name": "Joon Sung Park", "score": 0.91}]}),
            encoding="utf-8",
        )
        out = speaker_names.run_pipeline(
            self.source,
            metadata_path=meta_path,
            voiceprint_matches_path=vp_path,
            emit_prompt=True,
        )
        self.assertFalse(out["gateway_used"])
        self.assertIn("prompt_packet", out)
        self.assertEqual(out["prediction"]["speakers"]["speaker_0"]["display_name"], "Joon Sung Park")
        self.assertIn("speaker_0", out["voiceprint_matches"])

        parser = speaker_names.create_parser()
        parsed_review = parser.parse_args([
            "review",
            str(self.source),
            "--media",
            str(self.directory / "audio.wav"),
            "--no-browser",
            "--port",
            "0",
        ])
        self.assertEqual(parsed_review.command, "review")
        self.assertTrue(parsed_review.no_browser)

    def test_unicode_cjk_normalization_and_protection_guards(self):
        self.assertEqual(speaker_names.normalize_speaker_name("张三"), "张三")
        self.assertEqual(speaker_names.normalize_speaker_name("李四"), "李四")
        self.assertNotEqual(
            speaker_names.normalize_speaker_name("张三"),
            speaker_names.normalize_speaker_name("李四"),
        )

        # CJK candidate matching + brief medium-risk guard + excl_sc >= 6 without self-intro
        report = {
            "speakers": {
                "speaker_0": {"speaking_seconds": 120.0, "turn_count": 10},
                "speaker_1": {"speaking_seconds": 9.0, "turn_count": 1},
                "speaker_2": {"speaking_seconds": 80.0, "turn_count": 5},
                "speaker_3": {"speaking_seconds": 80.0, "turn_count": 5},
            },
            "cluster_diagnostics": {
                "speaker_0": {"risk_label": "low"},
                "speaker_1": {"risk_label": "medium"},
                "speaker_2": {"risk_label": "low"},
                "speaker_3": {"risk_label": "low"},
            },
            "evidence_packet": {
                "candidates": [
                    {"id": "C1", "name": "张三"},
                    {"id": "C2", "name": "李四"},
                    {"id": "C3", "name": "Wang Wu"},
                ],
                "score_matrix": {
                    "speaker_0": {"C1": 10},
                    "speaker_1": {"C2": 4},
                    "speaker_2": {"C3": 2},
                    "speaker_3": {"C3": 10},
                },
                "exclusion_matrix": {
                    "speaker_2": {"C3": 8},
                    "speaker_3": {"C3": 6},
                },
                "evidence_items": [
                    {"id": "E1", "type": "self_introduction", "target_speaker": "speaker_3", "candidate_id": "C3"},
                ],
            },
            "identity_clues": [],
        }
        cands = [{"name": "张三", "aliases": []}, {"name": "李四", "aliases": []}, {"name": "Wang Wu", "aliases": []}]
        parsed = {
            "speakers": {
                "speaker_0": {"role": "host", "identity_status": "confirmed", "display_name": "张三", "confidence": "confirmed"},
                "speaker_1": {"role": "guest", "identity_status": "strong", "display_name": "李四", "confidence": "strong"},
                "speaker_2": {"role": "guest", "identity_status": "strong", "display_name": "Wang Wu", "confidence": "strong"},
                "speaker_3": {"role": "guest", "identity_status": "confirmed", "display_name": "Wang Wu", "confidence": "confirmed"},
            }
        }
        grounded = speaker_names.verify_and_ground_prediction(
            "ep_cjk", ["speaker_0", "speaker_1", "speaker_2", "speaker_3"], parsed, report, cands
        )
        self.assertEqual(grounded["speakers"]["speaker_0"]["display_name"], "张三")
        self.assertIsNone(grounded["speakers"]["speaker_1"]["display_name"])
        self.assertIsNone(grounded["speakers"]["speaker_2"]["display_name"])
        self.assertEqual(grounded["speakers"]["speaker_3"]["display_name"], "Wang Wu")

        det = speaker_names.solve_deterministic({
            "speakers": {"speaker_0": {"speaking_seconds": 60.0, "turn_count": 4}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "medium"}},
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "Alice Smith", "role": "host"}],
                "score_matrix": {"speaker_0": {"C1": 12}},
                "exclusion_matrix": {},
                "evidence_items": [],
            },
        })
        self.assertFalse(det["speakers"]["speaker_0"]["enrollment_allowed"])

    def test_unicode_combining_marks_ambiguous_collision_deterministic_guards_and_untruncated_self_intro(self):
        # H2: combining marks must stay distinct (किरण != कुरण)
        self.assertNotEqual(
            speaker_names.normalize_speaker_name("किरण"),
            speaker_names.normalize_speaker_name("कुरण"),
        )
        # H2: colliding normalized candidates ("王·明" vs "王 明") only resolve on exact raw match; symbol-only names never match
        self.assertEqual(speaker_names.normalize_speaker_name("★"), "")
        self.assertEqual(speaker_names.normalize_speaker_name("☆"), "")

        report_col = {
            "speakers": {"speaker_0": {"speaking_seconds": 90.0, "turn_count": 5}, "speaker_1": {"speaking_seconds": 90.0, "turn_count": 5}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}, "speaker_1": {"risk_label": "low"}},
            "evidence_packet": {"candidates": [{"id": "C1", "name": "★"}, {"id": "C2", "name": "王·明"}, {"id": "C3", "name": "王 明"}], "score_matrix": {}, "exclusion_matrix": {}, "evidence_items": [], "self_intro_pairs": []},
            "identity_clues": [],
        }
        cands_col = [{"name": "★", "aliases": []}, {"name": "王·明", "aliases": []}, {"name": "王 明", "aliases": []}]
        grounded_col = speaker_names.verify_and_ground_prediction(
            "ep_col",
            ["speaker_0", "speaker_1"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "strong", "display_name": "☆", "confidence": "strong"}, "speaker_1": {"role": "guest", "identity_status": "strong", "display_name": "王_明", "confidence": "strong"}}},
            report_col,
            cands_col,
        )
        self.assertIsNone(grounded_col["speakers"]["speaker_0"]["display_name"])
        self.assertIsNone(grounded_col["speakers"]["speaker_1"]["display_name"])

        # M2: substring false positives ("éa" in Montréal, "张三" in 张三丰) must be rejected
        grounded_m2 = speaker_names.verify_and_ground_prediction(
            "ep_m2",
            ["speaker_0", "speaker_1"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "strong", "display_name": "éa", "confidence": "strong"}, "speaker_1": {"role": "guest", "identity_status": "strong", "display_name": "张三", "confidence": "strong"}}},
            report_col,
            [],
            public_meta={"title": "Montréal Tech", "description": "嘉宾：张三丰"},
        )
        self.assertIsNone(grounded_m2["speakers"]["speaker_0"]["display_name"])
        self.assertIsNone(grounded_m2["speakers"]["speaker_1"]["display_name"])

        # H1 + M3: solve_deterministic blocks medium brief clusters and excl >= 6 without self_intro, but preserves self_intro_pairs even if evidence_items truncated
        det_guarded = speaker_names.solve_deterministic({
            "speakers": {
                "speaker_0": {"speaking_seconds": 9.0, "turn_count": 1},
                "speaker_1": {"speaking_seconds": 63.0, "turn_count": 6},
                "speaker_2": {"speaking_seconds": 63.0, "turn_count": 6},
            },
            "cluster_diagnostics": {
                "speaker_0": {"risk_label": "medium"},
                "speaker_1": {"risk_label": "low"},
                "speaker_2": {"risk_label": "low"},
            },
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "Alice Smith", "role": "guest"}, {"id": "C2", "name": "Bob Jones", "role": "guest"}],
                "score_matrix": {"speaker_0": {"C1": 4}, "speaker_1": {"C1": 18}, "speaker_2": {"C2": 18}},
                "exclusion_matrix": {"speaker_1": {"C1": 8}, "speaker_2": {"C2": 6}},
                "evidence_items": [],
                "self_intro_pairs": [["speaker_2", "C2"]],
            },
        })
        self.assertIsNone(det_guarded["speakers"]["speaker_0"]["display_name"])
        self.assertIsNone(det_guarded["speakers"]["speaker_1"]["display_name"])
        self.assertEqual(det_guarded["speakers"]["speaker_2"]["display_name"], "Bob Jones")

        # Isolated brief-cluster guard: low-risk brief speaker (<15s, <=2 turns, no self-intro) with mid score (pos_sc=7 < 8)
        # must still be blocked by BOTH solve_deterministic and verify_and_ground_prediction.
        brief_low_rep = {
            "speakers": {
                "speaker_0": {"speaking_seconds": 10.0, "turn_count": 2},
                "speaker_1": {"speaking_seconds": 100.0, "turn_count": 8},
            },
            "cluster_diagnostics": {
                "speaker_0": {"risk_label": "low"},
                "speaker_1": {"risk_label": "low"},
            },
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "Alice Smith", "role": "guest"}, {"id": "C2", "name": "Bob Jones", "role": "host"}],
                "score_matrix": {"speaker_0": {"C1": 7}, "speaker_1": {"C2": 14}},
                "exclusion_matrix": {},
                "evidence_items": [],
                "self_intro_pairs": [],
            },
            "identity_clues": [],
        }
        brief_det = speaker_names.solve_deterministic(brief_low_rep)
        self.assertIsNone(brief_det["speakers"]["speaker_0"]["display_name"])
        self.assertEqual(brief_det["speakers"]["speaker_1"]["display_name"], "Bob Jones")
        brief_llm = speaker_names.verify_and_ground_prediction(
            "ep_brief_low",
            ["speaker_0", "speaker_1"],
            {
                "speakers": {
                    "speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "Alice Smith"},
                    "speaker_1": {"role": "host", "identity_status": "confirmed", "display_name": "Bob Jones"},
                }
            },
            brief_low_rep,
            [{"name": "Alice Smith", "aliases": []}, {"name": "Bob Jones", "aliases": []}],
        )
        self.assertIsNone(brief_llm["speakers"]["speaker_0"]["display_name"])
        self.assertEqual(brief_llm["speakers"]["speaker_1"]["display_name"], "Bob Jones")

        # Low-risk vs medium-risk positive/negative isolation on enrollment_allowed
        base_pkt = {
            "candidates": [{"id": "C1", "name": "Alice Smith", "role": "host"}],
            "score_matrix": {"speaker_0": {"C1": 12}},
            "exclusion_matrix": {},
            "evidence_items": [],
        }
        det_low = speaker_names.solve_deterministic({
            "speakers": {"speaker_0": {"speaking_seconds": 60.0, "turn_count": 4}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}},
            "evidence_packet": base_pkt,
        })
        det_med = speaker_names.solve_deterministic({
            "speakers": {"speaker_0": {"speaking_seconds": 60.0, "turn_count": 4}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "medium"}},
            "evidence_packet": base_pkt,
        })
        self.assertEqual(det_low["speakers"]["speaker_0"]["confidence"], "confirmed")
        self.assertTrue(det_low["speakers"]["speaker_0"]["enrollment_allowed"])
        self.assertEqual(det_med["speakers"]["speaker_0"]["confidence"], "confirmed")
        self.assertFalse(det_med["speakers"]["speaker_0"]["enrollment_allowed"])

        # Round 3 & 4 regressions: variation selectors / emoji-only names rejected cleanly while leading emoji strips cleanly;
        # symbol-only canonical candidate names (even with aliases or high deterministic score) rejected;
        # Ａlice vs Alice cid collision preserves exclusion; cross-field metadata boundary; >20 events keeps self_intro_speakers.
        self.assertEqual(speaker_names.normalize_speaker_name("❤️"), "")
        self.assertEqual(speaker_names.normalize_speaker_name("★\uFE0F"), "")
        self.assertEqual(speaker_names.normalize_speaker_name("🎙️Alice Smith"), "alice smith")

        sym_rep = {
            "speakers": {"speaker_0": {"speaking_seconds": 60.0, "turn_count": 4}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}},
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "★", "role": "guest"}],
                "score_matrix": {"speaker_0": {"C1": 14}},
                "exclusion_matrix": {},
                "evidence_items": [],
                "self_intro_pairs": [],
            },
            "identity_clues": [],
        }
        sym_out = speaker_names.verify_and_ground_prediction(
            "ep_sym",
            ["speaker_0"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "★"}}},
            sym_rep,
            [{"name": "★", "aliases": []}],
        )
        self.assertIsNone(sym_out["speakers"]["speaker_0"]["display_name"])

        vs_out = speaker_names.verify_and_ground_prediction(
            "ep_vs",
            ["speaker_0"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "❤️"}}},
            {
                "speakers": {"speaker_0": {"speaking_seconds": 60.0, "turn_count": 4}},
                "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}},
                "evidence_packet": {"candidates": [{"id": "C1", "name": "★\uFE0F"}], "score_matrix": {}, "exclusion_matrix": {}, "evidence_items": [], "self_intro_pairs": []},
                "identity_clues": [],
            },
            [{"name": "★\uFE0F", "aliases": []}],
        )
        self.assertIsNone(vs_out["speakers"]["speaker_0"]["display_name"])

        sym_alias_out = speaker_names.verify_and_ground_prediction(
            "ep_sym_alias",
            ["speaker_0"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "Alice"}}},
            sym_rep,
            [{"name": "★", "aliases": ["Alice"]}],
        )
        self.assertIsNone(sym_alias_out["speakers"]["speaker_0"]["display_name"])
        self.assertIsNone(speaker_names.solve_deterministic(sym_rep)["speakers"]["speaker_0"]["display_name"])

        col_rep = {
            "speakers": {"speaker_0": {"speaking_seconds": 80.0, "turn_count": 5}},
            "cluster_diagnostics": {"speaker_0": {"risk_label": "low"}},
            "evidence_packet": {
                "candidates": [{"id": "C1", "name": "Ａlice"}, {"id": "C2", "name": "Alice"}],
                "score_matrix": {"speaker_0": {"C2": 10}},
                "exclusion_matrix": {"speaker_0": {"C2": 8}},
                "evidence_items": [],
                "self_intro_pairs": [],
            },
            "identity_clues": [],
        }
        col_out = speaker_names.verify_and_ground_prediction(
            "ep_fw",
            ["speaker_0"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "confirmed", "display_name": "ally"}}},
            col_rep,
            [{"name": "Ａlice", "aliases": []}, {"name": "Alice", "aliases": ["ally"]}],
        )
        self.assertIsNone(col_out["speakers"]["speaker_0"]["display_name"])

        cross_out = speaker_names.verify_and_ground_prediction(
            "ep_cross",
            ["speaker_0"],
            {"speakers": {"speaker_0": {"role": "guest", "identity_status": "strong", "display_name": "Alice Smith"}}},
            sym_rep,
            [],
            public_meta={"title": "Interview with Alice", "channel": "Smith Podcast"},
        )
        self.assertIsNone(cross_out["speakers"]["speaker_0"]["display_name"])

        # >20 events in speaker_lead puts self_intro beyond events[:20], yet keeps self_intro_speakers and self_intro_pairs
        segs_22 = []
        for i in range(21):
            t0 = float(i * 12)
            segs_22.append({"id": str(i * 2), "start": t0, "end": t0 + 4.0, "speaker": "speaker_1", "text": "Bob Jones, what do you think?"})
            segs_22.append({"id": str(i * 2 + 1), "start": t0 + 4.5, "end": t0 + 9.0, "speaker": "speaker_0", "text": "Let us discuss that."})
        segs_22.extend([
            {"id": "42", "start": 260.0, "end": 300.0, "speaker": "speaker_1", "text": "Wait, I'm Bob Jones!"},
            {"id": "43", "start": 301.0, "end": 340.0, "speaker": "speaker_0", "text": "Nice."},
        ])
        rep_22 = speaker_names.build_inspection(
            self.source, {"segments": segs_22, "duration": 360.0}, 4, 30, [{"name": "Bob Jones", "aliases": []}], 10
        )
        lead_22 = rep_22["candidate_evidence"][0]["speaker_lead"]
        self.assertGreater(lead_22["event_count"], 20)
        self.assertEqual(len(lead_22["events"]), 20)
        self.assertFalse(any(ev.get("type") == "self_introduction" for ev in lead_22["events"]))
        self.assertIn("speaker_1", lead_22.get("self_intro_speakers", []))
        self.assertIn(["speaker_1", "C1"], rep_22["evidence_packet"].get("self_intro_pairs", []))


if __name__ == "__main__":
    unittest.main()
