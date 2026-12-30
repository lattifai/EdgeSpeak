"""Shared request validation and wire descriptions; no HTTP or process ownership."""
from __future__ import annotations
import json
import math
import re
from dataclasses import dataclass
from numbers import Real, Integral
from itertools import islice
from typing import Any, Iterable, Mapping, Sequence, TypeVar
from ._input_audio import AudioInput, AudioPlan, prepare_audio, prepare_batch, MAX_MEMORY_AUDIO_BYTES
from ._reference import reference_input

_T = TypeVar("_T")

def _materialize(value: Iterable[_T], name: str, *, limit: int | None = None) -> list[_T]:
    """Consume an iterable exactly once and never split a string into characters."""
    if isinstance(value, (str, bytes, Mapping)):
        raise ValueError(f"{name} must be a sequence of items, not a string or mapping.")
    try:
        iterator = iter(value)
    except TypeError:
        raise ValueError(f"{name} must be a sequence of items.") from None
    # Errors raised by user iterator code must retain their original traceback.
    return list(iterator if limit is None else islice(iterator, limit))


def _finite_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, Real):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _sentence_options(*, threshold=None, paragraph_threshold=None,
                      semantic_sentence_enabled=None, min_chars=None, max_chars=None,
                      start_margin=None, end_margin=None):
    if semantic_sentence_enabled is not None and type(semantic_sentence_enabled) is not bool:
        raise ValueError("semantic_sentence_enabled must be a boolean.")
    for name, value in (("threshold", threshold), ("paragraph_threshold", paragraph_threshold)):
        if value is not None and (not _finite_number(value) or not 0 <= value <= 1):
            raise ValueError(f"{name} must be a finite number from 0 to 1.")
    for name, value in (("min_chars", min_chars), ("max_chars", max_chars)):
        if value is not None and (type(value) is not int or not 0 <= value <= 65535):
            raise ValueError(f"{name} must be an integer from 0 to 65535.")
    for name, value in (("start_margin", start_margin), ("end_margin", end_margin)):
        if value is not None and (not _finite_number(value) or value < 0):
            raise ValueError(f"{name} must be finite non-negative seconds.")


