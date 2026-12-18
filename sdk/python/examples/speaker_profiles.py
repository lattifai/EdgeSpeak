"""Manage persistent speaker profiles, voiceprint identification, and deterministic naming.

Set EDGESPEAK_API_KEY to start an owned CLI. For an existing gateway, pass
--base-url and optionally set EDGESPEAK_GATEWAY_KEY to its gateway token.
"""

import argparse
import json
import os
from edgespeak import EdgeSpeak


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio", help="Audio clip used to extract an embedding and test identification")
    parser.add_argument("--name", default="Alice", help="Display name for the created profile")
    parser.add_argument("--channel", help="Optional channel/show metadata")
    parser.add_argument("--model", default="EdgeSpeak/Lattice-2", help="Voice embedding model ID")
    parser.add_argument(
        "--base-url", help="Attach to an existing gateway; never stop it"
    )
    args = parser.parse_args()
    with EdgeSpeak(
        base_url=args.base_url,
        gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY") if args.base_url else None,
    ) as sdk:
        emb = sdk.speaker_embedding(args.audio, model=args.model)["data"][0]["embedding"]
        created = sdk.speaker_profiles_create(
            args.name,
            embeddings=[emb],
            channels=[args.channel] if args.channel else None,
            source="sdk_example",
        )
        print(json.dumps(created, ensure_ascii=False, indent=2))
        identified = sdk.identify_speakers(emb, model=args.model, channel=args.channel)
        print(json.dumps(identified, ensure_ascii=False, indent=2))
        listed = sdk.speaker_profiles_list()
        print(json.dumps(listed, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
