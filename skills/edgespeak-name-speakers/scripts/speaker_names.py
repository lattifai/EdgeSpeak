"""Inspect and enrich EdgeSpeak diarized JSON with evidence-backed speaker names."""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import statistics
import sys
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any, Optional


IDENTITY_CLUE_PATTERNS = (
    re.compile(
        r"\b(my name is|welcome|joined by|speaking with|start with you)\b"
        r"|我是|我叫|欢迎|嘉宾|主持人|请到",
        re.IGNORECASE,
    ),
    # Preserve likely self-introductions without treating every "I am ..." as a name.
    re.compile(r"\b(?:I am|I'm)\s+[A-Z][\w'-]+"),
)

QUESTION_LIKE = re.compile(
    r"(?:[?？]\s*$)|(?:^\s*(?:who|what|when|where|why|how|do|does|did|is|are|"
    r"can|could|would|will|tell me|take me|walk me|give me)\b)",
    re.IGNORECASE,
)

INTRODUCTION_CUE = re.compile(
    r"\b(?:welcome|joined by|speaking with|start with you|over to you|meet|bring)\b",
    re.IGNORECASE,
)

NARRATOR_CUE = re.compile(
    r"\b(?:previously on|coming up|brought to you by|sponsored by|subscribe|"
    r"apply for|thanks to our partners|our official|this week on|legendary)\b",
    re.IGNORECASE,
)

BACKCHANNEL_WORDS = {
    "yeah", "yes", "yep", "yup", "no", "nah", "right", "sure", "ok", "okay",
    "uh-huh", "mm-hmm", "mhm", "hmm", "wow", "oh", "haha", "true", "exactly",
    "totally", "definitely", "interesting", "cool", "great", "nice", "gotcha",
}

LOWERCASE_AMBIGUOUS_NAME_PARTS = {
    "art", "bill", "bob", "cat", "can", "dan", "day", "grant", "hope", "jack",
    "joy", "lee", "long", "mark", "max", "may", "new", "park", "pat", "ray",
    "rob", "rose", "sam", "sue", "way", "will", "young",
}

NON_NAME_WORDS = {
    "a", "about", "ai", "all", "an", "and", "another", "api", "apis", "apocalypse",
    "apply", "art", "as", "at", "back", "be", "best", "biographer", "bloomberg", "build",
    "built", "business", "businesses", "by", "capital", "ceo", "channel", "chapter", "chapters",
    "check", "cio", "circuit", "claude", "code", "ceos", "cofounder", "cofounders", "comeback", "coming", "company", "competition",
    "conversation", "cover", "creators", "crypto", "czar", "day", "deepseek", "desc", "description",
    "discuss", "economics", "economic", "economy", "entertainment", "episode", "episodes", "every", "experts",
    "explore", "extended", "feat", "featuring", "follow", "for", "founder", "founders", "from",
    "fund", "future", "giants", "going", "goldmine", "guest", "guests", "here",
    "host", "hosted", "hosts", "how", "human", "humans", "idea", "ideas", "in", "influencers", "innovators",
    "inside", "instagram", "intelligence", "internet", "interview", "intro", "investor",
    "investors", "is", "joins", "journey", "lab", "labs", "launches", "learn", "linkedin", "liquidity",
    "live", "lost", "making", "market", "media", "meet", "mind", "model", "models", "more",
    "music", "my", "network", "new", "news", "next", "notes", "now", "of", "official", "on",
    "one", "only", "opus", "originals", "our", "out", "panel", "panelists", "partner",
    "partners", "picking", "pioneers", "pitch", "pitches", "podcast", "poker", "political", "predictions",
    "present", "previously", "public", "podcasting", "question", "reflecting", "research", "run",
    "saas", "scale", "selling", "share", "short", "show", "simulating", "slate", "smaller",
    "social", "solved", "space", "speaker", "speakers", "sponsored", "start", "stock", "stories", "studio", "studios", "subscribe",
    "summit", "talk", "talks", "taste", "team", "tech", "technologies", "technology",
    "that", "the", "their", "this", "threads", "tiktok", "time", "today", "top",
    "trades", "trends", "twitter", "unseen", "unsupervised", "learning", "vanish", "ventures",
    "vibe", "video", "videos", "viewpoints", "wall", "street", "watch", "week", "welcome", "welcomes",
    "what", "when", "where", "who", "why", "with", "work", "world", "writing", "year", "years",
    "you", "your", "youtube",
}

COMMON_ENGLISH_DICT_WORDS = NON_NAME_WORDS | {
    "able", "also", "always", "among", "around", "away", "because", "been", "before",
    "being", "better", "between", "both", "came", "come", "could", "does", "done",
    "down", "each", "even", "ever", "first", "found", "four", "gave", "give", "goes",
    "good", "great", "have", "having", "help", "high", "home", "into", "just", "keep",
    "kind", "know", "known", "last", "late", "left", "like", "line", "little", "long",
    "look", "made", "make", "many", "mean", "might", "most", "much", "must", "name",
    "need", "never", "note", "often", "only", "open", "other", "over", "part", "people",
    "place", "point", "post", "probably", "quite", "really", "right", "said", "same",
    "says", "seem", "seen", "self", "several", "should", "side", "since", "some",
    "something", "sometimes", "soon", "sort", "still", "stop", "such", "sure", "take",
    "tell", "than", "thank", "thanks", "them", "then", "there", "these", "they",
    "thing", "things", "think", "those", "though", "three", "through", "told", "took",
    "true", "turn", "turns", "under", "until", "used", "using", "very", "want", "well",
    "went", "were", "while", "will", "would", "wrote", "yeah", "your",
}

MIN_SPEAKER_LEAD_SCORE = 4
MIN_SPEAKER_LEAD_MARGIN = 2


class TranscriptError(ValueError):
    """Raised when a transcript or mapping is not safe to process."""


