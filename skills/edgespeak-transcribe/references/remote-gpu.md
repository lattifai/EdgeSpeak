# Remote GPU deployment

Read this only when the user explicitly asks for an existing remote EdgeSpeak
gateway. The rules in `SKILL.md` still apply: audio and text are uploaded to the
chosen server, and a failed remote request must not fall back to local inference.

Use the matching public Python SDK and the
[SSH attachment guide](https://github.com/lattifai/EdgeSpeak/blob/main/sdk/python/examples/remote-gpu.md). An SSH tunnel
can expose the remote loopback listener at `http://127.0.0.1:18118/v1`; direct
remote URLs require HTTPS. Pass any gateway token via an environment variable.
The account API key is not a gateway token.

```python
import os
from edgespeak import EdgeSpeak

with EdgeSpeak(base_url=os.environ["EDGESPEAK_BASE_URL"],
               gateway_key=os.environ.get("EDGESPEAK_GATEWAY_KEY"),
               timeout=1800) as client:
    result = client.transcribe("speech.wav", diarize=True)
```

Closing this attached client does not stop the remote service. A timeout does
not cancel inference: check the server before retrying a long job. Keep the API
response unchanged; convert consumer-specific schemas in the consumer.
