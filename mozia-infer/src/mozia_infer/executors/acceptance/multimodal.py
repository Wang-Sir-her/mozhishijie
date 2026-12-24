import base64
import mimetypes

from ...infrastructure.http import require
from ...core.checks import string


def validate(options, target):
    if "multimodal" in options.get("checks", []) or "media" in options:
        string(options.get("media"), "media", True)
    if "expected_text" in options:
        string(options["expected_text"], "expected_text", True)


def check(client, options, cwd):
    path = cwd / options["media"]
    mime = mimetypes.guess_type(str(path))[0]
    require(
        mime
        in {
            "image/png",
            "image/jpeg",
            "image/webp",
            "audio/wav",
            "audio/x-wav",
            "audio/mpeg",
        },
        "unsupported image or audio",
    )
    require(path.stat().st_size <= 32 * 1024**2, "media exceeds 32 MiB")
    body = base64.b64encode(path.read_bytes()).decode()
    require(body, "empty media")
    if mime.startswith("image/"):
        part = {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{body}"}}
    else:
        part = {
            "type": "input_audio",
            "input_audio": {
                "data": body,
                "format": "mp3" if mime == "audio/mpeg" else "wav",
            },
        }
    prompt = [
        {
            "type": "text",
            "text": "Describe the image or transcribe the audio in English.",
        },
        part,
    ]
    result = client.chat(prompt, max_tokens=options.get("max_tokens", 256))["content"]
    require(
        options.get("expected_text", "").casefold() in result.casefold(),
        "media answer mismatch",
    )
