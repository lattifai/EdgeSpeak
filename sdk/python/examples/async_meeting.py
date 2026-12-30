"""Reuse speaker turns for captions and a multilingual reference, or align compact text.

Set EDGESPEAK_API_KEY for an owned CLI. With --base-url, use the existing
gateway's EDGESPEAK_GATEWAY_KEY instead.
"""
import argparse
import asyncio
import json
import os

from edgespeak import AsyncEdgeSpeak


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio")
    parser.add_argument("--base-url")
    parser.add_argument("--language", action="append", help="Repeat for up to four languages")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--reference", help="Spoken text for alignment and VTT export")
    source.add_argument("--diff", help="Compact alternatives, e.g. 'A: hi {/2/there|you}'")
    source.add_argument("--overlap", help="Timed turns, e.g. '0.1-0.6 A: hello'")
    args = parser.parse_args()

    async with AsyncEdgeSpeak(
        base_url=args.base_url,
        gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY") if args.base_url else None,
    ) as sdk:
        if args.diff is not None:
            result = await sdk.diff_align(args.audio, text=args.diff, speakers="auto",
                                          languages=args.language)
        elif args.overlap is not None:
            result = await sdk.overlap_align(args.audio, text=args.overlap, time_tolerance=0,
                                             languages=args.language)
        else:
            turns = await sdk.diarize(args.audio)
            captions = await sdk.transcribe(args.audio, diarization=turns, max_pause=1,
                                            response_format="vtt")
            print(captions)
            result = await sdk.align(args.audio, text=args.reference, languages=args.language,
                                     diarization=turns)
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
