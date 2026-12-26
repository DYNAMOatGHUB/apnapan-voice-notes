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
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("SARVAM_API_KEY", None)
import app  # noqa: E402
import sarvam  # noqa: E402

calls, fail = [], {}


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
        body = raw if self.path in ("/speech-to-text", "/doc-ai/v1/job/parse") else json.loads(raw)
        calls.append((self.path, body))
        status = 403 if self.headers["api-subscription-key"] != "good" else fail.get(self.path, 200)
        if status == 200 and self.path == "/text-to-speech" and body.get("speaker") in fail.get("speakers", ()):
            status = 400
        out = {"error": {"message": "nope"}} if status != 200 else {
            "/speech-to-text": {"transcript": "knee checkup on Monday", "language_code": "hi-IN"},
            "/translate": {"translated_text": "T:" + (body["input"] if isinstance(body, dict) and "input" in body else "")},
            "/transliterate": {"transliterated_text": "namaste"},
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
        calls.clear()
        fail.clear()

    def tearDown(self):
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

    def ready(self):
        self.req("/api/key", {"key": "good"})
        self.req("/api/profile", {"name": "Asha", "language": "en-IN", "voice": "Female"})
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
        self.assertEqual([c[0] for c in calls], ["/speech-to-text", "/translate", "/text-to-speech", "/transliterate"])
        self.assertEqual(note["say"], "namaste")
        self.assertIn(b"saaras:v4", calls[0][1])
        self.assertIn(b"RIFFwav", calls[0][1])
        self.assertEqual(calls[1][1]["target_language_code"], "hi-IN")
        self.assertEqual(calls[2][1]["text"], note["translated"])
        self.assertEqual(self.req("/audio/" + note["audio"]), (200, b"mp3"))
        self.assertIsNotNone(self.req("/api/state")[1]["people"][0]["last_contact"])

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
