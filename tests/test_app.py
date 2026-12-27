"""Runs the real server against a stand-in for Sarvam, checking every request it makes.

Run:  python -m unittest discover tests
"""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import unittest.mock
import urllib.error
import urllib.request
import wave
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("SARVAM_API_KEY", None)
import app  # noqa: E402
import sarvam  # noqa: E402

calls, fail = [], {}


def wav(seconds):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return base64.b64encode(out.getvalue()).decode()


def paths():
    return [c[0] for c in calls]


class FakeSarvam(BaseHTTPRequestHandler):
    def do_GET(self):
        calls.append((self.path, self.headers["api-subscription-key"]))
        if self.path == "/letter.zip":
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("letter.md", "# Dear child\n\n**Come** home soon.")
                z.writestr("manifest.json", "{}")
            data = out.getvalue()
        elif self.path.endswith("/status"):
            statuses = fail.get("statuses", ["completed"])
            data = json.dumps({"status": statuses.pop(0) if len(statuses) > 1 else statuses[0]}).encode()
        else:
            data = json.dumps({"url": sarvam.BASE_URL + "/letter.zip"}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        is_file = self.headers["Content-Type"].startswith("multipart/")
        body = raw if is_file else json.loads(raw)
        calls.append((self.path, body))
        status = 403 if self.headers["api-subscription-key"] != "good" else fail.get(self.path, 200)
        if status == 200 and self.path == "/text-to-speech" and body.get("speaker") in fail.get("speakers", ()):
            status = 400
        out = {"error": {"message": "nope"}} if status != 200 else {
            "/speech-to-text": {"transcript": "knee checkup on Monday", "language_code": "hi-IN"},
            "/v2/dictate": {"text": fail.get("dictated", "Hello Nani."), "transcript": "um hello Nani"},
            "/translate": {"translated_text": "T:" + (body["input"] if isinstance(body, dict) and "input" in body else "")},
            "/transliterate": {"transliterated_text": "namaste"},
            "/voices/clone": {"audio_b64": base64.b64encode(b"myvoice").decode()},
            "/v2/systemone": {"answers": {"answer": {"type": "noul", "noul": fail.get("urgent", 0.1)}}},
            "/doc-ai/v1/job/parse": {"job_id": "j1", "status": "pending"},
            "/text-to-speech": {"audios": [base64.b64encode(b"mp3").decode()]},
            "/v2/chat/completions": {"choices": [{"message": {"content": json.dumps(
                {"summary": "Checkup on Monday.", "ask_next": ["How was the checkup?"], "ideas": ["Hi Nani"]})}}]},
        }[self.path]
        data = json.dumps(out).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake, cls.server = serve(FakeSarvam), serve(app.Handler)
        sarvam.BASE_URL = f"http://127.0.0.1:{cls.fake.server_port}"
        cls.url = f"http://localhost:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        for s in (cls.fake, cls.server):
            s.shutdown()
            s.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        app.DATA, app.ENV_FILE = Path(self.tmp.name), Path(self.tmp.name) / ".env"
        app.PUBLIC = False
        app.usage.update(day=None, total=0, visitors={})
        calls.clear()
        fail.clear()

    def tearDown(self):
        app.PUBLIC = False
        self.tmp.cleanup()

    def req(self, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers=headers or {})
        try:
            with urllib.request.urlopen(request) as r:
                raw = r.read()
                return r.status, raw if path.startswith("/audio") else json.loads(raw)
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def ready(self, whose_voice="standard"):
        self.req("/api/key", {"key": "good"})
        self.req("/api/profile", {"name": "Asha", "language": "en-IN", "voice": "Female", "whose_voice": whose_voice})
        _, s = self.req("/api/people", {"name": "Nani", "relation": "Grandmother", "language": "hi-IN", "every_days": "7"})
        calls.clear()
        return s["people"][0]["id"]

    def test_wrong_key_is_refused_and_not_saved(self):
        status, out = self.req("/api/key", {"key": "bad"})
        self.assertEqual(status, 502)
        self.assertIn("rejected the API key", out["error"])
        self.assertFalse(self.req("/api/state")[1]["has_key"])

    def test_key_is_never_sent_to_the_page(self):
        self.ready()
        self.assertNotIn('"good"', json.dumps(self.req("/api/state")[1]))

    def test_send_goes_through_speech_translate_and_voice(self):
        pid = self.ready()
        status, note = self.req(f"/api/people/{pid}/send", {"chunks": [base64.b64encode(b"RIFFwav").decode()]})
        self.assertEqual(status, 200, note)
        self.assertEqual(paths(), ["/v2/dictate", "/translate", "/text-to-speech", "/transliterate"])
        self.assertEqual((note["original"], note["say"]), ("Hello Nani.", "namaste"))
        self.assertIn(b"RIFFwav", calls[0][1])
        self.assertIn(b'[{"word": "Asha"}, {"word": "Nani"}]', calls[0][1])
        self.assertEqual(calls[1][1]["target_language_code"], "hi-IN")
        self.assertEqual(calls[2][1]["text"], note["translated"])
        self.assertEqual(self.req("/audio/" + note["audio"]), (200, b"mp3"))
        self.assertIsNotNone(self.req("/api/state")[1]["people"][0]["last_contact"])

    def test_exact_words_are_used_when_dictate_fails(self):
        pid = self.ready()
        for failure in ({"/v2/dictate": 503}, {"dictated": ""}):
            fail.clear()
            fail.update(failure)
            calls.clear()
            status, note = self.req(f"/api/people/{pid}/send", {"chunks": ["QUJD"]})
            self.assertEqual((status, note["original"]), (200, "knee checkup on Monday"))
            self.assertEqual(paths()[:2], ["/v2/dictate", "/speech-to-text"])
            self.assertIn(b"saaras:v4", calls[1][1])

    def test_dictate_gets_its_own_language_code_and_names_in_the_same_script(self):
        sarvam.dictate("good", b"x", "od-IN", ("Asha", "ନାନୀ"))
        sent = calls[0][1].decode()
        self.assertIn("or-IN", sent)
        self.assertIn('[{"word": "ନାନୀ"}]', sent)

    def test_live_talk_interprets_both_ways_and_saves_only_a_summary(self):
        pid = self.ready("own")
        fail["urgent"] = 0.9
        self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"]})
        calls.clear()
        _, mine = self.req(f"/api/people/{pid}/live", {"who": "me", "chunks": [wav(8)]})
        self.assertEqual(paths(), ["/speech-to-text", "/translate", "/text-to-speech"])
        self.assertEqual(base64.b64decode(mine["audio"]), b"mp3")
        calls.clear()
        _, theirs = self.req(f"/api/people/{pid}/live", {"who": "them", "chunks": [wav(2)]})
        self.assertEqual(paths(), ["/speech-to-text", "/translate"])
        self.assertEqual(calls[1][1]["target_language_code"], "en-IN")
        self.assertNotIn("audio", theirs)
        nani = self.req("/api/state")[1]["people"][0]
        self.assertEqual((len(nani["notes"]), nani["urgent"]), (1, True))

        calls.clear()
        turns = [{"who": "me", "text": "How are you?"}, {"who": "them", "text": "I have a checkup."}]
        _, note = self.req(f"/api/people/{pid}/call", {"turns": turns})
        self.assertIn("Me: How are you?\nNani: I have a checkup.", calls[0][1]["messages"][1]["content"])
        self.assertEqual((note["kind"], note["translated"]), ("call", "Checkup on Monday."))
        nani = self.req("/api/state")[1]["people"][0]
        self.assertEqual((len(nani["ask_next"]), nani["urgent"]), (2, False))
        self.assertEqual(nani["last_contact"], note["at"])

    def test_live_talk_refuses_what_it_cannot_do(self):
        pid = self.ready()
        for turns in (None, [], 5, [{"who": "me"}], ["x"]):
            self.assertEqual(self.req(f"/api/people/{pid}/call", {"turns": turns})[0], 400)
        _, s = self.req("/api/people", {"name": "Dadi", "relation": "Grandmother", "language": "ur-IN"})
        status, out = self.req(f"/api/people/{s['people'][1]['id']}/live", {"who": "me", "text": "Hello"})
        self.assertEqual(status, 400)
        self.assertIn("Urdu", out["error"])
        self.assertEqual(calls, [])

    def test_reply_makes_follow_up_that_can_be_ticked_off(self):
        pid = self.ready()
        _, note = self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD", "QUJD"]})
        self.assertEqual([c[0] for c in calls].count("/speech-to-text"), 2)
        self.assertEqual(note["ask_next"], ["How was the checkup?"])
        person = self.req("/api/state")[1]["people"][0]
        _, s = self.req(f"/api/people/{pid}/asked", {"item": person["ask_next"][0]["id"]})
        self.assertEqual(s["people"][0]["ask_next"], [])

    def test_reply_is_kept_when_follow_ups_fail(self):
        pid = self.ready()
        fail["/v2/chat/completions"] = 503
        status, note = self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"]})
        self.assertEqual(status, 200)
        self.assertIn("warning", note)
        self.assertTrue(note["translated"])

    def test_missing_voice_falls_back_to_default(self):
        pid = self.ready()
        fail["speakers"] = ("ritu_hi_customer_warm",)
        status, _ = self.req(f"/api/people/{pid}/send", {"text": "Hello"})
        self.assertEqual(status, 200)
        self.assertNotIn("speaker", [c for c in calls if c[0] == "/text-to-speech"][-1][1])

    def test_note_is_kept_when_transliteration_fails(self):
        pid = self.ready()
        fail["/transliterate"] = 500
        status, note = self.req(f"/api/people/{pid}/send", {"text": "Hello"})
        self.assertEqual(status, 200)
        self.assertTrue(note["audio"])
        self.assertNotIn("say", note)

    def test_language_without_voice_gets_text_only(self):
        self.ready()
        _, s = self.req("/api/people", {"name": "Dadi", "relation": "Grandmother", "language": "mai-IN"})
        calls.clear()
        status, note = self.req(f"/api/people/{s['people'][1]['id']}/send", {"text": "Hello"})
        self.assertEqual(status, 200)
        self.assertNotIn("audio", note)
        self.assertEqual([c[0] for c in calls], ["/translate"])
        self.assertEqual((calls[0][1]["model"], calls[0][1]["mode"]), ("sarvam-translate:v1", "formal"))

    def test_letter_is_read_translated_and_followed_up(self):
        pid = self.ready()
        fail["statuses"] = ["pending", "completed"]
        photo = base64.b64encode(b"\xff\xd8photo").decode()
        with unittest.mock.patch("sarvam.time.sleep"):
            status, note = self.req(f"/api/people/{pid}/letter", {"image": photo})
        self.assertEqual(status, 200, note)
        self.assertEqual(note["original"], "Dear child Come home soon.")
        self.assertEqual(note["ask_next"], ["How was the checkup?"])
        self.assertIn(("/letter.zip", None), calls)  # the key is not sent to the download link

    def test_unreadable_letter_saves_nothing(self):
        pid = self.ready()
        fail["statuses"] = ["failed"]
        status, out = self.req(f"/api/people/{pid}/letter", {"image": base64.b64encode(b"\xff\xd8x").decode()})
        self.assertEqual(status, 502)
        self.assertIn("sharper", out["error"])
        self.assertEqual(self.req(f"/api/people/{pid}/letter", {"image": "QUJD"})[0], 400)
        self.assertEqual(self.req("/api/state")[1]["people"][0]["notes"], [])

    def test_failed_send_saves_nothing(self):
        pid = self.ready()
        fail["/text-to-speech"] = 402
        status, out = self.req(f"/api/people/{pid}/send", {"text": "Hello"})
        self.assertEqual(status, 502)
        self.assertIn("credits", out["error"])
        self.assertEqual(self.req("/api/state")[1]["people"][0]["notes"], [])

    def test_suggestions_and_remove(self):
        pid = self.ready()
        self.assertEqual(self.req(f"/api/people/{pid}/suggest", {})[1]["ideas"], ["Hi Nani"])
        self.assertEqual(self.req(f"/api/people/{pid}/remove", {})[1]["people"], [])

    def test_own_voice_is_copied_from_the_recording(self):
        pid = self.ready("own")
        _, note = self.req(f"/api/people/{pid}/send", {"chunks": [wav(20), wav(3)]})
        self.assertEqual(self.req("/audio/" + note["audio"])[1], b"myvoice")
        self.assertTrue(note["own_voice"])
        self.assertNotIn("/text-to-speech", paths())
        sent = dict(calls)["/voices/clone"]
        self.assertIn(b'name="ref_audio"', sent)
        self.assertIn(b"hi-IN", sent)
        sample = sent[sent.index(b"RIFF"):sent.rindex(b"\r\n--")]
        with wave.open(io.BytesIO(sample)) as w:  # the API refuses samples over 15 seconds
            self.assertEqual(w.getnframes() / w.getframerate(), 14)

    def test_own_voice_falls_back_and_says_so(self):
        pid = self.ready("own")
        for body, words in (({"chunks": [wav(4)]}, "5 seconds"), ({"text": "Hello"}, "as text")):
            _, note = self.req(f"/api/people/{pid}/send", body)
            self.assertIn(words, note["hint"])
            self.assertNotIn("own_voice", note)
        self.assertNotIn("/voices/clone", paths())
        fail["/voices/clone"] = 422
        _, note = self.req(f"/api/people/{pid}/send", {"chunks": [wav(8)]})
        self.assertIn("didn't work", note["hint"])
        self.assertEqual(self.req("/audio/" + note["audio"])[1], b"mp3")

    def test_standard_voice_never_copies_the_recording(self):
        pid = self.ready()
        self.req(f"/api/people/{pid}/send", {"chunks": [wav(10)]})
        self.assertNotIn("/voices/clone", paths())

    def test_voice_choice_is_required(self):
        self.req("/api/key", {"key": "good"})
        status, out = self.req("/api/profile", {"name": "Asha", "language": "en-IN", "voice": "Female"})
        self.assertEqual(status, 400)
        self.assertIn("whose voice", out["error"])

    def test_urgent_reply_asks_for_a_call_until_they_talk(self):
        pid = self.ready()
        fail["urgent"] = 0.93
        _, note = self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"]})
        self.assertTrue(note["urgent"])
        self.assertTrue(self.req("/api/state")[1]["people"][0]["urgent"])
        _, s = self.req(f"/api/people/{pid}/called", {})
        self.assertFalse(s["people"][0]["urgent"])

    def test_ordinary_reply_is_not_urgent_and_check_can_fail(self):
        pid = self.ready()
        self.assertFalse(self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"]})[1]["urgent"])
        fail["/v2/systemone"] = 503
        status, note = self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"]})
        self.assertEqual(status, 200)
        self.assertNotIn("urgent", note)
        self.assertTrue(note["ask_next"])

    def test_sample_reply_is_made_once_and_labelled(self):
        pid = self.ready()
        first = self.req(f"/api/people/{pid}/sample", {"which": "urgent"})[1]["audio"]
        self.assertEqual(base64.b64decode(first), b"mp3")
        calls.clear()
        self.assertEqual(self.req(f"/api/people/{pid}/sample", {"which": "urgent"})[1]["audio"], first)
        self.assertEqual(self.req(f"/api/people/{pid}/sample", {"which": "../x"})[0], 400)
        self.assertEqual(calls, [])
        fail["urgent"] = 0.9
        _, note = self.req(f"/api/people/{pid}/receive", {"chunks": ["QUJD"], "sample": True})
        self.assertTrue(note["sample"])
        nani = self.req("/api/state")[1]["people"][0]
        self.assertIsNone(nani["last_contact"])  # trying a sample is not being in touch
        self.assertTrue(nani["urgent"])

    def public_visitor(self):
        """Open the public demo like a new browser would. Returns a function that sends requests."""
        with urllib.request.urlopen(self.url + "/api/state") as r:
            cookie = r.headers["Set-Cookie"]
            self.assertIn("HttpOnly; Secure; SameSite=Lax", cookie)
        head = {"Cookie": cookie.split(";")[0], "Host": "apnapan.example", "Origin": "https://apnapan.example"}
        return lambda path, body=None: self.req(path, body, head)

    def go_public(self):
        app.PUBLIC = True
        env = unittest.mock.patch.dict(os.environ, {"SARVAM_API_KEY": "good"})
        env.start()
        self.addCleanup(env.stop)

    def set_up(self, visitor):
        visitor("/api/profile", {"name": "Asha", "language": "en-IN", "voice": "Female", "whose_voice": "standard"})
        _, s = visitor("/api/people", {"name": "Nani", "relation": "Grandmother", "language": "hi-IN"})
        return s["people"][0]["id"]

    def test_public_visitors_cannot_see_each_other(self):
        self.go_public()
        one, two = self.public_visitor(), self.public_visitor()
        pid = self.set_up(one)
        _, note = one(f"/api/people/{pid}/send", {"text": "Hello"})
        self.assertEqual(one("/audio/" + note["audio"])[0], 200)
        self.assertEqual(two("/audio/" + note["audio"])[0], 404)
        self.assertEqual(self.req("/audio/" + note["audio"])[0], 404)
        self.assertEqual(two("/api/state")[1]["people"], [])
        self.assertEqual(two(f"/api/people/{pid}/send", {"text": "Hello"})[0], 400)
        self.assertFalse((app.DATA / "family.json").exists())

    def test_public_demo_protects_the_key_and_the_credits(self):
        self.go_public()
        one = self.public_visitor()
        self.assertNotIn('"good"', json.dumps(one("/api/state")[1]))
        self.assertEqual(one("/api/key", {"key": "good"})[0], 400)
        self.assertIn("session has ended", self.req("/api/profile", {"name": "x"})[1]["error"])
        pid = self.set_up(one)
        with unittest.mock.patch.multiple(app, VISITOR_LIMIT=2, DAILY_LIMIT=3):
            for _ in range(2):
                self.assertEqual(one(f"/api/people/{pid}/send", {"text": "Hello"})[0], 200)
            calls.clear()
            status, out = one(f"/api/people/{pid}/send", {"text": "Hello"})
            self.assertEqual((status, calls), (400, []))
            self.assertIn("your tries", out["error"])
            two = self.public_visitor()
            pid = self.set_up(two)
            self.assertEqual(two(f"/api/people/{pid}/send", {"text": "Hello"})[0], 200)
            self.assertIn("limit for today", two(f"/api/people/{pid}/send", {"text": "Hello"})[1]["error"])
        fail["/translate"] = 402
        self.assertNotIn("credits", two(f"/api/people/{pid}/send", {"text": "Hello"})[1]["error"])

    def test_public_notes_are_deleted_after_a_day_without_use(self):
        self.go_public()
        one = self.public_visitor()
        self.set_up(one)
        folder = next((app.DATA / "visitors").iterdir())
        old = app.time.time() - app.KEEP_SECONDS - 60
        os.utime(folder, (old, old))
        self.public_visitor()
        self.assertFalse(folder.exists())
        self.assertIn("session has ended", one("/api/people", {"name": "x"})[1]["error"])

    def test_page_answers_health_checks(self):
        request = urllib.request.Request(self.url + "/", method="HEAD")
        with urllib.request.urlopen(request) as r:
            self.assertEqual((r.status, r.read()), (200, b""))
        with urllib.request.urlopen(self.url + "/sample-letter.jpg") as r:
            self.assertEqual(r.headers["Content-Type"], "image/jpeg")

    def test_other_sites_are_blocked(self):
        self.assertEqual(self.req("/api/state", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("/api/state", headers={"Host": "evil.example"})[0], 403)

    def test_long_text_is_split_within_limits(self):
        text = "यह एक वाक्य है। " * 200 + "x" * 2500
        pieces = sarvam.split_text(text, 1000)
        self.assertTrue(all(0 < len(p) <= 1000 for p in pieces))
        self.assertEqual("".join("".join(pieces).split()), "".join(text.split()))


if __name__ == "__main__":
    unittest.main()
