"""Clip generation providers.

manual: write the prompt, you paste it into Google Flow / Gemini / AI Studio.
veo:    call the Gemini API (google-genai SDK). Spends real money per second of
        video, so it needs --execute and is capped by --max-clips.
        UNVERIFIED against a live key: written from the SDK's documented
        generate_videos / operations.get / files.download flow.
"""
import base64
import os
import time
from pathlib import Path


class VideoProviderError(RuntimeError):
    pass


class ManualProvider:
    name = "manual"

    def generate(self, folder, prompt, seconds, filename="raw.mp4"):
        return None  # the prompt files are already written; nothing to render


class VeoProvider:
    name = "veo"

    def __init__(self, model=None, poll_seconds=10, timeout_seconds=600):
        self.model = os.getenv("VEO_MODEL") or model or "veo-3.1-fast-generate-preview"
        self.poll_seconds = poll_seconds
        self.timeout_seconds = timeout_seconds

    def generate(self, folder, prompt, seconds, filename="raw.mp4"):
        try:
            from google import genai
            from google.genai import types
        except ImportError as error:
            raise VideoProviderError("pip install google-genai to use the veo provider.") from error
        if not os.getenv("GEMINI_API_KEY"):
            raise VideoProviderError("GEMINI_API_KEY is not set.")
        seconds = next((s for s in (4, 6, 8) if s >= seconds), 8)  # Veo only accepts 4, 6 or 8
        client = genai.Client()
        operation = client.models.generate_videos(
            model=self.model,
            prompt=prompt,
            config=types.GenerateVideosConfig(aspect_ratio="9:16", duration_seconds=seconds),
        )
        deadline = time.time() + self.timeout_seconds
        while not operation.done:
            if time.time() > deadline:
                raise VideoProviderError("Veo generation timed out.")
            time.sleep(self.poll_seconds)
            operation = client.operations.get(operation)
        videos = getattr(operation.response, "generated_videos", None)
        if not videos:
            raise VideoProviderError("Veo returned no video (possibly blocked by safety filters).")
        client.files.download(file=videos[0].video)
        target = Path(folder) / filename
        videos[0].video.save(str(target))
        return target


def omni_duration(seconds):
    """Omni Flash takes whole seconds from 3 to 15 (Google's Omni guide); round up and clamp."""
    return f"{min(15, max(3, int(-(-seconds // 1))))}s"


class OmniProvider:
    """Gemini Omni Flash via the Interactions API (google-genai >=2.0, plain API key; the API rejects the 1.x schema).

    Source: Google's Omni guide (aistudio.google.com/docs/omni). The video comes back base64-encoded
    in interaction.output_video.data. Price is about $0.07/s at 720p (docs: 5,792 output tokens per
    second at $12 per 1M tokens); set veo.price_per_second_usd in the channel file.
    """
    name = "omni"

    def __init__(self, model=None, resolution="720p"):
        self.model = os.getenv("VEO_MODEL") or model or "gemini-omni-1.2-flash"
        self.resolution = resolution

    def generate(self, folder, prompt, seconds, filename="raw.mp4"):
        try:
            from google import genai
        except ImportError as error:
            raise VideoProviderError("pip install google-genai to use the omni provider.") from error
        if not os.getenv("GEMINI_API_KEY"):
            raise VideoProviderError("GEMINI_API_KEY is not set.")
        client = genai.Client()
        interaction = client.interactions.create(
            model=self.model,
            input=prompt,
            response_format={"type": "video", "aspect_ratio": "9:16",
                             "resolution": self.resolution, "duration": omni_duration(seconds),
                             "delivery": "inline"},
        )
        video = getattr(interaction, "output_video", None)
        data = getattr(video, "data", None)
        if not data:
            raise VideoProviderError("Omni returned no video (possibly blocked by safety filters).")
        target = Path(folder) / filename
        target.write_bytes(base64.b64decode(data))
        return target


def get_video_provider(name, channel=None):
    if name == "veo":
        veo = (channel or {}).get("veo") or {}
        model = veo.get("model")
        if "omni" in (os.getenv("VEO_MODEL") or model or "").lower():
            return OmniProvider(model=model, resolution=veo.get("resolution", "720p"))
        return VeoProvider(model=model)
    return ManualProvider()
