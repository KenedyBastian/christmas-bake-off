import base64
from concurrent.futures import ThreadPoolExecutor
import http.client
import io
import json
import tempfile
import threading
import time
import unittest

from PIL import Image

from server import BakeOffServer


class ContestTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.start_server()
        output = io.BytesIO()
        image = Image.new("RGB", (40, 30), "brown")
        exif = Image.Exif()
        exif[270] = "Private camera metadata"
        image.save(output, "JPEG", exif=exif)
        self.photo = base64.b64encode(output.getvalue()).decode()
        self.cookie = self.login()

    def start_server(self):
        self.server = BakeOffServer(("127.0.0.1", 0), self.directory.name,
                                    "test-admin-password")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def stop_server(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def tearDown(self):
        self.stop_server()
        self.directory.cleanup()

    def request(self, path, body=None, cookie=None, origin=None):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=10)
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        if origin:
            headers["Origin"] = origin
        try:
            connection.request("GET" if body is None else "POST", path,
                               json.dumps(body) if body is not None else None, headers)
            response = connection.getresponse()
            data = response.read()
            if response.getheader("Content-Type") == "application/json":
                data = json.loads(data)
            return response.status, data, dict(response.getheaders())
        finally:
            connection.close()

    def login(self):
        status, _, headers = self.request("/api/admin/login",
                                          {"password": "test-admin-password"})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", headers["Set-Cookie"])
        self.assertIn("SameSite=Strict", headers["Set-Cookie"])
        return headers["Set-Cookie"].split(";")[0]

    def add_cookie(self, name="Gingerbread"):
        status, data, _ = self.request("/api/admin/cookies",
                                       {"name": name, "photo": self.photo}, self.cookie)
        self.assertEqual(status, 201)
        return data["id"]

    def ballot(self, name, tasting, decorated):
        return {"name": name, "tasting": tasting, "decorated": decorated}

    def test_admin_authentication_and_private_counts(self):
        self.assertEqual(self.request("/api/admin/login", {"password": "wrong"})[0], 401)
        self.assertEqual(self.request("/api/admin/cookies")[0], 401)
        self.assertEqual(self.request("/api/admin/cookies",
                                     {"name": "Cookie", "photo": self.photo})[0], 401)
        first = self.add_cookie()
        second = self.add_cookie("Snowflakes")
        self.assertEqual(self.request("/api/votes",
                                     self.ballot("Jane Doe", first, second))[0], 201)
        public = self.request("/api/cookies")[1]["cookies"]
        self.assertEqual(set(public[0]), {"id", "name", "photo"})
        counts = self.request("/api/admin/cookies", cookie=self.cookie)[1]["cookies"]
        self.assertEqual([(row["tasting"], row["decorated"]) for row in counts],
                         [(1, 0), (0, 1)])
        self.assertEqual(self.request("/api/admin/logout", {}, self.cookie)[0], 200)
        self.assertEqual(self.request("/api/admin/cookies", cookie=self.cookie)[0], 401)

    def test_name_normalization_and_final_ballots(self):
        entry = self.add_cookie()
        self.assertEqual(self.request("/api/votes",
                                     self.ballot("Jane Doe", entry, entry))[0], 201)
        for name in ("jane doe", "  JANE   DOE ", "Jane\tDoe"):
            self.assertEqual(self.request("/api/votes",
                                         self.ballot(name, entry, entry))[0], 409)
        self.assertEqual(self.request("/api/votes",
                                     self.ballot("Jane Smith", entry, entry))[0], 201)
        with self.server.connect() as db:
            rows = db.execute("SELECT phone_hash FROM votes").fetchall()
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[0][0], rows[1][0])
            self.assertEqual(len(rows[0][0]), 64)
            self.assertNotIn("jane", rows[0][0])

    def test_concurrent_duplicate_submissions(self):
        entry = self.add_cookie()
        ballot = self.ballot("Concurrent Carol", entry, entry)
        with ThreadPoolExecutor(max_workers=4) as pool:
            statuses = list(pool.map(lambda _: self.request("/api/votes", ballot)[0],
                                     range(4)))
        self.assertEqual(sorted(statuses), [201, 409, 409, 409])
        counts = self.request("/api/admin/cookies", cookie=self.cookie)[1]["cookies"][0]
        self.assertEqual((counts["tasting"], counts["decorated"]), (1, 1))

    def test_invalid_ballot_does_not_consume_name(self):
        entry = self.add_cookie()
        name = "Holly Berry"
        for ballot in (self.ballot(name, entry, 9999),
                       self.ballot("   ", entry, entry),
                       self.ballot("x" * 61, entry, entry),
                       self.ballot(name, True, entry),
                       self.ballot(name, entry, None)):
            self.assertEqual(self.request("/api/votes", ballot)[0], 400)
        self.assertEqual(self.request("/api/votes", self.ballot(name, entry, entry))[0], 201)

    def test_photos_are_reencoded_without_metadata(self):
        entry = self.add_cookie("<script>alert('cookie')</script>")
        status, photo, headers = self.request(f"/api/photos/{entry}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "image/jpeg")
        with Image.open(io.BytesIO(photo)) as image:
            self.assertFalse(image.getexif())
        self.assertNotIn(b"Private camera metadata", photo)
        for photo in ("not-base64!", base64.b64encode(b"not an image").decode()):
            self.assertEqual(self.request("/api/admin/cookies",
                                         {"name": "Bad photo", "photo": photo},
                                         self.cookie)[0], 400)
        self.assertEqual(self.request("/api/admin/cookies",
                                     {"name": " ", "photo": self.photo}, self.cookie)[0], 400)
        self.assertEqual(len(self.request("/api/cookies")[1]["cookies"]), 1)

    def test_data_and_duplicate_protection_survive_restart(self):
        entry = self.add_cookie()
        ballot = self.ballot("Rudolph Reindeer", entry, entry)
        self.assertEqual(self.request("/api/votes", ballot)[0], 201)
        self.stop_server()
        self.start_server()
        self.assertEqual(len(self.request("/api/cookies")[1]["cookies"]), 1)
        self.assertEqual(self.request("/api/votes", ballot)[0], 409)
        self.assertEqual(self.request(f"/api/photos/{entry}")[0], 200)

    def test_cross_origin_requests_and_private_files_are_blocked(self):
        entry = self.add_cookie()
        self.assertEqual(self.request("/api/votes",
                                     self.ballot("Buddy Elf", entry, entry),
                                     origin="https://another.example")[0], 403)
        for path in ("/data/bakeoff.sqlite3", "/server.py", "/.env",
                     "/images/../data/bakeoff.sqlite3", "/requirements.txt"):
            self.assertEqual(self.request(path)[0], 404)
        self.assertEqual(self.request("/admin")[0], 200)
        self.assertEqual(self.request("/admin.html")[0], 200)

    def test_expired_session_and_login_rate_limit(self):
        with self.server.connect() as db:
            db.execute("UPDATE sessions SET expires = ?", (time.time() - 1,))
        self.assertEqual(self.request("/api/admin/cookies", cookie=self.cookie)[0], 401)
        self.assertEqual(self.request("/api/admin/cookies",
                                     {"name": "Cookie", "photo": self.photo},
                                     self.cookie)[0], 401)
        for _ in range(9):
            self.assertEqual(self.request("/api/admin/login", {"password": "wrong"})[0], 401)
        self.assertEqual(self.request("/api/admin/login",
                                     {"password": "test-admin-password"})[0], 429)


if __name__ == "__main__":
    unittest.main()