def load_transcript(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TranscriptError(f"input does not exist: {path}") from exc
    except json.JSONDecodeError as exc:
        raise TranscriptError(f"input is not valid JSON: {exc}") from exc

    if not isinstance(data, dict):
        raise TranscriptError("top-level JSON must be an object")
    segments = data.get("segments")
    if not isinstance(segments, list):
        raise TranscriptError("input must contain a segments array")
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            raise TranscriptError(f"segments[{index}] must be an object")
        if "speaker" not in segment:
            raise TranscriptError(
                f"segments[{index}] has no speaker key; transcribe with --diarize first"
            )
        speaker = segment["speaker"]
        if speaker is not None and not isinstance(speaker, str):
            raise TranscriptError(f"segments[{index}].speaker must be a string or null")
    return data


def compact_segment(
    segment: dict[str, Any], text_limit: int = 320, index: Optional[int] = None
) -> dict[str, Any]:
    text = " ".join(str(segment.get("text", "")).split())
    if len(text) > text_limit:
        text = f"{text[: text_limit - 1]}…"
    result = {
        "id": segment.get("id"),
        "start": segment.get("start"),
        "end": segment.get("end"),
        "speaker": segment.get("speaker"),
        "text": text,
    }
    if index is not None:
        result["index"] = index
    return result


def duration(segment: dict[str, Any]) -> float:
    start = segment.get("start")
    end = segment.get("end")
    if isinstance(start, (int, float)) and isinstance(end, (int, float)):
        return max(0.0, float(end) - float(start))
    return 0.0


def choose_samples(
    segments: list[dict[str, Any]],
    max_samples: int,
    positions: dict[int, int],
) -> list[dict[str, Any]]:
    if max_samples <= 0:
        return []

    first_count = min(2, max_samples)
    last_count = min(2, max(0, max_samples - first_count))
    longest_count = max_samples - first_count - last_count
    chosen = list(segments[:first_count])
    chosen.extend(
        sorted(segments, key=lambda item: len(str(item.get("text", ""))), reverse=True)[
            :longest_count
        ]
    )
    if last_count:
        chosen.extend(segments[-last_count:])

    unique: dict[int, dict[str, Any]] = {}
    for segment in chosen:
        unique[id(segment)] = segment
    ordered = sorted(unique.values(), key=lambda item: positions[id(item)])
    return [compact_segment(segment, index=positions[id(segment)]) for segment in ordered]


def is_identity_clue(text: str) -> bool:
    return any(pattern.search(text) for pattern in IDENTITY_CLUE_PATTERNS)


def load_roster(path: Path) -> list[dict[str, Any]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TranscriptError(f"roster does not exist: {path}") from exc
    except json.JSONDecodeError as exc:
        raise TranscriptError(f"roster is not valid JSON: {exc}") from exc

    if isinstance(data, dict):
        candidates = data.get("speakers")
    else:
        candidates = data
    if not isinstance(candidates, list):
        raise TranscriptError("roster must be an array or an object with a speakers array")

    normalized: list[dict[str, Any]] = []
    names: set[str] = set()
    for index, candidate in enumerate(candidates):
        if not isinstance(candidate, dict):
            raise TranscriptError(f"roster speaker {index} must be an object")
        name = candidate.get("name")
        if not isinstance(name, str) or not name.strip():
            raise TranscriptError(f"roster speaker {index}.name must be a non-empty string")
        name = name.strip()
        name_key = name.casefold()
        if name_key in names:
            raise TranscriptError(f"duplicate roster name: {name}")
        names.add(name_key)

        aliases = candidate.get("aliases", [])
        if not isinstance(aliases, list) or not all(
            isinstance(alias, str) and alias.strip() for alias in aliases
        ):
            raise TranscriptError(f"roster speaker {index}.aliases must be a string array")

        entry: dict[str, Any] = {
            "name": name,
            "aliases": [alias.strip() for alias in aliases],
        }
        for field in ("role", "affiliation", "kind"):
            value = candidate.get(field)
            if value is not None:
                if not isinstance(value, str) or not value.strip():
                    raise TranscriptError(
                        f"roster speaker {index}.{field} must be a non-empty string"
                    )
                entry[field] = value.strip()
        normalized.append(entry)
    return normalized


def candidate_term_details(candidate: dict[str, Any]) -> list[dict[str, str]]:
    name = candidate["name"]
    parts = [part for part in name.split() if len(part) >= 3]
    raw_details = [{"term": name, "kind": "canonical_name", "strength": "strong"}]
    raw_details.extend(
        {"term": alias, "kind": "alias", "strength": "strong"}
        for alias in candidate.get("aliases", [])
    )
    if len(parts) > 1:
        raw_details.extend(
            {
                "term": part,
                "kind": "family_name" if index == len(parts) - 1 else "name_part",
                "strength": "medium" if index == len(parts) - 1 else "weak",
            }
            for index, part in enumerate(parts)
        )

    details: list[dict[str, str]] = []
    seen: set[str] = set()
    for detail in raw_details:
        normalized = detail["term"].strip()
        key = normalized.casefold()
        if key and key not in seen:
            seen.add(key)
            details.append({**detail, "term": normalized})
    return sorted(details, key=lambda detail: len(detail["term"]), reverse=True)


def shared_roster_name_parts(
    candidates: list[dict[str, Any]],
) -> dict[str, list[str]]:
    owners: dict[str, set[str]] = defaultdict(set)
    spellings: dict[str, str] = {}
    for candidate in candidates:
        for detail in candidate_term_details(candidate):
            if detail["kind"] not in {"name_part", "family_name"}:
                continue
            key = detail["term"].casefold()
            owners[key].add(candidate["name"])
            spellings[key] = detail["term"]
    return {
        spellings[key]: sorted(names)
        for key, names in owners.items()
        if len(names) > 1
    }


def candidate_search_terms(
    candidate: dict[str, Any], ignored_terms: Optional[set[str]] = None
) -> list[str]:
    ignored_terms = ignored_terms or set()
    return [
        detail["term"]
        for detail in candidate_term_details(candidate)
        if detail["term"].casefold() not in ignored_terms
    ]


def exact_term_matches(text: str, terms: list[str]) -> list[str]:
    return [
        term
        for term in terms
        if re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE)
    ]


def _is_plausible_person_name(name: str) -> bool:
    cleaned = name.strip().strip(".,:;!?()[]{}\"'`~—–|-")
    if not cleaned or len(cleaned) < 3 or len(cleaned) > 60:
        return False
    if any(ch.isdigit() for ch in cleaned):
        return False
    tokens = [t.strip(".,:;!?()[]{}\"'`") for t in cleaned.split() if t.strip()]
    if not tokens or len(tokens) > 4:
        return False
    low_tokens = [t.casefold() for t in tokens]
    if len(tokens) == 1:
        # Single-word handles/mononyms only if lowercase-style handle (e.g. swyx) or explicit @handle
        return False
    if any(lt in NON_NAME_WORDS for lt in low_tokens):
        return False
    cap_count = sum(1 for t in tokens if t[0].isupper())
    return cap_count >= len(tokens) - 1 and tokens[0][0].isupper() and tokens[-1][0].isupper()


def _clean_candidate_span(raw: str) -> tuple[str, str]:
    """Clean a metadata span and extract `(person_name, optional_affiliation)`."""
    span = raw.replace("\u2019", "'").replace("\u2018", "'").strip()
    span = re.sub(r"^[@•*\-–—\s]+", "", span)
    span = re.sub(
        r"^(?:with|featuring|feat\.?|ft\.?|hosted by|moderated by|conversation with|guest|host|speaker)\s+",
        "",
        span,
        flags=re.IGNORECASE,
    ).strip()

    affiliation = ""
    # "<Org>'s <Name>"
    m_poss = re.match(r"^([A-Z][\w.&-]+(?:\s+[A-Z][\w.&-]+){0,2})'s\s+(.+)$", span)
    if m_poss:
        affiliation = m_poss.group(1).strip()
        span = m_poss.group(2).strip()

    # "<Name> of <Org>" / "<Name>, CEO of <Org>" / "<Name> (Org)"
    m_of = re.match(r"^(.+?)\s+(?:of|from|at)\s+([A-Z0-9][\w.&-]+(?:\s+[A-Z0-9][\w.&-]+){0,3})$", span)
    if m_of and not affiliation:
        span = m_of.group(1).strip()
        affiliation = m_of.group(2).strip()

    m_paren = re.match(r"^(.+?)\s*\(([^)]+)\)\s*$", span)
    if m_paren:
        span = m_paren.group(1).strip()
        if not affiliation:
            affiliation = m_paren.group(2).strip()

    span = re.sub(r"\s+(?:joins?|welcomes?|on|in|present|presents|cover|covers)\b.*$", "", span, flags=re.IGNORECASE).strip()
    span = span.strip(".,:;!?()[]{}\"'`—–|- ")
    return span, affiliation


def extract_candidates_from_metadata(meta: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract normalized candidate roster from public YouTube/podcast metadata."""
    by_key: dict[str, dict[str, Any]] = {}

    def add_candidate(
        name: str,
        *,
        role: str = "",
        affiliation: str = "",
        aliases: list[str] | None = None,
        source: str = "",
    ) -> None:
        cleaned = re.sub(r"\s+", " ", name.strip())
        if not cleaned:
            return
        # Allow explicit mononyms like "swyx" when from @handle, aliases, or explicit "join X and Y"
        is_mononym = " " not in cleaned and (
            bool(aliases) or source in {"handle", "explicit_join"}
        )
        if not is_mononym and not _is_plausible_person_name(cleaned):
            return
        if is_mononym and (cleaned.casefold() in NON_NAME_WORDS or cleaned.casefold() in COMMON_ENGLISH_DICT_WORDS):
            return
        key = cleaned.casefold()
        entry = by_key.get(key)
        if entry is None:
            entry = {
                "name": cleaned,
                "aliases": [],
            }
            if role:
                entry["role"] = role
            if affiliation:
                entry["affiliation"] = affiliation
            by_key[key] = entry
        else:
            if role and not entry.get("role"):
                entry["role"] = role
            if affiliation and not entry.get("affiliation"):
                entry["affiliation"] = affiliation
        for al in aliases or []:
            al_c = al.strip()
            if al_c and al_c.casefold() != key and al_c not in entry["aliases"]:
                entry["aliases"].append(al_c)

    title = str(meta.get("title", "")).replace("\u2019", "'")
    channel = str(meta.get("channel", "")).replace("\u2019", "'")
    description = str(meta.get("description", "")).replace("\u2019", "'")
    chapters = meta.get("chapters") or []
    pub = meta.get("public_lookup") or {}
    oembed_author = str(pub.get("oembed_author", "")).replace("\u2019", "'")
    channel_desc = str(pub.get("channel_description", "")).replace("\u2019", "'")

    # 1. Channel / oEmbed author host cues ("Show with First Last")
    for ch_src in (channel, oembed_author):
        if not ch_src:
            continue
        m_with = re.search(r"\bwith\s+([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})", ch_src, re.IGNORECASE)
        if m_with:
            add_candidate(m_with.group(1), role="host", source="channel")
        elif _is_plausible_person_name(ch_src):
            add_candidate(ch_src, role="host", source="channel")

    def _scan_rich_text(text: str, *, src_name: str) -> None:
        if not text:
            return
        # "<Org>'s <First Last>"
        for mp in re.finditer(
            r"\b([A-Z][\w.&-]+(?:\s+[A-Z][\w.&-]+){0,3})'s\s+([A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+){1,2})\b",
            text,
        ):
            aff_tokens = mp.group(1).strip().split()
            while len(aff_tokens) > 1 and aff_tokens[0].casefold() in {
                "a", "an", "the", "with", "by", "from", "in", "on", "at", "for", "of", "and", "to", "is", "are", "goldmine",
            }:
                aff_tokens.pop(0)
            aff_clean = " ".join(aff_tokens)
            add_candidate(mp.group(2), affiliation=aff_clean, source=src_name)
        # "<Org/Adj> <Role> <First Last> [and <First Last>]"
        for mr in re.finditer(
            r"\b([A-Z][A-Za-z0-9.&-]*(?:\s+[A-Z][A-Za-z0-9.&-]*)?)\s+"
            r"(?:CEO|CTO|CIO|CFO|COO|partners?|co-?founders?|founders?|president|chair(?:man|woman)?|director|professor|biographer|hosts?|editor)\s+"
            r"([A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+){1,2})(?:\s+(?:and|&)\s+([A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+){1,2}))?\b",
            text,
        ):
            aff_raw = mr.group(1).strip()
            aff = "" if aff_raw.casefold() in NON_NAME_WORDS else aff_raw
            role_h = "host" if re.search(r"\bhosts?\b", mr.group(0), re.IGNORECASE) else ""
            add_candidate(mr.group(2), role=role_h, affiliation=aff, source=src_name)
            if mr.group(3):
                add_candidate(mr.group(3), role=role_h, affiliation=aff, source=src_name)

    # 2. Channel description host lists: "A, B, C & D cover ..." / "Hosted by A and B"
    if channel_desc:
        m_list = re.search(
            r"([A-Z][\w'.-]+\s+[A-Z][\w'.-]+(?:\s*,\s*[A-Z][\w'.-]+\s+[A-Z][\w'.-]+)*(?:\s*(?:,|&|and)\s*[A-Z][\w'.-]+\s+[A-Z][\w'.-]+)+)\s+"
            r"(?:cover|discuss|host|explore|talk|interview|join)",
            channel_desc,
        )
        if m_list:
            for part in re.split(r"\s*(?:,|&|\band\b)\s*", m_list.group(1)):
                add_candidate(part, role="host", source="channel_desc")
        for m_hb in re.finditer(
            r"(?:hosted by|hosts?:?)\s+([^\n.]+)", channel_desc, re.IGNORECASE
        ):
            for part in re.split(r"\s*(?:,|&|\band\b)\s*", m_hb.group(1)):
                cand_n, aff = _clean_candidate_span(part)
                add_candidate(cand_n, role="host", affiliation=aff, source="channel_desc")

    # 3. Title patterns
    # 3a. "Name: ..."
    m_lead = re.match(r"^\s*([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2}):\s+", title)
    if m_lead:
        cand_n, aff = _clean_candidate_span(m_lead.group(1))
        add_candidate(cand_n, role="guest", affiliation=aff, source="title")

    # 3b. "With <Org>'s <Name>" / "feat. <Name>" / "| <Name>" / "— <Name1> and <Name2> of <Org>"
    title_clauses = re.split(r"\s*[|—–]\s*|\s+-\s+|\s+\bwith\b\s+", title, flags=re.IGNORECASE)
    for idx, clause in enumerate(title_clauses):
        clause = clause.strip()
        if not clause:
            continue
        _scan_rich_text(clause, src_name="title")
        # Extract @handles in title (e.g. "@AhmadAwais , CommandCode.ai")
        for mh in re.finditer(r"@([A-Za-z][A-Za-z0-9_]{2,30})", clause):
            handle = mh.group(1)
            spaced = re.sub(r"(?<!^)([A-Z])", r" \1", handle).strip()
            if _is_plausible_person_name(spaced):
                add_candidate(spaced, role="guest", aliases=[handle, f"@{handle}"], source="title")
        # Split "Name1 and Name2 of Org"
        clause_org = ""
        m_tail_of = re.search(r"\s+\bof\s+([A-Z0-9][\w.&-]+(?:\s+[A-Z0-9][\w.&-]+){0,3})\s*$", clause)
        if m_tail_of:
            clause_org = m_tail_of.group(1).strip()
            clause = clause[: m_tail_of.start()].strip()
        for sub in re.split(r"\s*(?:,|&|\band\b)\s*", clause):
            cand_n, aff = _clean_candidate_span(sub)
            if not aff and clause_org:
                aff = clause_org
            if cand_n:
                add_candidate(cand_n, role="guest" if idx > 0 or aff else "", affiliation=aff, source="title")
            # Also try possessive inside a longer title clause: "With Figma's Matt Colyer"
            for mp in re.finditer(
                r"\b([A-Z][\w.&-]+(?:\s+[A-Z][\w.&-]+){0,2})'s\s+([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})",
                sub,
            ):
                add_candidate(mp.group(2), role="guest", affiliation=mp.group(1), source="title")

    # 4. Chapters (person joins/welcomes/interviews/pitches cues)
    for ch in chapters:
        ctitle = str(ch.get("title", "")).replace("\u2019", "'")
        _scan_rich_text(ctitle, src_name="chapter")
        for pat in (
            r"^\s*(?:\([^)]+\)\s*)?([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})\s+(?:joins?|welcomes?|interviews?|presents?|pitches?|explains?)",
            r"\b(?:welcomes?|with)\s+([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})",
        ):
            for mc in re.finditer(pat, ctitle):
                add_candidate(mc.group(1), source="chapter")

    # 5. Description explicit patterns
    desc_lines = [ln.strip() for ln in description.splitlines() if ln.strip()]
    for idx, line in enumerate(desc_lines):
        _scan_rich_text(line, src_name="description")
        # "Follow Dan Loeb:" / "Guests:" / "Hosts:" / "Speakers:" / "Hosted by X and Y"
        m_follow = re.match(
            r"^(?:Follow|Guest|Guests|Host|Hosts|Speaker|Speakers|Featuring|Panelists?|Moderated by|Hosted by|Co-?hosted by)\s*:?\s+(.+?):?\s*$",
            line,
            re.IGNORECASE,
        )
        if m_follow:
            raw_span = m_follow.group(1)
            for sub in re.split(r"\s*(?:,|&|\band\b)\s*", raw_span):
                cand_n, aff = _clean_candidate_span(sub)
                role_h = "host" if re.match(r"^(?:host|co-?host|moderated)", line, re.IGNORECASE) else ""
                if cand_n:
                    add_candidate(cand_n, role=role_h, affiliation=aff, source="description")
        # "<Name> (Affiliation)" or "<Name> - Title at Org" in description lines
        for m_paren in re.finditer(
            r"\b([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})\s*\(([^)]{2,60})\)",
            line,
        ):
            add_candidate(m_paren.group(1), affiliation=m_paren.group(2).strip(), source="description")
        # "<Name> — <Title> at <Org>" or "<Name>, <Title> of <Org>"
        for m_role_bio in re.finditer(
            r"\b([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})\s*(?:,|—|–|-)\s*(?:co-?founder|founder|ceo|cto|cio|partner|professor|author|investor|host|creator)\b[^.\n]{0,50}?\b(?:of|at)\s+([A-Z0-9][\w.&-]+(?:\s+[A-Z0-9][\w.&-]+){0,3})",
            line,
            re.IGNORECASE,
        ):
            add_candidate(m_role_bio.group(1), affiliation=m_role_bio.group(2).strip(), source="description")
        # Explicit social handle mapping when on same/next line after "Follow X"
        m_handle = re.search(r"(?:x\.com|twitter\.com)/([A-Za-z0-9_]{2,30})", line, re.IGNORECASE)
        if m_handle and idx > 0:
            prev_m = re.match(r"^Follow\s+([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})\s*:?$", desc_lines[idx - 1], re.IGNORECASE)
            if prev_m:
                h = m_handle.group(1)
                add_candidate(prev_m.group(1), aliases=[f"@{h}"], source="description")
        # "<Host> sits down with / talks to <Guest>" AND "<Guest> talked/spoke/chatted with <Host>"
        for m_tw in re.finditer(
            r"(?:\b([A-Z][a-zA-Z'.-]+\s+[A-Z][a-zA-Z'.-]+)\s+)?(?i:\b(?:talked|spoke|speaks|chatted|chats|sat down|sits down|interviewed|joins?)\s+(?:with|by))\s+"
            r"([A-Z][\w'.-]+(?:\s+[A-Z][\w'.-]+){1,2})\b",
            line,
        ):
            if m_tw.group(1):
                add_candidate(m_tw.group(1), source="description")
            cand_n, aff = _clean_candidate_span(m_tw.group(2))
            if cand_n:
                add_candidate(cand_n, role="host" if "talked" in m_tw.group(0).lower() or "chatted" in m_tw.group(0).lower() else "", affiliation=aff, source="description")
        # "<Guests> join <Host1> [and <Host2>]" (allows explicit host mononyms like swyx)
        for m_join in re.finditer(
            r"\bjoins?\s+([A-Za-z][A-Za-z0-9_'.-]*(?:\s+[A-Z][a-zA-Z'.-]+){0,2})(?:\s+(?:and|&)\s+([A-Za-z][A-Za-z0-9_'.-]*(?:\s+[A-Z][a-zA-Z'.-]+){0,2}))?(?=\s+(?:to|on|at|for|in)\b|[.,;\n]|$)",
            line,
        ):
            for grp in (m_join.group(1), m_join.group(2)):
                if not grp:
                    continue
                cand_n, aff = _clean_candidate_span(grp)
                if cand_n:
                    add_candidate(cand_n, role="host", affiliation=aff, source="explicit_join")
        # Sentence/line-initial narrative person cues: "<First Last> spent/joins/welcomes/pitches..." or "<First Last>, creator/founder..."
        for m_narr in re.finditer(
            r"(?:^|[.\n]\s*|\)\s+)([A-Z][a-zA-Z'.-]+\s+[A-Z][a-zA-Z'.-]+)"
            r"(?:\s+(?:spent|wrote|founded|leads?|runs?|joins?|joined|welcomes?|sits?|sat|speaks?|explains?|pitches?|interviews?)\b|,\s+(?:creator|co-?founder|founder|CEO|CTO|author|partner)\b)",
            line,
        ):
            add_candidate(m_narr.group(1), source="description")

    # 6. Match loose x.com/handle or @handle against existing candidates as aliases,
    #    or extract mononyms like "swyx" if listed in "Follow X / @swyx"
    for m_at in re.finditer(r"(?<![\w.])@([A-Za-z][A-Za-z0-9_]{2,25})\b", description + "\n" + title):
        handle = m_at.group(1)
        h_low = handle.casefold()
        if h_low in {"theallinpod", "youtube", "instagram", "tiktok"}:
            continue
        matched_existing = False
        for key, entry in by_key.items():
            compact_name = re.sub(r"[^a-z0-9]", "", key)
            if h_low in compact_name or compact_name in h_low:
                if f"@{handle}" not in entry["aliases"]:
                    entry["aliases"].append(f"@{handle}")
                matched_existing = True
        if not matched_existing and handle.islower() and len(handle) >= 3:
            add_candidate(handle, source="handle")

    return list(by_key.values())


def _consonant_skeleton(word: str) -> str:
    w = re.sub(r"[^a-z]", "", word.casefold())
    if not w:
        return ""
    return w[0] + re.sub(r"[aeiouyh]", "", w[1:])


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if len(a) < len(b):
        a, b = b, a
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        curr = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            curr.append(min(curr[-1] + 1, prev[j] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def _detect_asr_aliases(
    segments: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
) -> dict[str, list[str]]:
    """Detect likely ASR phonetic misspellings of candidate name parts in transcript."""
    candidate_parts: dict[str, list[str]] = {}
    all_exact_cf: set[str] = set()
    for cand in candidates:
        parts = [p for p in cand["name"].split() if len(p) >= 4 and p.casefold() not in COMMON_ENGLISH_DICT_WORDS]
        candidate_parts[cand["name"]] = parts
        all_exact_cf.add(cand["name"].casefold())
        for p in cand["name"].split():
            all_exact_cf.add(p.casefold())
        for al in cand.get("aliases", []):
            all_exact_cf.add(al.casefold())

    token_counts: dict[str, tuple[str, int]] = {}
    for seg in segments:
        txt = str(seg.get("text", ""))
        for m in re.finditer(r"\b([A-Z][a-zA-Z'-]{2,})\b", txt):
            tok = m.group(1)
            cf = tok.casefold()
            if cf in all_exact_cf or cf in COMMON_ENGLISH_DICT_WORDS:
                continue
            prev = token_counts.get(cf)
            token_counts[cf] = (tok, (prev[1] if prev else 0) + 1)

    detected: dict[str, list[str]] = defaultdict(list)
    for cand_name, parts in candidate_parts.items():
        for part in parts:
            p_cf = part.casefold()
            p_skel = _consonant_skeleton(part)
            for cf, (tok, _cnt) in token_counts.items():
                if abs(len(cf) - len(p_cf)) > 2:
                    continue
                if cf[0] != p_cf[0] and p_skel[:1] != _consonant_skeleton(tok)[:1]:
                    continue
                ratio = difflib.SequenceMatcher(None, p_cf, cf).ratio()
                dist = _levenshtein(p_cf, cf)
                skel_match = bool(p_skel and p_skel == _consonant_skeleton(tok))
                if (dist <= 2 and ratio >= 0.68) or (skel_match and ratio >= 0.58):
                    if tok not in detected[cand_name]:
                        detected[cand_name].append(tok)
    return dict(detected)


def _affiliation_keywords(affiliation: str) -> list[str]:
    if not affiliation:
        return []
    parts = re.split(r"[(),;/|]+|\b(?:of|at|for)\b", affiliation, flags=re.IGNORECASE)
    kws: list[str] = []
    skip = {
        "ceo", "cio", "cto", "founder", "co-founder", "partner", "managing",
        "director", "professor", "author", "investor", "host", "white", "house",
        "the", "and", "inc", "llc", "capital", "ventures", "labs", "board",
    }
    for part in parts:
        p = part.strip()
        if len(p) >= 4 and p.casefold() not in skip and p not in kws:
            # Skip single generic words unless compound or distinctive
            words = p.split()
            if len(words) == 1 and words[0].casefold() in COMMON_ENGLISH_DICT_WORDS:
                continue
            kws.append(p)
    return kws


def is_self_introduction(text: str, term: str) -> bool:
    return bool(
        re.search(
            rf"\b(?:my name is|I am|I'm)\s+{re.escape(term)}(?!\w)",
            text,
            re.IGNORECASE,
        )
    )


def is_opening_address(text: str, term: str) -> bool:
    flags = 0 if term.casefold() in LOWERCASE_AMBIGUOUS_NAME_PARTS else re.IGNORECASE
    return bool(
        re.search(
            rf"^\s*(?:(?:hey|hi|well|so|now|okay|alright|and)\s+)?{re.escape(term)}(?!\w)\s*[,!:]",
            text,
            flags,
        )
    )


def is_mid_or_closing_vocative(text: str, term: str) -> bool:
    if "?" in text or "？" in text:
        return False
    flags = 0 if term.casefold() in LOWERCASE_AMBIGUOUS_NAME_PARTS else re.IGNORECASE
    patterns = (
        rf"(?:,\s*|thank you,?\s+|thanks,?\s+|over to you,?\s+|bring\s+|go to\s+){re.escape(term)}(?!\w)\s*[.!,]?\s*$",
        rf"\b(?:thank you|thanks|welcome|great to have you)\s+{re.escape(term)}(?!\w)",
    )
    return any(re.search(p, text, flags) for p in patterns)


def has_introduction_cue(text: str, term: str) -> bool:
    flags = 0 if term.casefold() in LOWERCASE_AMBIGUOUS_NAME_PARTS else re.IGNORECASE
    match = re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, flags)
    if match is None:
        return False
    return bool(INTRODUCTION_CUE.search(text[max(0, match.start() - 80) : match.start()]))


def is_named_question(text: str, term: str) -> bool:
    if "?" not in text and "？" not in text:
        return False
    flags = 0 if term.casefold() in LOWERCASE_AMBIGUOUS_NAME_PARTS else re.IGNORECASE
    match = re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, flags)
    if match is None:
        return False
    before = text[: match.start()]
    after = text[match.end() :]
    if re.search(r"\b(?:like|as|about)\s*$", before, re.IGNORECASE):
        return False
    if re.match(r"['’]s\b", after, re.IGNORECASE):
        return False
    return True


def _is_backchannel(text: str) -> bool:
    tokens = [re.sub(r"[^a-z'-]", "", w.casefold()) for w in text.split()]
    tokens = [t for t in tokens if t]
    return bool(tokens) and len(tokens) <= 3 and all(t in BACKCHANNEL_WORDS for t in tokens)


def nearest_other_speaker(
    segments: list[dict[str, Any]], index: int, direction: int
) -> Optional[dict[str, Any]]:
    current_speaker = segments[index].get("speaker")
    cursor = index + direction
    while 0 <= cursor < len(segments):
        segment = segments[cursor]
        speaker = segment.get("speaker")
        if speaker is not None and speaker != current_speaker:
            return compact_segment(segment, index=cursor)
        cursor += direction
    return None


def next_substantive_speaker(
    segments: list[dict[str, Any]], index: int, max_gap_sec: float = 12.0
) -> Optional[dict[str, Any]]:
    """Find next different speaker, skipping brief backchannels when within time budget."""
    current_speaker = segments[index].get("speaker")
    src_end = segments[index].get("end")
    cursor = index + 1
    skipped = 0
    first_other: Optional[dict[str, Any]] = None
    while cursor < len(segments) and skipped < 4:
        segment = segments[cursor]
        speaker = segment.get("speaker")
        if speaker is not None and speaker != current_speaker:
            seg_start = segment.get("start")
            if (
                isinstance(src_end, (int, float))
                and isinstance(seg_start, (int, float))
                and float(seg_start) - float(src_end) > max_gap_sec
            ):
                break
            comp = compact_segment(segment, index=cursor)
            if first_other is None:
                first_other = comp
            if not _is_backchannel(str(segment.get("text", ""))):
                return comp
            skipped += 1
        cursor += 1
    return first_other


def evidence_entry(
    segments: list[dict[str, Any]], index: int, matched_terms: Optional[list[str]] = None
) -> dict[str, Any]:
    result = {
        "segment": compact_segment(segments[index], index=index),
        "previous_other_speaker": nearest_other_speaker(segments, index, -1),
        "next_other_speaker": nearest_other_speaker(segments, index, 1),
    }
    if matched_terms is not None:
        result["matched_terms"] = matched_terms
    return result


def label_signal(
    segments: list[dict[str, Any]],
    index: int,
    match_details: list[dict[str, Any]],
) -> Optional[dict[str, Any]]:
    text = str(segments[index].get("text", ""))
    current_speaker = segments[index].get("speaker")

    for detail in match_details:
        if detail["self_introduction"] and current_speaker is not None:
            return {
                "type": "self_introduction",
                "target_speaker": current_speaker,
                "source_speaker": current_speaker,
                "weight": 12,
            }

    next_speaker = next_substantive_speaker(segments, index)
    if next_speaker is None:
        return None
    for detail in match_details:
        if is_opening_address(text, detail["term"]):
            return {
                "type": "opening_address_response",
                "target_speaker": next_speaker["speaker"],
                "source_speaker": current_speaker,
                "weight": 4,
            }
    for detail in match_details:
        if has_introduction_cue(text, detail["term"]):
            return {
                "type": "introduction_response",
                "target_speaker": next_speaker["speaker"],
                "source_speaker": current_speaker,
                "weight": 3,
            }
    for detail in match_details:
        if is_mid_or_closing_vocative(text, detail["term"]):
            return {
                "type": "vocative_response",
                "target_speaker": next_speaker["speaker"],
                "source_speaker": current_speaker,
                "weight": 4,
            }
    for detail in match_details:
        if is_named_question(text, detail["term"]):
            return {
                "type": "named_question_response",
                "target_speaker": next_speaker["speaker"],
                "source_speaker": current_speaker,
                "weight": 3,
            }
    return None


def speaker_lead(
    scores: dict[str, int], events: list[dict[str, Any]]
) -> dict[str, Any]:
    ranked = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    positive = [
        {"speaker": speaker, "score": score}
        for speaker, score in ranked
        if score > 0
    ]
    top_score = ranked[0][1] if ranked else 0
    runner_up_score = max(0, ranked[1][1]) if len(ranked) > 1 else 0
    margin = top_score - runner_up_score
    proposed = (
        ranked[0][0]
        if ranked
        and top_score >= MIN_SPEAKER_LEAD_SCORE
        and margin >= MIN_SPEAKER_LEAD_MARGIN
        else None
    )
    return {
        "speaker": proposed,
        "score": top_score if proposed is not None else None,
        "margin": margin if proposed is not None else None,
        "ranked_scores": positive,
        "event_count": len(events),
        "events": events[:20],
        "self_intro_speakers": sorted(
            {
                str(ev["target_speaker"])
                for ev in events
                if ev.get("type") == "self_introduction" and ev.get("target_speaker")
            }
        ),
    }


def build_candidate_evidence(
    segments: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    mentions_per_candidate: int,
) -> list[dict[str, Any]]:
    result = []
    asr_aliases = _detect_asr_aliases(segments, candidates)
    shared_parts = shared_roster_name_parts(candidates)
    shared_keys = {term.casefold() for term in shared_parts}
    aff_owners: dict[str, set[str]] = defaultdict(set)
    for candidate in candidates:
        for kw in _affiliation_keywords(str(candidate.get("affiliation", ""))):
            aff_owners[kw.casefold()].add(candidate["name"])
    shared_aff_keys = {kw for kw, owners in aff_owners.items() if len(owners) > 1}

    role_groups: dict[str, list[str]] = defaultdict(list)
    for candidate in candidates:
        role = candidate.get("role")
        if isinstance(role, str) and role:
            role_groups[role.casefold()].append(candidate["name"])

    for candidate in candidates:
        cand_with_asr = dict(candidate)
        extra_asr = asr_aliases.get(candidate["name"], [])
        merged_aliases = list(candidate.get("aliases", []))
        for al in extra_asr:
            if al not in merged_aliases:
                merged_aliases.append(al)
        cand_with_asr["aliases"] = merged_aliases

        details = candidate_term_details(cand_with_asr)
        # Mark detected ASR phonetic aliases as medium strength (context-gated)
        asr_cf = {a.casefold() for a in extra_asr}
        for d in details:
            if d["term"].casefold() in asr_cf and d["kind"] == "alias":
                d["strength"] = "medium"
                d["kind"] = "asr_alias"

        ignored = [
            detail["term"]
            for detail in details
            if detail["term"].casefold() in shared_keys
        ]
        terms = candidate_search_terms(cand_with_asr, shared_keys)
        details_by_term = {detail["term"].casefold(): detail for detail in details}
        bio_kws = [
            kw
            for kw in _affiliation_keywords(str(candidate.get("affiliation", "")))
            if kw.casefold() not in shared_aff_keys
        ]

        mentions = []
        scores: dict[str, int] = defaultdict(int)
        exclusion_scores: dict[str, int] = defaultdict(int)
        bio_hits: list[dict[str, Any]] = []
        bio_awarded_speakers: set[str] = set()
        signal_events = []
        matched_mention_count = 0
        strong_mentions = 0
        medium_mentions = 0
        weak_mentions = 0
        for index, segment in enumerate(segments):
            text = str(segment.get("text", ""))
            cur_spk = segment.get("speaker")
            matches = exact_term_matches(text, terms)
            if matches:
                matched_mention_count += 1
                match_details = [
                    {
                        **details_by_term[term.casefold()],
                        "self_introduction": is_self_introduction(text, term),
                    }
                    for term in matches
                ]
                if any(
                    detail["strength"] == "strong"
                    or detail["self_introduction"]
                    for detail in match_details
                ):
                    strong_mentions += 1
                elif any(
                    detail["strength"] == "medium" for detail in match_details
                ):
                    medium_mentions += 1
                else:
                    weak_mentions += 1
                signal = label_signal(segments, index, match_details)
                if signal is not None:
                    target = signal["target_speaker"]
                    scores[target] += signal["weight"]
                    source_speaker = signal["source_speaker"]
                    if source_speaker is not None and source_speaker != target:
                        scores[source_speaker] -= 1
                        exclusion_scores[source_speaker] += signal["weight"]
                    signal_events.append(
                        {
                            **signal,
                            "segment": compact_segment(segment, index=index),
                        }
                    )
                if len(mentions) < mentions_per_candidate:
                    entry = evidence_entry(segments, index, matches)
                    entry["match_details"] = match_details
                    if signal is not None:
                        entry["label_signal"] = signal
                    mentions.append(entry)

            if (
                cur_spk is not None
                and not matches
                and bio_kws
                and cur_spk not in bio_awarded_speakers
                and re.search(
                    r"\b(?:at|of|from)\s+[A-Z]|"
                    r"\b(?:we|I|our|my)\s+(?:founded|started|built|launched|created|run|lead|joined|work(?:ed)?\s+at)\b",
                    text,
                    re.IGNORECASE,
                )
            ):
                for kw in bio_kws:
                    if re.search(rf"(?<!\w){re.escape(kw)}(?!\w)", text, re.IGNORECASE):
                        scores[cur_spk] += 2
                        bio_awarded_speakers.add(cur_spk)
                        bio_hits.append(
                            {
                                "speaker": cur_spk,
                                "keyword": kw,
                                "segment": compact_segment(segment, index=index),
                            }
                        )
                        signal_events.append(
                            {
                                "type": "bio_ownership",
                                "target_speaker": cur_spk,
                                "source_speaker": cur_spk,
                                "weight": 2,
                                "segment": compact_segment(segment, index=index),
                            }
                        )
                        break

        role = candidate.get("role")
        role_key = role.casefold() if isinstance(role, str) else ""
        same_role_candidates = [
            name
            for name in role_groups.get(role_key, [])
            if name != candidate["name"]
        ]
        risks = []
        if ignored:
            risks.append("shared_roster_name_parts")
        if same_role_candidates:
            risks.append("same_role_candidates")
        if matched_mention_count and not strong_mentions:
            risks.append("partial_name_only")
        if matched_mention_count and not strong_mentions and not medium_mentions:
            risks.append("weak_name_parts_only")
        if not matched_mention_count:
            risks.append("no_text_matches")

        entry = dict(candidate)
        entry["asr_aliases_detected"] = extra_asr
        entry["search_terms"] = terms
        entry["ignored_shared_terms"] = ignored
        entry["same_role_candidates"] = same_role_candidates
        entry["match_summary"] = {
            "strong": strong_mentions,
            "medium": medium_mentions,
            "weak": weak_mentions,
            "total": matched_mention_count,
        }
        entry["risks"] = risks
        entry["mentions"] = mentions
        entry["bio_hits"] = bio_hits[:10]
        entry["exclusion_scores"] = dict(sorted(exclusion_scores.items()))
        entry["speaker_lead"] = speaker_lead(scores, signal_events)
        result.append(entry)

    lead_owners: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for entry in result:
        proposed = entry["speaker_lead"]["speaker"]
        if proposed is not None:
            lead_owners[proposed].append(entry)
    for speaker, owners in lead_owners.items():
        if len(owners) < 2:
            continue
        for entry in owners:
            entry["speaker_lead"]["blocked_speaker"] = speaker
            entry["speaker_lead"]["speaker"] = None
            entry["speaker_lead"]["score"] = None
            entry["speaker_lead"]["margin"] = None
            entry["risks"].append("speaker_lead_collision")
    return result


def compute_cluster_diagnostics(
    segments: list[dict[str, Any]],
    total_duration: float,
    speakers_summary: dict[str, Any],
    candidate_evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compute structural non-principal (insert/audience) risk features per cluster."""
    by_spk: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for seg in segments:
        spk = seg.get("speaker")
        if spk is not None:
            by_spk[spk].append(seg)

    # Track whether any candidate has strong self-intro or bio hit on this speaker
    strong_identity_speakers: set[str] = set()
    for ce in candidate_evidence:
        prop = ce["speaker_lead"].get("speaker")
        if prop and (ce["speaker_lead"].get("score") or 0) >= 6:
            strong_identity_speakers.add(prop)
        for bh in ce.get("bio_hits", []):
            strong_identity_speakers.add(bh["speaker"])

    max_end = max(
        [float(s.get("end", 0.0) or 0.0) for s in segments] + [float(total_duration or 0.0), 1.0]
    )
    diag: dict[str, Any] = {}
    for spk, stats in speakers_summary.items():
        items = by_spk.get(spk, [])
        starts = [float(s.get("start", 0.0) or 0.0) for s in items]
        ends = [float(s.get("end", 0.0) or 0.0) for s in items]
        first_start = min(starts) if starts else 0.0
        last_end = max(ends) if ends else 0.0
        span_ratio = round((last_end - first_start) / max_end, 4) if max_end > 0 else 0.0
        narrator_cues = sum(
            1 for s in items if NARRATOR_CUE.search(str(s.get("text", "")))
        )
        spk_sec = float(stats.get("speaking_seconds", 0.0) or 0.0)
        spk_share = float(stats.get("speaking_share", 0.0) or 0.0)
        turn_count = int(stats.get("turn_count", 0) or 0)
        q_rate = float(stats.get("question_like_rate", 0.0) or 0.0)

        reasons: list[str] = []
        risk_label = "low"
        has_strong_id = spk in strong_identity_speakers

        if narrator_cues >= 1 and spk_sec < 45.0 and span_ratio < 0.15 and not has_strong_id:
            risk_label = "high_insert"
            reasons.append("narrator_or_promo_cue_in_isolated_burst")
        elif (
            first_start > 0.35 * max_end
            and turn_count <= 4
            and spk_sec < 75.0
            and q_rate >= 0.25
            and not has_strong_id
        ):
            risk_label = "high_audience"
            reasons.append("late_short_question_burst")
        elif spk_sec < 25.0 and span_ratio < 0.08 and turn_count <= 3 and not has_strong_id:
            if first_start < 0.10 * max_end or last_end > 0.90 * max_end:
                risk_label = "high_insert"
                reasons.append("isolated_intro_or_outro_burst")
            else:
                risk_label = "medium"
                reasons.append("short_isolated_burst")

        diag[spk] = {
            "speaking_seconds": round(spk_sec, 2),
            "speaking_share": spk_share,
            "turn_count": turn_count,
            "first_start": round(first_start, 2),
            "last_end": round(last_end, 2),
            "time_span_ratio": span_ratio,
            "question_like_rate": q_rate,
            "narrator_cue_count": narrator_cues,
            "risk_label": risk_label,
            "risk_reasons": reasons,
        }
    return diag


def build_evidence_packet(
    segments: list[dict[str, Any]],
    speakers_summary: dict[str, Any],
    candidate_evidence: list[dict[str, Any]],
    cluster_diagnostics: dict[str, Any],
    max_chars: int = 9500,
) -> dict[str, Any]:
    """Build a compact, token-budgeted evidence packet shared across all LLM sizes."""
    cands_compact: list[dict[str, Any]] = []
    cand_id_map: dict[str, str] = {}
    for idx, ce in enumerate(candidate_evidence, 1):
        cid = f"C{idx}"
        cand_id_map[ce["name"]] = cid
        cands_compact.append(
            {
                "id": cid,
                "name": ce["name"],
                "role": ce.get("role", ""),
                "affiliation": ce.get("affiliation", ""),
                "asr_aliases": ce.get("asr_aliases_detected", []),
            }
        )

    score_matrix: dict[str, dict[str, int]] = {spk: {} for spk in speakers_summary}
    exclusion_matrix: dict[str, dict[str, int]] = {spk: {} for spk in speakers_summary}
    evidence_items: list[dict[str, Any]] = []
    ev_seen: set[tuple[str, str, int]] = set()
    self_intro_pairs: list[list[str]] = []
    seen_self_intro: set[tuple[str, str]] = set()

    for ce in candidate_evidence:
        cid = cand_id_map[ce["name"]]
        for rs in ce["speaker_lead"].get("ranked_scores", []):
            spk = rs["speaker"]
            if spk in score_matrix:
                score_matrix[spk][cid] = rs["score"]
        for spk, ex_sc in ce.get("exclusion_scores", {}).items():
            if spk in exclusion_matrix and ex_sc > 0:
                exclusion_matrix[spk][cid] = ex_sc
        for spk_si in ce["speaker_lead"].get("self_intro_speakers", []):
            pair = (str(spk_si), cid)
            if pair not in seen_self_intro:
                seen_self_intro.add(pair)
                self_intro_pairs.append([pair[0], pair[1]])
        for ev in ce["speaker_lead"].get("events", []):
            if ev.get("type") == "self_introduction" and ev.get("target_speaker"):
                pair = (str(ev["target_speaker"]), cid)
                if pair not in seen_self_intro:
                    seen_self_intro.add(pair)
                    self_intro_pairs.append([pair[0], pair[1]])
        for ev in ce["speaker_lead"].get("events", [])[:8]:
            seg = ev["segment"]
            key = (cid, ev["type"], int(seg.get("index", -1)))
            if key in ev_seen:
                continue
            ev_seen.add(key)
            evidence_items.append(
                {
                    "id": f"E{len(evidence_items) + 1}",
                    "candidate_id": cid,
                    "type": ev["type"],
                    "source_speaker": ev.get("source_speaker"),
                    "target_speaker": ev.get("target_speaker"),
                    "weight": ev.get("weight"),
                    "start": seg.get("start"),
                    "text": str(seg.get("text", ""))[:180],
                }
            )

    clusters_compact: dict[str, Any] = {}
    for spk in sorted(speakers_summary):
        diag = cluster_diagnostics.get(spk, {})
        samples = speakers_summary[spk].get("samples", [])
        clusters_compact[spk] = {
            "speaking_seconds": diag.get("speaking_seconds"),
            "speaking_share": diag.get("speaking_share"),
            "turn_count": diag.get("turn_count"),
            "time_span_ratio": diag.get("time_span_ratio"),
            "risk_label": diag.get("risk_label"),
            "risk_reasons": diag.get("risk_reasons", []),
            "samples": [
                {"start": s.get("start"), "text": str(s.get("text", ""))[:160]}
                for s in samples[:2]
            ],
        }

    packet: dict[str, Any] = {
        "candidates": cands_compact,
        "clusters": clusters_compact,
        "score_matrix": score_matrix,
        "exclusion_matrix": exclusion_matrix,
        "evidence_items": evidence_items[:32],
        "self_intro_pairs": self_intro_pairs,
    }

    # Shrink gracefully if needed to stay under max_chars
    if len(json.dumps(packet, ensure_ascii=False)) > max_chars:
        packet["evidence_items"] = evidence_items[:18]
        for cl in packet["clusters"].values():
            cl["samples"] = cl["samples"][:1]
    return packet


def _extract_self_intro_pairs(packet: dict[str, Any]) -> set[tuple[str, str]]:
    pairs: set[tuple[str, str]] = set()
    for item in packet.get("self_intro_pairs") or []:
        if isinstance(item, (list, tuple)) and len(item) == 2 and item[0] and item[1]:
            pairs.add((str(item[0]), str(item[1])))
    for ev in packet.get("evidence_items") or []:
        if ev.get("type") == "self_introduction" and ev.get("target_speaker") and ev.get("candidate_id"):
            pairs.add((str(ev["target_speaker"]), str(ev["candidate_id"])))
    return pairs


def _attribution_blocked(
    spk: str,
    cid: str,
    risk_label: str,
    report: dict[str, Any],
    packet: dict[str, Any],
    self_intro_pairs: set[tuple[str, str]],
) -> bool:
    """Shared brief-cluster and exclusion protection checks for deterministic & LLM outputs."""
    score_matrix = packet.get("score_matrix") or {}
    exclusion_matrix = packet.get("exclusion_matrix") or {}
    spk_stats = (report.get("speakers") or {}).get(spk) or {}
    diag = (report.get("cluster_diagnostics") or {}).get(spk) or {}
    spk_sec = float(spk_stats.get("speaking_seconds", diag.get("speaking_seconds", 0.0)) or 0.0)
    turn_cnt = int(spk_stats.get("turn_count", diag.get("turn_count", 0)) or 0)
    pos_sc = int(score_matrix.get(spk, {}).get(cid, 0)) if cid else 0

    if risk_label in ("low", "medium") and 0.0 < spk_sec < 15.0 and turn_cnt <= 2 and pos_sc < 8:
        return True
    if cid:
        excl_sc = int(exclusion_matrix.get(spk, {}).get(cid, 0))
        if excl_sc >= 6 and (spk, cid) not in self_intro_pairs:
            return True
    return False


def solve_deterministic(report: dict[str, Any]) -> dict[str, Any]:
    """Conservative many-to-one deterministic speaker resolver with bidirectional margins."""
    packet = report.get("evidence_packet") or {}
    cands = {c["id"]: c for c in packet.get("candidates", [])}
    score_matrix = packet.get("score_matrix", {})
    exclusion_matrix = packet.get("exclusion_matrix", {})
    cluster_diag = report.get("cluster_diagnostics", {})
    self_intro_pairs = _extract_self_intro_pairs(packet)
    speakers_out: dict[str, Any] = {}

    # Compute net score per (speaker, candidate_id) and rank speakers per candidate
    net_scores: dict[str, dict[str, int]] = {}
    cand_speaker_scores: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for spk in sorted((report.get("speakers") or {}).keys()):
        spk_scores = score_matrix.get(spk, {})
        spk_excl = exclusion_matrix.get(spk, {})
        ns: dict[str, int] = {}
        for cid, sc in spk_scores.items():
            net = int(sc) - int(spk_excl.get(cid, 0))
            if net > 0:
                ns[cid] = net
                cand_speaker_scores[cid].append((net, spk))
        net_scores[spk] = ns
    for cid in cand_speaker_scores:
        cand_speaker_scores[cid].sort(key=lambda item: (-item[0], item[1]))

    for spk in sorted((report.get("speakers") or {}).keys()):
        diag = cluster_diag.get(spk, {})
        risk_label = diag.get("risk_label", "low")
        if risk_label == "high_insert":
            speakers_out[spk] = {
                "role": "insert",
                "identity_status": "protected",
                "display_name": None,
                "confidence": "unresolved",
                "evidence_ids": [],
                "enrollment_allowed": False,
            }
            continue
        if risk_label == "high_audience":
            speakers_out[spk] = {
                "role": "audience",
                "identity_status": "protected",
                "display_name": None,
                "confidence": "unresolved",
                "evidence_ids": [],
                "enrollment_allowed": False,
            }
            continue

        ranked = sorted(
            ((net, cid) for cid, net in net_scores.get(spk, {}).items()),
            key=lambda item: (-item[0], item[1]),
        )

        if not ranked:
            speakers_out[spk] = {
                "role": "unknown",
                "identity_status": "unresolved",
                "display_name": None,
                "confidence": "unresolved",
                "evidence_ids": [],
                "enrollment_allowed": False,
            }
            continue

        top_score, top_cid = ranked[0]
        cand_runner_up = ranked[1][0] if len(ranked) > 1 else 0
        cand_margin = top_score - cand_runner_up

        # Bidirectional check: does spk also beat other speakers competing for top_cid?
        spk_comp = cand_speaker_scores.get(top_cid, [])
        best_spk_for_cid = spk_comp[0][1] if spk_comp else spk
        second_spk_score = spk_comp[1][0] if len(spk_comp) > 1 else 0
        spk_margin = top_score - second_spk_score
        bidirectional_ok = (best_spk_for_cid == spk and spk_margin >= MIN_SPEAKER_LEAD_MARGIN) or top_score >= 12

        cand = cands[top_cid]
        if (
            top_score >= MIN_SPEAKER_LEAD_SCORE
            and cand_margin >= MIN_SPEAKER_LEAD_MARGIN
            and bidirectional_ok
            and bool(normalize_speaker_name(cand.get("name", "")))
            and not _attribution_blocked(spk, top_cid, risk_label, report, packet, self_intro_pairs)
        ):
            conf = "confirmed" if top_score >= 10 else "strong"
            speakers_out[spk] = {
                "role": cand.get("role") or "person",
                "identity_status": conf,
                "display_name": cand["name"],
                "confidence": conf,
                "evidence_ids": [
                    ev["id"]
                    for ev in packet.get("evidence_items", [])
                    if ev["candidate_id"] == top_cid and ev.get("target_speaker") == spk
                ][:6],
                "enrollment_allowed": conf == "confirmed" and risk_label == "low",
            }
        else:
            speakers_out[spk] = {
                "role": "unknown",
                "identity_status": "unresolved",
                "display_name": None,
                "confidence": "unresolved",
                "evidence_ids": [],
                "enrollment_allowed": False,
            }
    return {"speakers": speakers_out}


def normalize_speaker_name(text: str) -> str:
    """Normalize a speaker display name or alias while preserving Unicode combining marks attached to L/N."""
    normalized = unicodedata.normalize("NFKC", unicodedata.normalize("NFKC", str(text)).casefold())
    tokens: list[str] = []
    cur: list[str] = []
    for ch in normalized:
        cat = unicodedata.category(ch)
        if cat and cat[0] in ("L", "N"):
            cur.append(ch)
        elif cat and cat[0] == "M" and cur:
            cur.append(ch)
        elif cur:
            tokens.append("".join(cur))
            cur.clear()
    if cur:
        tokens.append("".join(cur))
    return " ".join(tokens)


def _exact_casefold_name(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text)).strip().casefold()


def verify_and_ground_prediction(
    eid: str,
    anon_speakers: list[str],
    parsed: dict[str, Any] | None,
    report: dict[str, Any],
    candidates: list[dict[str, Any]],
    public_meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Post-LLM deterministic verification & protection gate."""
    packet = report.get("evidence_packet") or {}
    cluster_diag = report.get("cluster_diagnostics") or {}
    score_matrix = packet.get("score_matrix") or {}

    meta_fields: list[tuple[str, set[str]]] = []
    if isinstance(public_meta, dict):
        pub = public_meta.get("public_lookup") or {}
        raw_fields = [
            public_meta.get("title", ""),
            public_meta.get("channel", ""),
            public_meta.get("description", ""),
            pub.get("oembed_author", ""),
            pub.get("channel_description", ""),
            *[ch.get("title", "") for ch in (public_meta.get("chapters") or [])],
        ]
        for rf in raw_fields:
            fn = normalize_speaker_name(str(rf or ""))
            if fn:
                meta_fields.append((fn, set(fn.split())))

    cands_by_norm: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cands_by_exact: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cands_by_raw_lower: dict[str, list[dict[str, Any]]] = defaultdict(list)
    cids_by_norm: dict[str, list[str]] = defaultdict(list)
    cids_by_exact: dict[str, list[str]] = defaultdict(list)
    cids_by_raw: dict[str, list[str]] = defaultdict(list)
    for c_pkt in packet.get("candidates", []):
        cname = str(c_pkt["name"]).strip()
        if cname:
            cids_by_raw[cname].append(c_pkt["id"])
        ek = _exact_casefold_name(cname)
        if ek:
            cids_by_exact[ek].append(c_pkt["id"])
        nk = normalize_speaker_name(cname)
        if nk:
            cids_by_norm[nk].append(c_pkt["id"])
    for c in candidates:
        raw_cf = str(c["name"]).strip().casefold()
        if raw_cf:
            cands_by_raw_lower[raw_cf].append(c)
        c_ek = _exact_casefold_name(c["name"])
        if c_ek:
            cands_by_exact[c_ek].append(c)
        seen_norms: set[str] = set()
        nk = normalize_speaker_name(c["name"])
        if nk:
            seen_norms.add(nk)
            cands_by_norm[nk].append(c)
        for al in c.get("aliases", []):
            norm_al = normalize_speaker_name(str(al).lstrip("@"))
            if norm_al and norm_al not in seen_norms:
                seen_norms.add(norm_al)
                cands_by_norm[norm_al].append(c)
    self_intro_pairs = _extract_self_intro_pairs(packet)

    clue_norms: list[tuple[str, set[str]]] = []
    for cl in (report.get("identity_clues") or []):
        cl_norm = normalize_speaker_name(str(cl.get("segment", {}).get("text", "")))
        if cl_norm:
            clue_norms.append((cl_norm, set(cl_norm.split())))

    def _resolve_candidate(raw_disp: str) -> str | None:
        nk = normalize_speaker_name(raw_disp)
        if not nk:
            return None
        raw_hits = cands_by_raw_lower.get(raw_disp.strip().casefold(), [])
        if len(raw_hits) == 1:
            return raw_hits[0]["name"] if normalize_speaker_name(raw_hits[0]["name"]) else None
        ek = _exact_casefold_name(raw_disp)
        exact_hits = cands_by_exact.get(ek, [])
        if len(exact_hits) == 1:
            return exact_hits[0]["name"] if normalize_speaker_name(exact_hits[0]["name"]) else None
        if len(exact_hits) > 1:
            return None
        norm_hits = cands_by_norm.get(nk, [])
        if len(norm_hits) == 1:
            return norm_hits[0]["name"] if normalize_speaker_name(norm_hits[0]["name"]) else None
        return None

    def _resolve_cid(disp_name: str) -> str:
        raw_hits = cids_by_raw.get(disp_name.strip(), [])
        if len(raw_hits) == 1:
            return raw_hits[0]
        ek = _exact_casefold_name(disp_name)
        exact_hits = cids_by_exact.get(ek, [])
        if len(exact_hits) == 1:
            return exact_hits[0]
        nk = normalize_speaker_name(disp_name)
        if nk:
            hits = cids_by_norm.get(nk, [])
            if len(hits) == 1:
                return hits[0]
        return ""

    def _grounded_in_tokens(disp_norm: str, blob_norm: str, blob_tokens: set[str]) -> bool:
        if not disp_norm or not blob_norm:
            return False
        parts = disp_norm.split()
        if len(parts) >= 2:
            return f" {disp_norm} " in f" {blob_norm} "
        has_cjk_or_syllabic = any(
            unicodedata.name(ch, "").startswith(("CJK ", "HIRAGANA ", "KATAKANA ", "HANGUL "))
            for ch in disp_norm
        )
        return bool(has_cjk_or_syllabic and len(disp_norm) >= 2 and disp_norm in blob_tokens)

    raw_spks: dict[str, Any] = {}
    if isinstance(parsed, dict):
        if isinstance(parsed.get("speakers"), dict):
            raw_spks = parsed["speakers"]
        else:
            raw_spks = parsed

    out: dict[str, Any] = {}
    for spk in anon_speakers:
        diag = cluster_diag.get(spk, {})
        risk_label = diag.get("risk_label", "low")
        entry = raw_spks.get(spk)
        if isinstance(entry, str):
            entry = {"display_name": entry, "role": "person", "confidence": "strong"}
        if not isinstance(entry, dict):
            entry = {}

        role = str(entry.get("role", "unknown")).lower()
        conf = str(entry.get("confidence", "unresolved")).lower()
        status = str(entry.get("identity_status", "unresolved")).lower()
        disp = entry.get("display_name") or entry.get("name")
        ev_ids = entry.get("evidence_ids") if isinstance(entry.get("evidence_ids"), list) else []

        if isinstance(disp, str):
            disp = disp.strip()
            if not disp or disp.lower() in ("null", "none", "unknown", "unresolved", spk.lower()):
                disp = None
        else:
            disp = None

        if disp is not None:
            resolved_cand = _resolve_candidate(disp)
            if resolved_cand is not None:
                disp = resolved_cand
            else:
                disp_norm = normalize_speaker_name(disp)
                if not disp_norm:
                    disp = None
                else:
                    is_ambiguous = len(cands_by_norm.get(disp_norm, [])) > 1
                    grounded_in_meta = not is_ambiguous and any(
                        _grounded_in_tokens(disp_norm, fb, ft) for fb, ft in meta_fields
                    )
                    grounded_in_clue = not is_ambiguous and any(
                        _grounded_in_tokens(disp_norm, cn, ct) for cn, ct in clue_norms
                    )
                    if not grounded_in_meta and not grounded_in_clue:
                        disp = None

        if role in ("insert", "audience", "mixed") or status == "protected":
            disp = None
            status = "protected"
            conf = "unresolved"

        # Require pos_sc >= 8 to override a structural insert/audience flag
        if disp is not None and risk_label in ("high_insert", "high_audience"):
            cid = _resolve_cid(disp)
            pos_sc = int(score_matrix.get(spk, {}).get(cid, 0)) if cid else 0
            if pos_sc < 8:
                disp = None
                role = "insert" if risk_label == "high_insert" else "audience"
                status = "protected"
                conf = "unresolved"

        # Shared brief-cluster & exclusion protection checks
        if disp is not None:
            cid = _resolve_cid(disp)
            if _attribution_blocked(spk, cid, risk_label, report, packet, self_intro_pairs):
                disp = None
                status = "unresolved"
                conf = "unresolved"

        if disp is None and status in ("confirmed", "strong"):
            status = "unresolved"
            conf = "unresolved"
        if disp is not None and status not in ("confirmed", "strong"):
            status = conf if conf in ("confirmed", "strong") else "strong"

        enroll_ok = (
            disp is not None
            and status == "confirmed"
            and role not in ("insert", "audience", "mixed")
            and risk_label == "low"
        )
        out[spk] = {
            "role": role,
            "identity_status": status,
            "display_name": disp,
            "confidence": conf,
            "evidence_ids": ev_ids,
            "enrollment_allowed": enroll_ok,
        }
    return {"episode_id": eid, "speakers": out}


def build_inspection(
    source: Path,
    data: dict[str, Any],
    max_samples: int,
    dialogue_turns: int,
    candidates: Optional[list[dict[str, Any]]] = None,
    mentions_per_candidate: int = 12,
) -> dict[str, Any]:
    segments = data["segments"]
    positions = {id(segment): index for index, segment in enumerate(segments)}
    by_speaker: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unattributed = 0
    for segment in segments:
        speaker = segment["speaker"]
        if speaker is None:
            unattributed += 1
        else:
            by_speaker[speaker].append(segment)

    total_speaking = sum(duration(segment) for items in by_speaker.values() for segment in items)
    speakers: dict[str, Any] = {}
    for speaker in sorted(by_speaker):
        items = by_speaker[speaker]
        speaking = sum(duration(segment) for segment in items)
        character_counts = [len(str(item.get("text", ""))) for item in items]
        question_like_count = sum(
            bool(QUESTION_LIKE.search(str(item.get("text", "")))) for item in items
        )
        turn_count = sum(
            1
            for item in items
            if positions[id(item)] == 0
            or segments[positions[id(item)] - 1].get("speaker") != speaker
        )
        speakers[speaker] = {
            "segment_count": len(items),
            "turn_count": turn_count,
            "first_segment_index": positions[id(items[0])],
            "speaking_seconds": round(speaking, 3),
            "speaking_share": round(speaking / total_speaking, 4)
            if total_speaking
            else None,
            "character_count": sum(character_counts),
            "median_segment_characters": round(statistics.median(character_counts), 1),
            "question_like_segment_count": question_like_count,
            "question_like_rate": round(question_like_count / len(items), 4),
            "samples": choose_samples(items, max_samples, positions),
        }

    clues = [
        evidence_entry(segments, index)
        for index, segment in enumerate(segments)
        if is_identity_clue(str(segment.get("text", "")))
    ][:20]
    candidate_evidence = build_candidate_evidence(
        segments, candidates or [], mentions_per_candidate
    )
    lead_summary = [
        {
            "candidate": entry["name"],
            "speaker": entry["speaker_lead"]["speaker"],
            "score": entry["speaker_lead"]["score"],
            "margin": entry["speaker_lead"]["margin"],
            "blocked_speaker": entry["speaker_lead"].get("blocked_speaker"),
            "risks": entry["risks"],
        }
        for entry in candidate_evidence
        if entry["speaker_lead"]["speaker"] is not None
        or "blocked_speaker" in entry["speaker_lead"]
    ]
    total_dur = float(data.get("duration") or 0.0)
    cluster_diag = compute_cluster_diagnostics(segments, total_dur, speakers, candidate_evidence)
    evidence_packet = build_evidence_packet(
        segments, speakers, candidate_evidence, cluster_diag
    )
    closing_dialogue = [
        compact_segment(segment, index=index)
        for index, segment in enumerate(segments)
    ][-min(15, len(segments)) :] if segments else []

    return {
        "source": str(source),
        "segment_count": len(segments),
        "unattributed_segment_count": unattributed,
        "speakers": speakers,
        "opening_dialogue": [
            compact_segment(segment, index=index)
            for index, segment in enumerate(segments[: max(0, dialogue_turns)])
        ],
        "closing_dialogue": closing_dialogue,
        "identity_clues": clues,
        "speaker_leads": lead_summary,
        "candidate_evidence": candidate_evidence,
        "cluster_diagnostics": cluster_diag,
        "evidence_packet": evidence_packet,
    }


def parse_mapping(values: list[str]) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for value in values:
        if "=" not in value:
            raise TranscriptError(f"invalid mapping {value!r}; expected SPEAKER_ID=NAME")
        speaker, name = (part.strip() for part in value.split("=", 1))
        if not speaker or not name:
            raise TranscriptError(f"invalid mapping {value!r}; id and name must be non-empty")
        if speaker in mapping:
            raise TranscriptError(f"duplicate mapping for {speaker}")
        if any(ord(character) < 32 for character in name):
            raise TranscriptError(f"name for {speaker} contains a control character")
        mapping[speaker] = name
    if not mapping:
        raise TranscriptError("at least one --map SPEAKER_ID=NAME is required")
    return mapping


def apply_mapping(
    source: Path, destination: Path, data: dict[str, Any], mapping: dict[str, str]
) -> dict[str, Any]:
    if source.resolve() == destination.resolve():
        raise TranscriptError("output must differ from input; preserve the anonymous transcript")
    if destination.exists():
        raise TranscriptError(f"output already exists: {destination}")
    if not destination.parent.is_dir():
        raise TranscriptError(f"output directory does not exist: {destination.parent}")
    if "speaker_mapping" in data:
        raise TranscriptError("input already contains speaker_mapping; use the original transcript")

    labels = {
        segment["speaker"]
        for segment in data["segments"]
        if segment["speaker"] is not None
    }
    unknown = sorted(set(mapping) - labels)
    if unknown:
        raise TranscriptError(f"mapping contains labels not present in input: {', '.join(unknown)}")

    enriched = dict(data)
    enriched["speaker_mapping"] = mapping
    enriched_segments = []
    mapped_counts: dict[str, int] = defaultdict(int)
    for original in data["segments"]:
        segment = dict(original)
        speaker = segment["speaker"]
        if speaker is not None:
            segment["speaker_id"] = speaker
            if speaker in mapping:
                segment["speaker"] = mapping[speaker]
                mapped_counts[speaker] += 1
        enriched_segments.append(segment)
    enriched["segments"] = enriched_segments

    temporary_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            json.dump(enriched, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()

    return {
        "input": str(source),
        "output": str(destination),
        "mapping": mapping,
        "mapped_segment_counts": dict(sorted(mapped_counts.items())),
        "unresolved_speakers": sorted(labels - set(mapping)),
    }


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Inspect or enrich EdgeSpeak diarized transcript JSON."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    inspect_parser = subparsers.add_parser(
        "inspect", help="Summarize speaker evidence without changing the transcript"
    )
    inspect_parser.add_argument("input", type=Path)
    inspect_parser.add_argument("--samples-per-speaker", type=int, default=6)
    inspect_parser.add_argument("--dialogue-turns", type=int, default=30)
    inspect_parser.add_argument(
        "--roster",
        type=Path,
        help="JSON roster with names, roles, affiliations, and optional ASR aliases",
    )
    inspect_parser.add_argument(
        "--candidate",
        action="append",
        default=[],
        metavar="NAME",
        help="Add a candidate name without creating a roster file; repeat as needed",
    )
    inspect_parser.add_argument("--mentions-per-candidate", type=int, default=12)

    apply_parser = subparsers.add_parser(
        "apply", help="Write a named copy while preserving anonymous speaker IDs"
    )
    apply_parser.add_argument("input", type=Path)
    apply_parser.add_argument("--output", "-o", type=Path, required=True)
    apply_parser.add_argument(
        "--map",
        action="append",
        default=[],
        metavar="SPEAKER_ID=NAME",
        help="Repeat for each evidence-backed identity",
    )

    meta_parser = subparsers.add_parser(
        "extract-meta", help="Extract normalized candidate roster from public metadata JSON"
    )
    meta_parser.add_argument("metadata", type=Path)
    meta_parser.add_argument("--output", "-o", type=Path)

    solve_parser = subparsers.add_parser(
        "solve", help="Run deterministic speaker naming from transcript + optional metadata/roster"
    )
    solve_parser.add_argument("input", type=Path)
    solve_parser.add_argument("--roster", type=Path)
    solve_parser.add_argument("--metadata", type=Path)

    run_parser = subparsers.add_parser(
        "run",
        help="Run metadata extraction, evidence inspection, optional EdgeSpeak API matching/naming, and optional LLM prompt export",
    )
    run_parser.add_argument("input", type=Path)
    run_parser.add_argument("--metadata", type=Path)
    run_parser.add_argument("--roster", type=Path)
    run_parser.add_argument("--voiceprint-matches", type=Path)
    run_parser.add_argument("--gateway-url", default=os.environ.get("EDGESPEAK_GATEWAY_URL"))
    run_parser.add_argument("--emit-prompt", action="store_true")
    run_parser.add_argument("--output", "-o", type=Path)

    review_parser = subparsers.add_parser(
        "review",
        help="Launch the local 127.0.0.1 interactive review and voiceprint metadata adjustment UI",
    )
    review_parser.add_argument("input", type=Path)
    review_parser.add_argument("--inspection", type=Path)
    review_parser.add_argument("--prediction", type=Path)
    review_parser.add_argument("--metadata", type=Path)
    review_parser.add_argument("--roster", type=Path)
    review_parser.add_argument("--media", type=Path)
    review_parser.add_argument("--gateway-url", default=os.environ.get("EDGESPEAK_GATEWAY_URL"))
    review_parser.add_argument("--output", "-o", type=Path)
    review_parser.add_argument("--port", type=int, default=0)
    review_parser.add_argument("--no-browser", action="store_true")
    return parser


def _load_review_ui_module() -> Any:
    import importlib.util

    ui_path = Path(__file__).with_name("speaker_review_ui.py")
    spec = importlib.util.spec_from_file_location("speaker_review_ui", ui_path)
    if spec is None or spec.loader is None:
        raise TranscriptError(f"speaker_review_ui.py not found at {ui_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _merge_candidates(
    roster_path: Path | None,
    metadata_path: Path | None,
    extra_candidates: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    candidates = load_roster(roster_path) if roster_path else []
    meta_obj: dict[str, Any] = {}
    if metadata_path:
        try:
            meta_obj = json.loads(metadata_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TranscriptError(f"metadata does not exist: {metadata_path}") from exc
        except json.JSONDecodeError as exc:
            raise TranscriptError(f"metadata is not valid JSON: {exc}") from exc
        known = {c["name"].casefold() for c in candidates}
        for cand in extract_candidates_from_metadata(meta_obj):
            if cand["name"].casefold() not in known:
                candidates.append(cand)
                known.add(cand["name"].casefold())
    if extra_candidates:
        known = {c["name"].casefold() for c in candidates}
        for cand in extra_candidates:
            nm = str(cand.get("name") or "").strip()
            if nm and nm.casefold() not in known:
                candidates.append(cand)
                known.add(nm.casefold())
    return candidates, meta_obj


def run_pipeline(
    input_path: Path,
    *,
    metadata_path: Path | None = None,
    roster_path: Path | None = None,
    voiceprint_matches_path: Path | None = None,
    gateway_url: str | None = None,
    emit_prompt: bool = False,
) -> dict[str, Any]:
    """Run unified metadata -> evidence -> optional Gateway API naming -> prompt packet pipeline."""
    data = load_transcript(input_path)
    candidates, meta_obj = _merge_candidates(roster_path, metadata_path)

    vp_matches: dict[str, Any] = {}
    if voiceprint_matches_path:
        try:
            loaded_vp = json.loads(voiceprint_matches_path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise TranscriptError(f"voiceprint matches file does not exist: {voiceprint_matches_path}") from exc
        except json.JSONDecodeError as exc:
            raise TranscriptError(f"voiceprint matches file is not valid JSON: {exc}") from exc
        if isinstance(loaded_vp, dict):
            vp_matches = loaded_vp

    gateway_profiles: list[dict[str, Any]] = []
    gateway_used = False
    gateway_prediction: dict[str, Any] | None = None
    if gateway_url:
        ui_mod = _load_review_ui_module()
        try:
            gw = ui_mod.GatewayApiClient(gateway_url, gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY"))
            gateway_profiles = gw.list_profiles()
            extra = [
                {
                    "name": p["name"],
                    "aliases": p.get("aliases") or [],
                    **({"affiliation": p["affiliation"]} if p.get("affiliation") else {}),
                }
                for p in gateway_profiles
                if isinstance(p.get("name"), str) and p["name"].strip()
            ]
            candidates, _ = _merge_candidates(None, None, extra_candidates=candidates + extra)
            gateway_prediction = gw.request_json(
                "POST",
                "/v1/speaker/name",
                {
                    "segments": [
                        {
                            "start": float(seg.get("start") or 0.0),
                            "end": float(seg.get("end") or 0.0),
                            "speaker": seg.get("speaker"),
                            "text": str(seg.get("text") or ""),
                        }
                        for seg in data.get("segments", [])
                    ],
                    "candidates": [
                        {
                            "name": c["name"],
                            "role": c.get("role"),
                            "affiliation": c.get("affiliation"),
                            "aliases": c.get("aliases") or [],
                        }
                        for c in candidates
                    ],
                    "voiceprint_matches": vp_matches,
                    "total_duration": float(data.get("duration") or 0.0) or None,
                },
            )
            gateway_used = True
        except Exception as exc:
            raise TranscriptError(f"EdgeSpeak gateway request failed: {exc}") from exc

    inspection = build_inspection(input_path, data, 6, 40, candidates, 12)
    prediction = gateway_prediction if gateway_prediction is not None else solve_deterministic(inspection)
    out: dict[str, Any] = {
        "source": str(input_path),
        "gateway_used": gateway_used,
        "gateway_profile_count": len(gateway_profiles),
        "candidates": candidates,
        "voiceprint_matches": vp_matches,
        "inspection": inspection,
        "prediction": prediction,
    }
    if emit_prompt:
        out["prompt_packet"] = {
            "episode_metadata": {
                k: meta_obj.get(k)
                for k in ("title", "channel", "chapters", "description", "public_lookup")
                if k in meta_obj
            },
            "evidence_packet": inspection.get("evidence_packet"),
            "speaker_samples": {
                spk: {
                    "speaking_seconds": info.get("speaking_seconds"),
                    "speaking_share": info.get("speaking_share"),
                    "turn_count": info.get("turn_count"),
                    "risk_label": (inspection.get("cluster_diagnostics") or {}).get(spk, {}).get("risk_label", "low"),
                    "samples": info.get("samples", [])[:4],
                }
                for spk, info in (inspection.get("speakers") or {}).items()
            },
            "opening_dialogue": inspection.get("opening_dialogue", [])[:25],
            "closing_dialogue": inspection.get("closing_dialogue", [])[-10:],
            "voiceprint_matches": vp_matches,
        }
    return out


def main() -> int:
    parser = create_parser()
    args = parser.parse_args()
    try:
        if args.command == "extract-meta":
            try:
                meta_obj = json.loads(args.metadata.read_text(encoding="utf-8"))
            except FileNotFoundError as exc:
                raise TranscriptError(f"metadata does not exist: {args.metadata}") from exc
            except json.JSONDecodeError as exc:
                raise TranscriptError(f"metadata is not valid JSON: {exc}") from exc
            roster = extract_candidates_from_metadata(meta_obj)
            result = {"speakers": roster}
            if args.output:
                args.output.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        elif args.command == "solve":
            data = load_transcript(args.input)
            candidates, _ = _merge_candidates(args.roster, args.metadata)
            inspection = build_inspection(args.input, data, 6, 30, candidates, 12)
            result = solve_deterministic(inspection)
        elif args.command == "run":
            result = run_pipeline(
                args.input,
                metadata_path=args.metadata,
                roster_path=args.roster,
                voiceprint_matches_path=args.voiceprint_matches,
                gateway_url=args.gateway_url,
                emit_prompt=args.emit_prompt,
            )
            if args.output:
                args.output.write_text(
                    json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8",
                )
        elif args.command == "review":
            data = load_transcript(args.input)
            candidates, _ = _merge_candidates(args.roster, args.metadata)
            if args.inspection and args.inspection.exists():
                inspection = json.loads(args.inspection.read_text(encoding="utf-8"))
            else:
                inspection = build_inspection(args.input, data, 6, 40, candidates, 12)
            if args.prediction and args.prediction.exists():
                prediction = json.loads(args.prediction.read_text(encoding="utf-8"))
            else:
                prediction = solve_deterministic(inspection)
            ui_mod = _load_review_ui_module()
            out_path = args.output or args.input.with_name(f"{args.input.stem}.named.json")
            gw = ui_mod.GatewayApiClient(args.gateway_url, gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY"))
            app = ui_mod.ReviewAppState(
                transcript_path=args.input,
                output_path=out_path,
                master_transcript=data,
                inspection=inspection,
                prediction=prediction,
                media_path=args.media,
                gateway=gw,
            )
            return ui_mod.serve_review_ui(app, port=args.port, open_browser=not args.no_browser)
        else:
            data = load_transcript(args.input)
            if args.command == "inspect":
                if (
                    args.samples_per_speaker < 0
                    or args.dialogue_turns < 0
                    or args.mentions_per_candidate < 0
                ):
                    raise TranscriptError("inspection limits must be non-negative")
                candidates = load_roster(args.roster) if args.roster else []
                known_names = {candidate["name"].casefold() for candidate in candidates}
                for name in args.candidate:
                    name = name.strip()
                    if not name:
                        raise TranscriptError("--candidate must be a non-empty name")
                    if name.casefold() not in known_names:
                        candidates.append({"name": name, "aliases": []})
                        known_names.add(name.casefold())
                result = build_inspection(
                    args.input,
                    data,
                    args.samples_per_speaker,
                    args.dialogue_turns,
                    candidates,
                    args.mentions_per_candidate,
                )
            else:
                result = apply_mapping(
                    args.input, args.output, data, parse_mapping(args.map)
                )
    except TranscriptError as exc:
        parser.exit(2, f"error: {exc}\n")

    json.dump(result, sys.stdout, ensure_ascii=False, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
