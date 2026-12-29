"""Small client for the Sarvam APIs Apnapan uses. Standard library only."""
import base64
import calendar
import http.client
import io
import json
import os
import re
import socket
import time
import urllib.parse
import urllib.request
import uuid
import wave
import zipfile
from collections import Counter

BASE_URL = os.environ.get("SARVAM_BASE_URL", "https://api.sarvam.ai")
STT_MODEL = "saaras:v4"
TTS_MODEL = "bulbul:v4-flash"
CHAT_MODEL = "sarvam-105b"  # translates the way people talk at home
OPEN_MODEL = "gemma4"       # on Token Factory: sees photos, and thinks of what to ask
DECIDE_MODEL = "sarvam-prism"
SURE = 0.93  # how sure Prism must be that a translation says the same; most right ones get more
MAYBE = 0.75  # after two tries, this is enough, because Sarvam Translate is less respectful
TRANSLATE_MODEL = "sarvam-translate:v1"  # for the languages Bulbul can't speak, and when 105B's words are in doubt

# The languages that Bulbul can speak.
VOICE_LANGUAGES = {
    "bn-IN": "Bengali", "en-IN": "English", "gu-IN": "Gujarati", "hi-IN": "Hindi",
    "kn-IN": "Kannada", "ml-IN": "Malayalam", "mr-IN": "Marathi", "od-IN": "Odia",
    "pa-IN": "Punjabi", "ta-IN": "Tamil", "te-IN": "Telugu",
}
# Sarvam can hear, read and translate these, but not speak them yet.
LANGUAGES = {**VOICE_LANGUAGES,
    "as-IN": "Assamese", "brx-IN": "Bodo", "doi-IN": "Dogri", "ks-IN": "Kashmiri", "kok-IN": "Konkani",
    "mai-IN": "Maithili", "mni-IN": "Manipuri", "ne-IN": "Nepali", "sa-IN": "Sanskrit",
    "sat-IN": "Santali", "sd-IN": "Sindhi", "ur-IN": "Urdu",
}

# The scripts of these languages, as blocks of 128 letters in Unicode.
SCRIPTS = {"bn-IN": 0x13, "en-IN": 0, "gu-IN": 0x15, "hi-IN": 0x12, "kn-IN": 0x19, "ml-IN": 0x1A, "mr-IN": 0x12,
           "od-IN": 0x16, "pa-IN": 0x14, "ta-IN": 0x17, "te-IN": 0x18}
# "You", as people say it to an elder. In Bengali homes it is the same word for everyone.
RESPECT = {"bn-IN": "তুমি", "gu-IN": "તમે", "hi-IN": "आप", "kn-IN": "ನೀವು", "ml-IN": "നിങ്ങൾ",
           "mr-IN": "तुम्ही", "od-IN": "ଆପଣ", "pa-IN": "ਤੁਸੀਂ", "ta-IN": "நீங்க", "te-IN": "మీరు"}
MONTHS = "|".join(filter(None, (*calendar.month_name, *calendar.month_abbr)))
# The mother's parents and the father's, with the word that 105B at times uses by mistake.
GRANDPARENTS = {"nani": ("नानी", "दादी"), "dadi": ("दादी", "नानी"), "nana": ("नाना", "दादा"), "dada": ("दादा", "नाना")}