def _json_numbers(value):
    if isinstance(value, Mapping):
        return {key: _json_numbers(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_numbers(item) for item in value]
    if isinstance(value, Integral) and not isinstance(value, (int, bool)):
        return int(value)
    if isinstance(value, Real) and not isinstance(value, (int, float, bool)):
        return float(value)
    return value


def _json_body(values: Mapping[str, Any], options: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if options is not None and not isinstance(options, Mapping):
        raise ValueError("options must be a mapping of protocol extension fields.")
    if options and any(key in values for key in options):
        raise ValueError("options cannot override explicitly named parameters.")
    body = {key: value for key, value in values.items() if value is not None}
    if options:
        body.update(options)
    if any(not isinstance(key, str) for key in body):
        raise ValueError("JSON field names must be strings.")
    try:
        body = _json_numbers(body)
        json.dumps(body, allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Request fields must be finite JSON values.") from None
    return body


def _message_list(messages: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    values = _materialize(messages, "messages")
    if not values or any(not isinstance(value, Mapping) for value in values):
        raise ValueError("messages must be a non-empty sequence of message mappings.")
    return [dict(value) for value in values]


def _model_id(model: str) -> None:
    if not isinstance(model, str) or not model.strip() or len(model.encode("utf-8")) > 512:
        raise ValueError("model must be a non-empty ID up to 512 UTF-8 bytes.")


def _generation_scalars(temperature, top_p, token_limit):
    if temperature is not None and (not _finite_number(temperature) or temperature < 0):
        raise ValueError("temperature must be a finite non-negative number.")
    if top_p is not None and (not _finite_number(top_p) or not 0 <= top_p <= 1):
        raise ValueError("top_p must be a finite number from 0 to 1.")
    if token_limit is not None and (type(token_limit) is not int or token_limit <= 0):
        raise ValueError("output-token limits must be positive integers.")



@dataclass
class AudioRequest:
    route: str
    audio: AudioPlan | list[AudioPlan]
    fields: dict[str, Any]
    response_text: bool = False
    stream_format: str | None = None
    capability: str | tuple[str, ...] | None = None

# Checked even against a CLI service the SDK started itself: that CLI may be an older install.
_ALWAYS_CHECKED_CAPABILITIES = frozenset({"diff_alignment", "overlap_alignment", "diarization_model_selection",
                                          "transcription_diarization_model_selection", "alignment_word_boundaries",
                                          "alignment_lyric_input", "alignment_native_frame_shift",
                                          "alignment_languages", "diff_alignment_compact", "overlap_alignment_compact",
                                          "transcription_diarization_options", "transcription_pause_options",
                                          "alignment_diarization_options"})

def capabilities_to_check(capability: str | tuple[str, ...] | None, attached: bool) -> tuple[str, ...]:
    names = () if capability is None else (capability,) if isinstance(capability, str) else capability
    return tuple(name for name in names if attached or name in _ALWAYS_CHECKED_CAPABILITIES)


def _speaker_fields(diarize, diarization, diarization_model, num_speakers, max_pause, *, implicit=False):
    if diarize is not None and type(diarize) is not bool:
        raise ValueError("diarize must be a boolean.")
    if max_pause is not None:
        if not _finite_number(max_pause):
            raise ValueError("max_pause must be finite.")
        max_pause = _json_numbers(max_pause)
        if not (max_pause == 0 or .2 <= max_pause <= 60):
            raise ValueError("max_pause must be 0 or between 0.2 and 60 seconds.")
    if num_speakers is not None and (type(num_speakers) is not int or not 1 <= num_speakers <= 32):
        raise ValueError("num_speakers must be an integer from 1 to 32.")
    if diarization_model is not None and (not isinstance(diarization_model, str) or not diarization_model.strip()):
        raise ValueError("diarization_model must be a non-empty model name.")
    if diarization is not None:
        if diarize is False or num_speakers is not None or diarization_model is not None:
            raise ValueError("diarization conflicts with diarize=False, num_speakers or diarization_model.")
        if not isinstance(diarization, Mapping) or not isinstance(diarization.get("segments"), list):
            raise ValueError("diarization must contain a segments array.")
        try:
            diarization = _json_numbers(diarization)
            size = len(json.dumps(diarization, ensure_ascii=False, allow_nan=False).encode())
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise ValueError("diarization must contain finite JSON values.") from None
        if size > 8 * 1024 * 1024:
            raise ValueError("diarization exceeds 8 MiB.")
    elif not (implicit or diarize) and (num_speakers is not None or diarization_model is not None):
        raise ValueError("num_speakers and diarization_model require diarize=True or diarized_json.")
    # Older SDK wrappers forward False by default. Keep diarized_json implicit on the wire.
    return {key: value for key, value in {
        "diarize": True if diarize and not implicit else None, "diarization": diarization,
        "diarization_model": diarization_model, "num_speakers": num_speakers, "max_pause": max_pause,
    }.items() if value is not None}


def _languages(languages):
    if languages is None:
        return None
    tags = _materialize(languages, "languages", limit=5)
    if not 1 <= len(tags) <= 4 or any(not isinstance(tag, str) or tag.strip().lower() in ("", "auto", "und")
                                    for tag in tags) or len({tag.strip().lower() for tag in tags}) != len(tags):
        raise ValueError("languages requires one to four distinct explicit language tags.")
    # The gateway resolves aliases and checks the union with the single language.
    return tags


def _compact_text(text):
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        raise ValueError("text must be nonempty compact text without NUL.")
    return text


def prepare_transcribe(audio: AudioInput, *, sample_rate=None, model=None, language=None,
                       diarize=None, diarization_model=None, num_speakers=None, max_pause=None,
                       diarization=None, alignment_model=None, response_format=None, stream=False, prompt=None,
                       timestamp_granularities=None, word_timestamp_enabled=None, candidates=None,
                       semantic_sentence_enabled=None, min_chars=None, max_chars=None,
                       start_margin=None, end_margin=None, max_bytes=MAX_MEMORY_AUDIO_BYTES) -> AudioRequest:
    _sentence_options(semantic_sentence_enabled=semantic_sentence_enabled,
                      min_chars=min_chars, max_chars=max_chars,
                      start_margin=start_margin, end_margin=end_margin)
    if semantic_sentence_enabled is False and any(value is not None for value in (min_chars, max_chars, start_margin, end_margin)):
        raise ValueError("Sentence length/margin options conflict with semantic_sentence_enabled=False.")
    for name, value in (("stream", stream), ("diarize", diarize), ("word_timestamp_enabled", word_timestamp_enabled)):
        if value is not None and type(value) is not bool:
            raise ValueError(f"{name} must be a boolean.")
    if response_format is None:
        response_format = "diarized_json" if diarize else ("json" if stream else "verbose_json")
    segmented = response_format in ("verbose_json", "diarized_json", "srt", "vtt")
    if not segmented and response_format not in ("json", "text"):
        raise ValueError("response_format must be json, verbose_json, diarized_json, text, srt or vtt.")
    speaker = _speaker_fields(diarize, diarization, diarization_model, num_speakers, max_pause,
                              implicit=response_format == "diarized_json")
    if speaker and not segmented:
        raise ValueError("diarization and max_pause require a segmented response_format.")
    if alignment_model is not None and (not isinstance(alignment_model, str) or not alignment_model.strip()):
        raise ValueError("alignment_model must be a non-empty model name.")
    if alignment_model is not None and not segmented:
        raise ValueError("alignment_model requires a segmented response_format.")
    capabilities = []
    if diarization_model is not None:
        capabilities.append("transcription_diarization_model_selection")
    diarized_pause = max_pause is not None and response_format == "diarized_json"
    if num_speakers is not None or diarized_pause:
        capabilities.append("transcription_diarization_options")
    if (response_format in ("srt", "vtt") or "diarize" in speaker or diarization is not None
            or alignment_model is not None or (max_pause is not None and not diarized_pause)):
        capabilities.append("transcription_pause_options")
    if timestamp_granularities is not None:
        timestamp_granularities = _materialize(timestamp_granularities, "timestamp_granularities", limit=9)
        if len(timestamp_granularities) > 8 or any(value not in ("word", "segment") for value in timestamp_granularities):
            raise ValueError("timestamp_granularities accepts only 'word' and 'segment' (at most 8 entries).")
    if stream and timestamp_granularities:
        raise ValueError("stream=True cannot be combined with timestamp_granularities; omit granularities or disable streaming.")
    if timestamp_granularities and response_format not in ("verbose_json", "diarized_json"):
        raise ValueError("timestamp_granularities requires response_format='verbose_json' or 'diarized_json'.")
    if stream and response_format != "json":
        raise ValueError("stream=True requires response_format='json' and diarize=False.")
    if candidates is not None:
        if type(candidates) is not int or not 0 <= candidates <= 8:
            raise ValueError("candidates must be an integer from 0 to 8; 0 and 1 disable alternatives.")
        if candidates >= 2 and (speaker or response_format != "verbose_json" or "word" in (timestamp_granularities or ()) or word_timestamp_enabled is True):
            raise ValueError("candidates >= 2 requires verbose_json without word timestamps, diarization or max_pause.")
    if word_timestamp_enabled is False and "word" in (timestamp_granularities or ()):
        raise ValueError("word_timestamp_enabled=False conflicts with timestamp_granularities=['word'].")
    if word_timestamp_enabled is True and response_format not in ("verbose_json", "diarized_json"):
        raise ValueError("word_timestamp_enabled=True requires response_format='verbose_json' or 'diarized_json'.")
    prepared_audio = prepare_audio(audio, sample_rate, max_bytes=max_bytes)
    return AudioRequest("audio/transcriptions", prepared_audio, {
        **speaker, "model": model, "alignment_model": alignment_model, "language": language, "response_format": response_format,
        "stream": True if stream else None, "prompt": prompt,
        "timestamp_granularities[]": timestamp_granularities,
        "word_timestamp_enabled": word_timestamp_enabled, "candidates": candidates,
        "semantic_sentence_enabled": semantic_sentence_enabled,
        "min_chars": min_chars, "max_chars": max_chars,
        "start_margin": start_margin, "end_margin": end_margin,
    }, response_text=response_format in ("text", "srt", "vtt"), stream_format="sse" if stream else None,
       capability=tuple(capabilities))

def prepare_align(audio: AudioInput, *, sample_rate=None, text=None, text_file=None,
                  text_format=None, model=None, language=None, languages=None,
                  diarize=None, diarization_model=None, num_speakers=None, max_pause=None, diarization=None,
                  search_effort="standard", progress=False,
                  threshold=None, start=None, end=None, protected_terms=None, text_normalization=None,
                  audio_track=None, audio_channel=None, semantic_sentence_enabled=None,
                  min_chars=None, max_chars=None, start_margin=None, end_margin=None,
                  frame_shift_sec=None, lyric_input=None, word_boundaries=None, max_bytes=MAX_MEMORY_AUDIO_BYTES) -> AudioRequest:
    languages = _languages(languages)
    speaker = _speaker_fields(diarize, diarization, diarization_model, num_speakers, max_pause)
    if type(progress) is not bool:
        raise ValueError("progress must be a boolean.")
    if word_boundaries not in (None, "auto", "input"):
        raise ValueError("word_boundaries must be 'auto', 'input' or None (None keeps the gateway default).")
    if frame_shift_sec is not None and (type(frame_shift_sec) not in (int, float) or frame_shift_sec not in (0.01, 0.02)):
        raise ValueError("frame_shift_sec must be 0.01, 0.02 or None.")
    if lyric_input is not None and type(lyric_input) is not bool:
        raise ValueError("lyric_input must be True, False or None (None keeps the gateway default).")
    _sentence_options(threshold=threshold)
    if search_effort not in ("standard", "extended", "auto", ""):
        raise ValueError("search_effort must be standard, extended or auto (empty string means standard).")
    if (start is None) != (end is None):
        raise ValueError("start and end must be supplied together.")
    if start is not None and (not _finite_number(start) or not _finite_number(end) or start < 0 or end is None or end <= start):
        raise ValueError("start and end must be finite seconds with 0 <= start < end.")
    if audio_track is not None and (type(audio_track) is not int or audio_track < 0):
        raise ValueError("audio_track must be a non-negative, zero-based integer.")
    if audio_channel is not None and audio_channel != "mix":
        numeric_string = isinstance(audio_channel, str) and re.fullmatch(r"\+?[0-9]+", audio_channel) is not None
        if not numeric_string and not (type(audio_channel) is int and audio_channel >= 0):
            raise ValueError("audio_channel must be 'mix', a non-negative integer, or its numeric string (e.g. '1').")
    if protected_terms is not None:
        protected_terms = _materialize(protected_terms, "protected_terms")
        if any(not isinstance(term, str) for term in protected_terms):
            raise ValueError("protected_terms must be a sequence of strings, e.g. ['EdgeSpeak'].")
    _sentence_options(semantic_sentence_enabled=semantic_sentence_enabled,
                      min_chars=min_chars, max_chars=max_chars,
                      start_margin=start_margin, end_margin=end_margin)
    if semantic_sentence_enabled is False and any(value is not None for value in (min_chars, max_chars, start_margin, end_margin)):
        raise ValueError("Sentence length/margin options conflict with semantic_sentence_enabled=False.")
    prepared_audio = prepare_audio(audio, sample_rate, audio_track=audio_track, audio_channel=audio_channel, max_bytes=max_bytes)
    text, parsed_format = reference_input(text, text_file, text_format)
    return AudioRequest("audio/alignments", prepared_audio, {
        **speaker, "languages": languages, "text": text, "text_format": parsed_format, "model": model, "language": language, "search_effort": search_effort,
        "threshold": threshold,
        "start": _json_numbers(start), "end": _json_numbers(end), "protected_terms[]": protected_terms,
        "text_normalization": dict(text_normalization) if text_normalization is not None else None,
        "audio_track": audio_track, "audio_channel": audio_channel,
        "semantic_sentence_enabled": semantic_sentence_enabled,
        "min_chars": min_chars, "max_chars": max_chars,
        "start_margin": start_margin, "end_margin": end_margin,
        "lyric_input": lyric_input, "frame_shift_sec": frame_shift_sec,
        "word_boundaries": word_boundaries,
    }, stream_format="ndjson" if progress else None,
       capability=tuple(name for name, needed in (("alignment_languages", languages is not None),
                                                 ("alignment_diarization_options", bool(speaker)),
                                                 ("alignment_reference_formats", parsed_format not in (None, "txt")),
                                                 ("alignment_word_boundaries", word_boundaries == "input"),
                                                 ("alignment_native_frame_shift", frame_shift_sec is not None),
                                                 ("alignment_lyric_input", lyric_input is not None)) if needed))

def prepare_diff_align(audio: AudioInput, *, sample_rate=None, reference_segments=None,
                       transcript_segments=None, text=None, speakers=None, languages=None, model=None, language=None, offset=0.0,
                       max_bytes=MAX_MEMORY_AUDIO_BYTES) -> AudioRequest:
    if type(offset) not in (int, float) or not math.isfinite(offset) or offset < 0:
        raise ValueError("offset must be finite non-negative seconds.")
    capabilities = ["diff_alignment"]
    fields: dict[str, Any] = {"languages": _languages(languages)}
    if languages is not None:
        capabilities.append("alignment_languages")
    if text is not None:
        if reference_segments is not None or transcript_segments is not None:
            raise ValueError("text cannot be combined with segment arrays.")
        if speakers not in (None, "off", "auto", "required"):
            raise ValueError("speakers must be off, auto or required.")
        fields.update(text=_compact_text(text), speakers=speakers)
        capabilities.append("diff_alignment_compact")
    else:
        if speakers is not None:
            raise ValueError("speakers requires compact text.")
        fields.update(_diff_segments(reference_segments, transcript_segments))
    return AudioRequest("audio/diff-alignments", prepare_audio(audio, sample_rate, max_bytes=max_bytes),
                        {**fields, "model": model, "language": language, "offset": offset}, capability=tuple(capabilities))


def _diff_segments(reference_segments, transcript_segments):
    fields = {}
    for name, segments in (("reference_segments", reference_segments),
                           ("transcript_segments", transcript_segments)):
        if not isinstance(segments, Sequence) or isinstance(segments, (str, bytes)) or not segments:
            raise ValueError(f"{name} must be a nonempty sequence of text/speaker mappings.")
        values = []
        for segment in segments:
            if not isinstance(segment, Mapping) or set(segment) - {"text", "speaker"}:
                raise ValueError(f"{name} accepts only text and optional speaker fields.")
            text = segment.get("text")
            speaker = segment.get("speaker")
            if not isinstance(text, str) or not text.strip() or "\0" in text:
                raise ValueError(f"{name} requires nonempty text without NUL.")
            if speaker is not None and (not isinstance(speaker, str) or not speaker.strip() or "\0" in speaker):
                raise ValueError(f"{name} speaker must be a nonempty string or None.")
            values.append(dict(segment))
        fields[name] = values
    return fields


def prepare_segment(text=None, *, segments=None, threshold=None, paragraph_threshold=None,
                    min_chars=None, max_chars=None, start_margin=None, end_margin=None, options=None):
    _sentence_options(threshold=threshold, paragraph_threshold=paragraph_threshold,
                      min_chars=min_chars, max_chars=max_chars,
                      start_margin=start_margin, end_margin=end_margin)
    if options is not None:
        if not isinstance(options, Mapping):
            raise ValueError("options must be a mapping of segmentation settings.")
        _sentence_options(**{key: value for key, value in options.items()
                             if key in ("threshold", "paragraph_threshold", "min_chars", "max_chars", "start_margin", "end_margin")})
    if (text is None) == (segments is None):
        raise ValueError("Provide exactly one of text or segments.")
    if segments is not None:
        segments = _materialize(segments, "segments")
        if any(not isinstance(segment, Mapping) for segment in segments):
            raise ValueError("segments must be a sequence of mappings, e.g. transcript['segments'].")
        segments = [dict(segment) for segment in segments]
    effective = dict(options or {})
    effective.update({key: value for key, value in {
        "paragraph_threshold": paragraph_threshold, "min_chars": min_chars,
        "max_chars": max_chars, "start_margin": start_margin,
        "end_margin": end_margin}.items() if value is not None})
    paragraph = effective.get("paragraph_threshold")
    if paragraph is not None and threshold is not None and paragraph < threshold:
        raise ValueError("paragraph_threshold must be greater than or equal to threshold.")
    if paragraph is not None and (segments is not None or any(effective.get(key) is not None for key in ("min_chars", "max_chars", "start_margin", "end_margin"))):
        raise ValueError("paragraph_threshold requires plain text without length limits or margins.")
    body = {"text": text, "segments": list(segments) if segments is not None else None,
            "threshold": threshold, "paragraph_threshold": paragraph_threshold,
            "min_chars": min_chars, "max_chars": max_chars,
            "start_margin": start_margin, "end_margin": end_margin,
            "options": dict(options) if options is not None else None}
    return _json_body(body)

_OVERLAP_SEGMENT_KEYS = {"speaker", "text", "start", "end"}
_MAX_OVERLAP_SEGMENTS = 1000
_MAX_OVERLAP_TEXT_BYTES = 1024 * 1024

def _overlap_segments(segments):
    if not isinstance(segments, Sequence) or isinstance(segments, (str, bytes)) or not segments:
        raise ValueError("segments must be a nonempty sequence of {speaker, text, start, end} mappings.")
    values = []
    for segment in segments:
        if not isinstance(segment, Mapping) or set(segment) != _OVERLAP_SEGMENT_KEYS:
            raise ValueError("Each overlap segment requires exactly speaker, text, start and end.")
        for name in ("speaker", "text"):
            value = segment[name]
            if not isinstance(value, str) or not value.strip() or "\0" in value:
                raise ValueError(f"Overlap segment {name} must be a nonempty string without NUL.")
        start, end = segment["start"], segment["end"]
        if not _finite_number(start) or not _finite_number(end) or start < 0 or end <= start:
            raise ValueError("Overlap segment start and end must be finite seconds with 0 <= start < end.")
        values.append(dict(segment))
    # Mirror the gateway's audio-independent checks so bad input never uploads audio.
    if len(values) > _MAX_OVERLAP_SEGMENTS:
        raise ValueError(f"overlap_align accepts at most {_MAX_OVERLAP_SEGMENTS} segments.")
    if sum(len(value["text"].encode("utf-8")) for value in values) > _MAX_OVERLAP_TEXT_BYTES:
        raise ValueError("overlap_align segment text must total at most 1 MiB.")
    speakers: dict[str, list[dict]] = {}
    for value in values:
        speakers.setdefault(value["speaker"], []).append(value)
    if len(speakers) > 2:
        raise ValueError("overlap_align supports at most two distinct speakers.")
    for turns in speakers.values():
        turns.sort(key=lambda value: value["start"])
        if any(later["start"] < earlier["end"] for earlier, later in zip(turns, turns[1:])):
            raise ValueError("Segments of the same speaker must not overlap.")
    return values


def prepare_overlap_align(audio: AudioInput, *, sample_rate=None, segments=None, text=None, model=None,
                          language=None, languages=None, time_tolerance=None,
                          offset=None, text_normalization=None, protected_terms=None,
                          search_effort=None, pronunciation_mode=None,
                          max_bytes=MAX_MEMORY_AUDIO_BYTES) -> AudioRequest:
    capabilities = ["overlap_alignment"]
    if text is not None and segments is not None:
        raise ValueError("text cannot be combined with segments.")
    if time_tolerance is not None and (not _finite_number(time_tolerance) or not 0 <= time_tolerance <= 60):
        raise ValueError("time_tolerance must be between 0 and 60 seconds.")
    if text is not None or time_tolerance is not None:
        capabilities.append("overlap_alignment_compact")
    if languages is not None:
        if pronunciation_mode == "mandarin_cantonese":
            raise ValueError("languages cannot be combined with pronunciation_mode=mandarin_cantonese.")
        capabilities.append("alignment_languages")
    languages = _languages(languages)
    fields = {"text": _compact_text(text)} if text is not None else {"segments": _overlap_segments(segments)}
    if offset is not None and (not _finite_number(offset) or offset < 0):
        raise ValueError("offset must be finite non-negative seconds.")
    if search_effort not in (None, "standard", "extended", "auto", ""):
        raise ValueError("search_effort must be standard, extended or auto (empty string means standard).")
    if pronunciation_mode not in (None, "default", "mandarin_cantonese"):
        raise ValueError("pronunciation_mode must be default or mandarin_cantonese.")
    if protected_terms is not None:
        protected_terms = _materialize(protected_terms, "protected_terms")
        if any(not isinstance(term, str) for term in protected_terms):
            raise ValueError("protected_terms must be a sequence of strings, e.g. ['EdgeSpeak'].")
    if text_normalization is not None:
        if not isinstance(text_normalization, Mapping):
            raise ValueError("text_normalization must be a mapping.")
        if text_normalization.get("pins"):
            raise ValueError("text_normalization.pins is not supported by overlap_align.")
        text_normalization = dict(text_normalization)
    return AudioRequest("audio/overlap-alignments", prepare_audio(audio, sample_rate, max_bytes=max_bytes), {
        **fields, "languages": languages, "time_tolerance": _json_numbers(time_tolerance),
        "model": model, "language": language, "offset": _json_numbers(offset),
        "text_normalization": text_normalization, "protected_terms": protected_terms,
        "search_effort": search_effort, "pronunciation_mode": pronunciation_mode,
    }, capability=tuple(capabilities))


UNSET: Any = object()


def validate_speaker_path_segment(value: str, label: str = "profile_id") -> str:
    """Validate a single URL path segment for speaker profile routes."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string.")
    if (
        value in {".", ".."}
        or ".." in value
        or any(ch in value for ch in ("/", "\\", "?", "#", "%"))
        or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
    ):
        raise ValueError(f"{label} contains forbidden path or whitespace characters.")
    return value


def validate_embedding_vector(values: Iterable[float], name: str = "embedding") -> list[float]:
    materialized = _materialize(values, name)
    if not materialized or any(not _finite_number(item) for item in materialized):
        raise ValueError(f"{name} must contain finite numeric values (not booleans) and must not be empty.")
    return [float(item) for item in materialized]


def _validate_string_list(values: Sequence[str] | None, name: str) -> list[str] | None:
    if values is None:
        return None
    items = _materialize(values, name)
    if any(not isinstance(item, str) for item in items):
        raise ValueError(f"{name} must be a sequence of strings.")
    return list(items)


def _validate_nullable_str(value: Any, name: str) -> Any:
    if value is UNSET or value is None:
        return value
    if not isinstance(value, str):
        raise ValueError(f"{name} must be a string or None.")
    return value


def prepare_create_speaker_profile(
    name: str,
    *,
    color: str | None = None,
    model_id: str | None = None,
    embeddings: Sequence[Iterable[float]] | None = None,
    aliases: Sequence[str] | None = None,
    affiliation: str | None = None,
    channels: Sequence[str] | None = None,
    notes: str | None = None,
    source: str | None = None,
    source_episode_id: str | None = None,
) -> dict[str, Any]:
    if not isinstance(name, str) or not name.strip():
        raise ValueError("name must be a non-empty string.")
    if model_id is not None:
        _model_id(model_id)
    for label, val in (
        ("color", color),
        ("affiliation", affiliation),
        ("notes", notes),
        ("source", source),
        ("source_episode_id", source_episode_id),
    ):
        if val is not None and not isinstance(val, str):
            raise ValueError(f"{label} must be a string or None.")
    emb_list: list[list[float]] | None = None
    if embeddings is not None:
        if isinstance(embeddings, (str, bytes, Mapping)):
            raise ValueError("embeddings must be a sequence of float vectors.")
        emb_list = [validate_embedding_vector(vec, f"embeddings[{idx}]") for idx, vec in enumerate(embeddings)]
    return _json_body({
        "name": name.strip(),
        "color": color,
        "model_id": model_id,
        "embeddings": emb_list if emb_list is not None else [],
        "aliases": _validate_string_list(aliases, "aliases"),
        "affiliation": affiliation,
        "channels": _validate_string_list(channels, "channels"),
        "notes": notes,
        "source": source,
        "source_episode_id": source_episode_id,
    })


def prepare_update_speaker_profile(
    profile_id: str,
    *,
    name: str | None = None,
    color: Any = UNSET,
    aliases: Sequence[str] | None = None,
    affiliation: Any = UNSET,
    channels: Sequence[str] | None = None,
    notes: Any = UNSET,
    source: str | None = None,
    last_matched_at: Any = UNSET,
) -> tuple[str, dict[str, Any]]:
    pid = validate_speaker_path_segment(profile_id, "profile_id")
    if name is not None and (not isinstance(name, str) or not name.strip()):
        raise ValueError("name must be a non-empty string or None.")
    if source is not None and not isinstance(source, str):
        raise ValueError("source must be a string or None.")
    body: dict[str, Any] = {}
    if name is not None:
        body["name"] = name.strip()
    if color is not UNSET:
        body["color"] = _validate_nullable_str(color, "color")
    if aliases is not None:
        body["aliases"] = _validate_string_list(aliases, "aliases")
    if affiliation is not UNSET:
        body["affiliation"] = _validate_nullable_str(affiliation, "affiliation")
    if channels is not None:
        body["channels"] = _validate_string_list(channels, "channels")
    if notes is not UNSET:
        body["notes"] = _validate_nullable_str(notes, "notes")
    if source is not None:
        body["source"] = source
    if last_matched_at is not UNSET:
        body["last_matched_at"] = _validate_nullable_str(last_matched_at, "last_matched_at")
    try:
        json.dumps(_json_numbers(body), allow_nan=False)
    except (TypeError, ValueError, RecursionError):
        raise ValueError("Request fields must be finite JSON values.") from None
    return pid, body


def prepare_add_speaker_reference(
    profile_id: str,
    *,
    audio: AudioInput | None = None,
    sample_rate: int | None = None,
    embedding: Iterable[float] | None = None,
    model: str | None = None,
    source_episode_id: str | None = None,
    max_bytes: int | None = MAX_MEMORY_AUDIO_BYTES,
) -> tuple[str, AudioRequest | None, dict[str, Any] | None]:
    pid = validate_speaker_path_segment(profile_id, "profile_id")
    if (audio is None) == (embedding is None):
        raise ValueError("Provide exactly one of audio or embedding.")
    if model is not None:
        _model_id(model)
    if source_episode_id is not None and not isinstance(source_episode_id, str):
        raise ValueError("source_episode_id must be a string or None.")
    route = f"speaker/profiles/{pid}/references"
    if embedding is not None:
        if sample_rate is not None:
            raise ValueError("sample_rate is only valid with audio input.")
        body = _json_body({
            "embedding": validate_embedding_vector(embedding, "embedding"),
            "model_id": model,
            "source_episode_id": source_episode_id,
        })
        return pid, None, body
    assert audio is not None
    req = AudioRequest(
        route,
        prepare_audio(audio, sample_rate, max_bytes=max_bytes),
        {"model": model, "source_episode_id": source_episode_id},
    )
    return pid, req, None


def prepare_identify_speakers(
    embedding: Iterable[float],
    *,
    model: str | None = None,
    channel: str | None = None,
    top_k: int | None = None,
    t_high: float | None = None,
    t_mid: float | None = None,
    margin_min: float | None = None,
) -> dict[str, Any]:
    if model is not None:
        _model_id(model)
    if channel is not None and not isinstance(channel, str):
        raise ValueError("channel must be a string or None.")
    if top_k is not None and (type(top_k) is not int or top_k <= 0):
        raise ValueError("top_k must be a positive integer.")
    for name, val in (("t_high", t_high), ("t_mid", t_mid), ("margin_min", margin_min)):
        if val is not None and (not _finite_number(val) or not 0.0 <= val <= 1.0):
            raise ValueError(f"{name} must be a finite number between 0 and 1.")
    return _json_body({
        "embedding": validate_embedding_vector(embedding, "embedding"),
        "model": model,
        "channel": channel,
        "top_k": top_k,
        "t_high": t_high,
        "t_mid": t_mid,
        "margin_min": margin_min,
    })


def prepare_name_speakers(
    segments: Iterable[Mapping[str, Any]],
    *,
    candidates: Iterable[Mapping[str, Any]] | None = None,
    voiceprint_matches: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
    total_duration: float | None = None,
    t_high: float | None = None,
    t_mid: float | None = None,
    margin_min: float | None = None,
) -> dict[str, Any]:
    seg_list = [dict(item) for item in _materialize(segments, "segments")]
    if any(not isinstance(item, Mapping) for item in seg_list):
        raise ValueError("segments entries must be mappings.")
    cand_list: list[dict[str, Any]] | None = None
    if candidates is not None:
        cand_items = _materialize(candidates, "candidates")
        if any(not isinstance(item, Mapping) for item in cand_items):
            raise ValueError("candidates entries must be mappings.")
        cand_list = [dict(item) for item in cand_items]
    vp_map: dict[str, list[dict[str, Any]]] | None = None
    if voiceprint_matches is not None:
        if not isinstance(voiceprint_matches, Mapping):
            raise ValueError("voiceprint_matches must be a mapping.")
        vp_map = {
            str(k): [dict(m) for m in v]
            for k, v in voiceprint_matches.items()
        }
    if total_duration is not None and (not _finite_number(total_duration) or total_duration < 0.0):
        raise ValueError("total_duration must be finite non-negative seconds.")
    for name, val in (("t_high", t_high), ("t_mid", t_mid), ("margin_min", margin_min)):
        if val is not None and (not _finite_number(val) or not 0.0 <= val <= 1.0):
            raise ValueError(f"{name} must be a finite number between 0 and 1.")
    return _json_body({
        "segments": seg_list,
        "candidates": cand_list if cand_list is not None else [],
        "voiceprint_matches": vp_map if vp_map is not None else {},
        "total_duration": total_duration,
        "t_high": t_high,
        "t_mid": t_mid,
        "margin_min": margin_min,
    })
