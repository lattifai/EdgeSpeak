"""Public option types for editor completion; model IDs remain runtime-defined."""
from typing import Literal

TimestampGranularity = Literal["word", "segment"]
TranscriptionFormat = Literal["json", "verbose_json", "diarized_json", "text", "srt", "vtt"]
ReferenceFormat = Literal["txt", "json", "srt", "ass", "ssa"]
# Empty string is a backwards-compatible gateway alias for standard.
SearchEffort = Literal["standard", "extended", "auto", ""]
WordBoundaries = Literal["auto", "input"]
PronunciationMode = Literal["default", "mandarin_cantonese"]
# Numeric strings are retained for compatibility with the gateway.
AudioChannel = Literal["mix"] | str | int

AudioResponseFormat = Literal["wav", "flac", "mp3", "m4a", "aac", "ogg", "opus"]
PcmFormat = Literal["s16", "s24", "s32", "f32"]

# str permits indexed CUDA selectors such as cuda:1; runtime validation is strict.
Device = Literal["auto", "cpu", "cuda", "metal", "mps"] | str

NormalizationMode = Literal["tn", "itn"]
NormalizationClass = Literal[
    "cardinal", "char", "date", "decimal", "electronic", "fraction", "license_plate",
    "math", "measure", "money", "ordinal", "punctuation", "range", "serial", "sport",
    "telephone", "time", "train_number", "transliteration", "whitelist",
]
