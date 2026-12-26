"""Small client for the four Sarvam APIs Apnapan uses. Standard library only."""
import base64
import json
import os
import re
import urllib.error
import urllib.request
import uuid

BASE_URL = os.environ.get("SARVAM_BASE_URL", "https://api.sarvam.ai")
STT_MODEL = "saaras:v4"
TRANSLATE_MODEL = "mayura:v1"
TTS_MODEL = "bulbul:v4-flash"
CHAT_MODEL = "sarvam-105b"

# The languages both Mayura and Bulbul support.
LANGUAGES = {
    "bn-IN": "Bengali", "en-IN": "English", "gu-IN": "Gujarati", "hi-IN": "Hindi",
    "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi", "od-IN": "Odia",
    "pa-IN": "Punjabi", "ta-IN": "Tamil", "te-IN": "Telugu",
}

VOICES = {
    "Female": {"default": "aparna_hi_customer", "en-IN": "aparna_en_companion",
               "hi-IN": "ritu_hi_customer_warm", "gu-IN": "pooja_gu_conversational",
               "te-IN": "pooja_te_conversation", "mr-IN": "neha_mr_narration"},
    "Male": {"default": "tarun_hi_conversational", "en-IN": "dev_en_conversational",
             "te-IN": "tarun_te_narration", "mr-IN": "soham_mr_narration",
             "ta-IN": "gokul_ta_narration"},
}


class SarvamError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def _friendly(status, detail):
    if status in (401, 403):
        return "Sarvam rejected the API key. Check it on the Indus dashboard, then add it again."
    if status == 402:
        return "Your Sarvam credits have run out. Check your balance on the Indus dashboard."
    if status == 429:
        return "Sarvam is limiting requests right now. Wait a few seconds and try again."
    if status >= 500:
        return "Sarvam is having trouble right now. Try again in a minute."
    return f"Sarvam could not process this: {detail}"


def _post(path, key, body, content_type="application/json", timeout=60):
    req = urllib.request.Request(BASE_URL + path, data=body, method="POST", headers={
        "api-subscription-key": key, "Content-Type": content_type, "User-Agent": "apnapan/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return json.load(res)
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            detail = json.loads(raw)["error"]["message"]
        except (ValueError, KeyError, TypeError):
            detail = raw[:200] or e.reason
        print(f"Sarvam {path} returned {e.code}: {detail}")
        raise SarvamError(_friendly(e.code, detail), e.code) from e
    except OSError as e:
        raise SarvamError("Could not reach Sarvam. Check your internet connection and try again.") from e


def _post_json(path, key, payload):
    return _post(path, key, json.dumps(payload).encode())


def split_text(text, limit):
    """Split on sentence ends, then spaces, so that no piece is longer than limit."""
    pieces, current = [], ""
    for part in re.split(r"(?<=[.!?।])\s+", text.strip()):
        while len(part) > limit:
            cut = part.rfind(" ", 1, limit)
            cut = cut if cut > 0 else limit
            if current:
                pieces.append(current)
                current = ""
            pieces.append(part[:cut].strip())
            part = part[cut:].strip()
        if current and len(current) + 1 + len(part) > limit:
            pieces.append(current)
            current = part
        else:
            current = f"{current} {part}".strip()
    if current:
        pieces.append(current)
    return pieces


def transcribe(key, wav, language="unknown"):
    """Speech to text. The REST endpoint accepts up to 30 seconds of audio."""
    boundary = uuid.uuid4().hex
    fields = {"model": STT_MODEL, "mode": "transcribe", "language_code": language}
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items())
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="note.wav"\r\n'
             "Content-Type: audio/wav\r\n\r\n").encode() + wav + f"\r\n--{boundary}--\r\n".encode()
    res = _post("/speech-to-text", key, body, f"multipart/form-data; boundary={boundary}")
    return res.get("transcript", "").strip(), res.get("language_code")


def translate(key, text, source, target, gender=None):
    if source == target:
        return text
    out = []
    for piece in split_text(text, 1000):
        payload = {"input": piece, "source_language_code": source, "target_language_code": target,
                   "model": TRANSLATE_MODEL, "mode": "modern-colloquial"}
        if gender:
            payload["speaker_gender"] = gender
        out.append(_post_json("/translate", key, payload)["translated_text"])
    return " ".join(out)


def speak(key, text, language, gender):
    """Text to speech. Returns MP3 bytes."""
    voices = VOICES[gender]
    audio = b""
    for piece in split_text(text, 2500):
        payload = {"text": piece, "language_code": language, "model": TTS_MODEL,
                   "speaker": voices.get(language, voices["default"]),
                   "pace": 0.95, "output_audio_codec": "mp3"}
        try:
            res = _post_json("/text-to-speech", key, payload)
        except SarvamError as e:
            if e.status != 400:
                raise
            # A voice can be retired; the model's default voice still works.
            del payload["speaker"]
            res = _post_json("/text-to-speech", key, payload)
        audio += b"".join(base64.b64decode(a) for a in res["audios"])
    return audio


def chat_json(key, system, user, name, schema):
    res = _post_json("/v2/chat/completions", key, {
        "model": CHAT_MODEL, "reasoning_effort": None, "max_tokens": 1000, "temperature": 0.3,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": name, "strict": True, "schema": schema}}})
    try:
        return json.loads(res["choices"][0]["message"]["content"])
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise SarvamError("Sarvam's reply could not be read. Try again.") from e