# Each Bulbul voice is made for one language. There is no Punjabi woman's voice yet, so a Hindi one speaks it.
VOICES = {
    "Female": {"bn-IN": "roopa_bn_conversational", "en-IN": "aparna_en_companion", "gu-IN": "pooja_gu_conversational",
               "hi-IN": "ritu_hi_customer_warm", "kn-IN": "chaitra_kn_conversation", "ml-IN": "anagha_ml_companion",
               "mr-IN": "neha_mr_narration", "od-IN": "rashmita_or_companion", "pa-IN": "aparna_hi_customer",
               "ta-IN": "meenakshi_ta_narration", "te-IN": "pooja_te_conversation"},
    "Male": {"bn-IN": "arnab_bn_conversation", "en-IN": "dev_en_conversational", "gu-IN": "bhavik_gu_conversation",
             "hi-IN": "tarun_hi_conversational", "kn-IN": "chetan_kn_conversation", "ml-IN": "midhun_ml_companion",
             "mr-IN": "soham_mr_narration", "od-IN": "niranjan_or_companion", "pa-IN": "anand_pa_conversation",
             "ta-IN": "gokul_ta_narration", "te-IN": "tarun_te_narration"},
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


answered = {}  # for each server, the network address that answered last
idle = []  # connections that are still open: each one, its server, and when it was last used


def _connect(address, timeout, source=None):
    """Connect to a server at the first of its network addresses that answers.

    Sarvam has two, and at times one of them doesn't answer, which would make a request wait for 20 seconds.
    So each gets a second at first, and the one that answered last goes first.
    """
    host, port = address
    found = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
    found.sort(key=lambda ip: ip != answered.get(host))
    for patience in (1, 3, 10):
        for ip in found:
            try:
                connection = socket.create_connection((ip, port), patience)
            except OSError as e:
                problem = e
                continue
            connection.settimeout(timeout)
            answered[host] = ip
            return connection
    raise problem


class _Connection(http.client.HTTPSConnection):
    def connect(self):
        self._create_connection = _connect
        super().connect()


def _new_connection(timeout):
    server = urllib.parse.urlsplit(BASE_URL)
    if server.scheme == "http":
        return http.client.HTTPConnection(server.netloc, timeout=timeout)
    proxy = urllib.request.getproxies().get("https")
    if not proxy or urllib.request.proxy_bypass(server.hostname):
        return _Connection(server.netloc, timeout=timeout)
    proxy = urllib.parse.urlsplit(proxy)
    connection = _Connection(proxy.hostname, proxy.port, timeout=timeout)
    connection.set_tunnel(server.netloc)
    return connection


def _send(path, headers, body, timeout):
    """Ask Sarvam. Returns the status and the answer. A connection that is still open is used again: it is quicker."""
    while True:
        try:
            connection, server, last_used = idle.pop()
        except IndexError:
            connection, server = _new_connection(timeout), None
        if server and (server != BASE_URL or time.monotonic() - last_used > 30):
            connection.close()
            continue
        try:
            if server:
                connection.sock.settimeout(timeout)
            connection.request("GET" if body is None else "POST", path, body, headers)
            answer = connection.getresponse()
            data = answer.read()
        except (OSError, http.client.HTTPException) as e:
            connection.close()
            if server and not isinstance(e, socket.timeout):
                continue  # Sarvam had closed it
            raise SarvamError("Could not reach Sarvam. Check your internet connection and try again.") from e
        if answer.will_close:
            connection.close()
        else:
            idle.append((connection, BASE_URL, time.monotonic()))
        return answer.status, data


def _call(path, key, body=None, content_type="application/json", timeout=60):
    headers = {"api-subscription-key": key, "User-Agent": "apnapan/0.7"}
    if body is not None:
        headers["Content-Type"] = content_type
    status, data = _send(path, headers, body, timeout)
    if status < 300:
        return json.loads(data)
    raw = data.decode("utf-8", "replace")
    try:
        detail = json.loads(raw)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        detail = raw[:200] or http.client.responses.get(status, "")
    print(f"Sarvam {path} returned {status}: {detail}")
    raise SarvamError(_friendly(status, detail), status)


def _post_json(path, key, payload, timeout=60):
    return _call(path, key, json.dumps(payload).encode(), timeout=timeout)


def _post_file(path, key, fields, filename, mime, data, field="file"):
    boundary = uuid.uuid4().hex
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
        for k, v in fields.items())
    body += (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"\r\n'
             f"Content-Type: {mime}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    return _call(path, key, body, f"multipart/form-data; boundary={boundary}")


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
    res = _post_file("/speech-to-text", key,
                     {"model": STT_MODEL, "mode": "transcribe", "language_code": language},
                     "note.wav", "audio/wav", wav)
    return res.get("transcript", "").strip(), res.get("language_code")


def dictate(key, wav, language, names):
    """What the speaker meant to say, without "um", repeats and false starts. Up to 30 seconds of audio."""
    fields = {"language_code": "or-IN" if language == "od-IN" else language}  # Dictate's own code for Odia
    # Names help only in the script of the text, and most people type names in English letters.
    words = [{"word": name} for name in names if name and name.isascii() == (language == "en-IN")]
    if words:
        fields["vocabulary"] = json.dumps(words, ensure_ascii=False)
    return (_post_file("/v2/dictate", key, fields, "note.wav", "audio/wav", wav).get("text") or "").strip()


def chat(key, model, messages, **options):
    """A chat model's answer."""
    payload = {"model": model, "messages": messages, "max_tokens": 4000, **options}
    path = "/v2/chat/completions"
    if model == CHAT_MODEL:
        # Sarvam 105B thinks first, which can use up max_tokens and leave no answer. This turns it off, but only here.
        path, payload["reasoning_effort"] = "/v1/chat/completions", None
    try:
        answer = _post_json(path, key, payload, timeout=20)["choices"][0]
        text = answer["message"]["content"].strip()
        if not text or answer.get("finish_reason") == "length":
            raise ValueError("The answer is empty or cut off.")
        return text
    except (KeyError, IndexError, TypeError, AttributeError, ValueError) as e:
        raise SarvamError("Sarvam's reply could not be read. Try again.") from e


def chat_json(key, system, user, schema):
    """An answer in the given JSON shape. If one model is busy, or its answer is empty or unreadable, the other answers.

    The user message is a text, or a list of parts such as a photo.
    """
    shape = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": schema}}
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for model in (OPEN_MODEL, CHAT_MODEL) if isinstance(user, str) else (OPEN_MODEL,):
        try:
            answer = json.loads(chat(key, model, messages, temperature=0.2, response_format=shape))
            if answer[schema["required"][0]]:
                return answer
            problem = SarvamError("Sarvam's reply was empty. Try again.")
        except (KeyError, TypeError, ValueError):
            problem = SarvamError("Sarvam's reply could not be read. Try again.")
        except SarvamError as e:
            if e.status in (401, 402, 403):  # the key or its credits, so the other model would fail too
                raise
            problem = e
        print(model, "gave no answer:", problem)
    raise problem


def translate(*args, **kwargs):
    """The same message in another language. See translate_checked."""
    return translate_checked(*args, **kwargs)[0]


def translate_checked(key, text, source, target, scene, what="voice note", gender=None):
    """The same message in another language, in words that people use at home. The scene says who speaks to whom.

    Sarvam 105B translates, and Prism compares the meaning. When Prism has doubts, 105B tries once more, and then
    Sarvam Translate does. The translation that Prism is most sure about is used. Also returns how sure that is,
    from 0 to 1, or None if nothing compared the meaning.
    """
    if source == target:
        return text, None
    text = re.sub(rf"\b(\d+)(st|nd|rd|th)(?= (of )?({MONTHS})\b)", r"\1", text)  # or 105B keeps "3rd January" as it is
    best, sure, spoken = "", 0, source in VOICE_LANGUAGES and target in VOICE_LANGUAGES
    if spoken:
        try:
            for temperature, enough in ((0, SURE), (0.3, MAYBE)):
                words = _translate_105b(key, text, target, scene, what, temperature)
                score = same_meaning(key, text, words, target)
                if score is None:
                    return words, None
                if score > sure:
                    best, sure = words, score
                if sure >= enough:
                    return best, sure
        except SarvamError as e:
            if e.status in (401, 402, 403):  # the key or its credits, so another model would fail too
                raise
            print("Sarvam 105B could not translate:", e)
    try:
        other = " ".join(_post_json("/translate", key, {
            "input": piece, "source_language_code": source, "target_language_code": target, "model": TRANSLATE_MODEL,
            "mode": "formal", **({"speaker_gender": gender} if gender else {})})["translated_text"]
            for piece in split_text(text, 1000))
    except SarvamError:
        if not best:
            raise
        return best, sure
    score = same_meaning(key, text, other, target) if spoken else None
    return (best, sure) if best and sure >= (score or 0) else (other, score)


def _translate_105b(key, text, target, scene, what, temperature):
    name = LANGUAGES[target]
    style = ("as someone who grew up with English would say it" if target == "en-IN" else
             f"in {name} script, with no English words")
    return chat(key, CHAT_MODEL, [
        {"role": "system", "content": (
            f"Translate a {what} into {name}. {scene} Use simple, warm, everyday spoken {name}, {style}. "
            f"Keep digits as digits, and dishes by their own names. Say everything that the {what} says, and add "
            "nothing, not even a name. If it asks something, translate the question, and don't answer it. "
            "Reply with the translation only.")},
        {"role": "user", "content": text}], temperature=temperature)


def same_meaning(key, text, translated, target):
    """How sure it is that a translation says the same, from 0 to 1, or None if Prism doesn't answer.

    Prism compares the meaning, and code finds lost numbers, words in the wrong script, added lines, and the wrong
    grandmother.
    """
    lost = [n for n in numbers(text) - numbers(translated) if n > 12]  # small ones are often said as words
    in_doubt = (lost or wrong_letters(translated, target) or added_lines(text, translated)
                or wrong_grandparent(text, translated))
    try:
        sure = decide(key, {"note": text, "translation": translated}, "Does the translation say the same as the note?")
    except (SarvamError, KeyError, TypeError, ValueError) as e:
        print("The meaning could not be compared:", e)
        sure = None
    return min(1 if sure is None else sure, 0.5) if in_doubt else sure


def numbers(text):
    """The numbers in a text, in whatever script their digits are."""
    return Counter(int(n) for n in re.findall(r"\d+", re.sub(r"(?<=\d),(?=\d)", "", text)))


def added_lines(text, translated):
    """Whether 105B wrote something before the translation: at times, a heading or its own instructions."""
    return len(translated) > 2 * len(text) + 40 or (":\n" in translated and ":\n" not in text)


def wrong_grandparent(text, translated):
    """Whether "Nani" became "दादी", the father's mother. Prism lets that pass, but Nani wouldn't."""
    said = re.findall("[a-z]+", text.lower())
    # Gujarati and Punjabi letters are in the same order as Hindi's, so this turns them into Hindi ones.
    hindi = "".join(chr(0x900 + ord(c) % 128) if c >= "\u0900" else c for c in translated)
    return any(name in said and right not in hindi and wrong in hindi for name, (right, wrong) in GRANDPARENTS.items())


def wrong_letters(text, language):
    """Whether a text has letters from another script: an English word, but not WhatsApp, BP or a unit such as ml."""
    words = re.sub(r"(?<![A-Za-z])([A-Z][a-z]*[A-Z][A-Za-z]*|[A-Za-z]{1,2})(?![A-Za-z])", "", text)
    return any(c.isalpha() and (ord(c) >> 7 if c > "\u024f" else 0) != SCRIPTS.get(language, 0) for c in words)


def translate_back(key, text, language):
    """What a translation says, close to its words, so that the sender can check it."""
    name = LANGUAGES[language]
    return chat(key, CHAT_MODEL, [
        {"role": "system", "content": (
            f"Translate this voice note into plain {name}, as literally as good {name} allows, so that the sender can "
            "check what it says. Reply with the translation only.")},
        {"role": "user", "content": text}], temperature=0)


def romanize(key, text, language):
    """The same words in English letters, for someone who can speak a language but can't read its script."""
    name = LANGUAGES[language]
    return chat(key, CHAT_MODEL, [
        {"role": "system", "content": (
            f"Write this {name} text in English letters, the way {name} speakers type it on WhatsApp, so that someone "
            f"who can't read {name} can say it aloud. Keep every word; don't translate. Reply with the text only.")},
        {"role": "user", "content": text}], temperature=0)


def read_letter(key, image, language, wait=2, limit=90):
    """Read the text in a photo of a letter with Sarvam Vision."""
    job = _post_file("/doc-ai/v1/job/parse", key,
                     {"language": language, "output_format": "md", "content_type": "mixed"},
                     "letter.jpg", "image/jpeg", image)["job_id"]
    deadline = time.monotonic() + limit
    while True:
        status = _call(f"/doc-ai/v1/job/{job}/status", key)["status"]
        if status in ("completed", "partially_completed"):
            break
        if status in ("failed", "rejected"):
            raise SarvamError("Sarvam could not read that photo. Try a sharper, well-lit one.")
        if time.monotonic() > deadline:
            raise SarvamError("Reading the letter is taking too long. Try again in a minute.")
        time.sleep(wait)
    url = _call(f"/doc-ai/v1/job/{job}/download-url", key)["url"]
    try:
        with urllib.request.urlopen(url, timeout=60) as res:  # a signed link, so no key is sent
            pages = zipfile.ZipFile(io.BytesIO(res.read()))
    except (OSError, zipfile.BadZipFile) as e:
        raise SarvamError("The letter was read, but the text could not be downloaded. Try again.") from e
    text = "\n".join(pages.read(n).decode("utf-8", "replace") for n in sorted(pages.namelist()) if n.endswith(".md"))
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)|<[^>]+>|^[#>\s]+|[*_`|]+", " ", text, flags=re.M)
    return re.sub(r"\s+", " ", text).strip()


def speak(key, text, language, gender):
    """Text to speech. Returns MP3 bytes."""
    audio = b""
    for piece in split_text(text, 2500):
        payload = {"text": piece, "language_code": language, "model": TTS_MODEL,
                   "speaker": VOICES[gender][language],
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


def voice_sample(wav, shortest=5, longest=14):
    """The start of a recording, as a sample of the speaker's voice. None if it is too short to copy."""
    try:
        with wave.open(io.BytesIO(wav)) as source:
            if source.getnframes() < shortest * source.getframerate():
                return None
            params, frames = source.getparams(), source.readframes(longest * source.getframerate())
    except (wave.Error, EOFError):
        return None
    out = io.BytesIO()
    with wave.open(out, "wb") as sample:
        sample.setparams(params)
        sample.writeframes(frames)
    return out.getvalue()


def speak_as(key, text, language, sample):
    """Text to speech in the voice heard in the sample. Returns MP3 bytes.

    The sample goes along with each request, so no copy of the voice is saved on the Sarvam account.
    """
    audio = b""
    for piece in split_text(text, 1000):
        res = _post_file("/voices/clone", key,
                         {"text": piece, "language_code": language, "output_audio_codec": "mp3",
                          "remove_background_noise": "true"},
                         "voice.wav", "audio/wav", sample, field="ref_audio")
        audio += base64.b64decode(res["audio_b64"])
    return audio


def decide(key, state, question):
    """Ask Sarvam Prism a yes/no question. Returns the probability of yes, from 0 to 1."""
    res = _post_json("/v2/systemone", key, {
        "model": DECIDE_MODEL, "state": state, "questions": {"answer": {"type": "noul", "instructions": question}}})
    return float(res["answers"]["answer"]["noul"])
