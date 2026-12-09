import argparse
import base64
import binascii
from contextlib import contextmanager
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import secrets
import sqlite3
import threading
import time
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from PIL import Image, ImageOps, UnidentifiedImageError


ROOT = Path(__file__).resolve().parent
MAX_BODY = 12 * 1024 * 1024
Image.MAX_IMAGE_PIXELS = 20_000_000


class RequestError(Exception):
    def __init__(self, status, message):
        self.status = status
        self.message = message


class BakeOffServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, data_dir, password, secure_cookie=False):
        if not password:
            raise ValueError("Set BAKEOFF_ADMIN_PASSWORD before starting the server.")
        data_dir = Path(data_dir)
        data_dir.mkdir(parents=True, exist_ok=True)
        self.database = data_dir / "bakeoff.sqlite3"
        self.password = password
        self.secure_cookie = secure_cookie
        self.login_attempts = {}
        self.login_lock = threading.Lock()
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY, value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS cookies (
                    id INTEGER PRIMARY KEY, name TEXT NOT NULL, photo BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS votes (
                    phone_hash TEXT NOT NULL,
                    category TEXT NOT NULL CHECK(category IN ('tasting', 'decorated')),
                    cookie_id INTEGER NOT NULL REFERENCES cookies(id),
                    PRIMARY KEY (phone_hash, category)
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY, expires REAL NOT NULL
                );
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES ('phone_key', ?)",
                       (secrets.token_hex(32),))
            self.phone_key = bytes.fromhex(db.execute(
                "SELECT value FROM settings WHERE key = 'phone_key'").fetchone()[0])
        super().__init__(address, Handler)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.database, timeout=15)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def check_login_limit(self, address):
        now = time.time()
        with self.login_lock:
            self.login_attempts = {
                ip: attempts for ip, attempts in self.login_attempts.items()
                if attempts[-1] > now - 900
            }
            attempts = [stamp for stamp in self.login_attempts.get(address, [])
                        if stamp > now - 900]
            if len(attempts) >= 10 or len(self.login_attempts) >= 10000:
                raise RequestError(429, "Too many login attempts. Try again in 15 minutes.")
            attempts.append(now)
            self.login_attempts[address] = attempts


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        logging.info("%s %s", self.client_address[0], format % args)

    def respond(self, status, content, content_type="application/json", cookie=None):
        if content_type == "application/json":
            content = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                         "object-src 'none'; base-uri 'self'; frame-ancestors 'none'; "
                         "form-action 'self'")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(content)

    def session_hash(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except CookieError as error:
            raise RequestError(400, "Invalid cookie header.") from error
        token = cookie.get("bakeoff_session")
        return hashlib.sha256(token.value.encode()).hexdigest() if token else ""

    def require_admin(self, db):
        row = db.execute("SELECT expires FROM sessions WHERE token_hash = ?",
                         (self.session_hash(),)).fetchone()
        if not row or row["expires"] <= time.time():
            raise RequestError(401, "Please log in to the admin page.")

    def session_cookie(self, token, max_age):
        secure = "; Secure" if self.server.secure_cookie else ""
        return (f"bakeoff_session={token}; HttpOnly; SameSite=Strict; Path=/; "
                f"Max-Age={max_age}{secure}")

    def read_json(self):
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            raise RequestError(415, "Send this request as JSON.")
        origin = self.headers.get("Origin")
        if origin:
            parsed = urlsplit(origin)
            if (parsed.scheme not in ("http", "https")
                    or parsed.netloc != self.headers.get("Host")):
                raise RequestError(403, "Requests must come from this website.")
        if self.headers.get("Sec-Fetch-Site") == "cross-site":
            raise RequestError(403, "Requests must come from this website.")
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise RequestError(400, "Invalid request size.") from error
        if size <= 0 or size > MAX_BODY:
            raise RequestError(413, "The upload is too large (maximum 8 MB photo).")
        try:
            payload = json.loads(self.rfile.read(size))
        except (ValueError, UnicodeDecodeError) as error:
            raise RequestError(400, "Invalid JSON request.") from error
        if not isinstance(payload, dict):
            raise RequestError(400, "Expected a JSON object.")
        return payload

    def do_GET(self):
        self.handle_request("GET")

    def do_POST(self):
        self.handle_request("POST")

    def handle_request(self, method):
        try:
            with self.server.connect() as db:
                self.route(method, urlsplit(self.path).path, db)
        except RequestError as error:
            self.respond(error.status, {"error": error.message})
        except (sqlite3.Error, OSError):
            logging.exception("Unable to complete request")
            self.respond(500, {"error": "Unable to save or load contest data. Please try again."})

    def route(self, method, path, db):
        if method == "GET":
            if path == "/api/cookies":
                rows = db.execute("SELECT id, name FROM cookies ORDER BY id").fetchall()
                self.respond(200, {"cookies": [
                    {"id": row["id"], "name": row["name"],
                     "photo": f"/api/photos/{row['id']}"} for row in rows]})
                return
            photo_match = re.fullmatch(r"/api/photos/([0-9]+)", path)
            if photo_match:
                row = db.execute("SELECT photo FROM cookies WHERE id = ?",
                                 (photo_match[1],)).fetchone()
                if not row:
                    raise RequestError(404, "Cookie photo not found.")
                self.respond(200, row["photo"], "image/jpeg")
                return
            if path in ("/api/admin/session", "/api/admin/cookies"):
                self.require_admin(db)
                if path.endswith("/session"):
                    self.respond(200, {"authenticated": True})
                else:
                    rows = db.execute("""
                        SELECT c.id, c.name,
                            SUM(CASE WHEN v.category = 'tasting' THEN 1 ELSE 0 END) AS tasting,
                            SUM(CASE WHEN v.category = 'decorated' THEN 1 ELSE 0 END) AS decorated
                        FROM cookies c LEFT JOIN votes v ON c.id = v.cookie_id
                        GROUP BY c.id ORDER BY c.id
                    """).fetchall()
                    self.respond(200, {"cookies": [dict(row) for row in rows]})
                return
            static_files = {
                "/": "index.html", "/index.html": "index.html",
                "/invite.html": "invite.html", "/invite.png": "invite.png",
                "/admin": "admin.html", "/admin.html": "admin.html",
                "/contest.js": "contest.js", "/admin.js": "admin.js",
                "/contest.css": "contest.css",
            }
            filename = static_files.get(path)
            if re.fullmatch(r"/images/[A-Za-z0-9_-]+\.png", path):
                filename = path[1:]
            if filename and (ROOT / filename).is_file():
                content_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
                self.respond(200, (ROOT / filename).read_bytes(), content_type)
                return
            raise RequestError(404, "Page not found.")

        payload = self.read_json()
        if path == "/api/admin/login":
            self.server.check_login_limit(self.client_address[0])
            password = payload.get("password")
            if not isinstance(password, str) or not secrets.compare_digest(
                    password.encode(), self.server.password.encode()):
                raise RequestError(401, "Incorrect password.")
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessions WHERE expires <= ?", (time.time(),))
            db.execute("INSERT INTO sessions VALUES (?, ?)",
                       (hashlib.sha256(token.encode()).hexdigest(), time.time() + 43200))
            db.commit()
            self.respond(200, {"authenticated": True}, cookie=self.session_cookie(token, 43200))
            return
        if path == "/api/admin/logout":
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (self.session_hash(),))
            db.commit()
            self.respond(200, {"loggedOut": True}, cookie=self.session_cookie("", 0))
            return
        if path == "/api/admin/cookies":
            self.require_admin(db)
            name = payload.get("name")
            if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100:
                raise RequestError(400, "Enter a cookie name of 1 to 100 characters.")
            photo = self.prepare_photo(payload.get("photo"))
            result = db.execute("INSERT INTO cookies (name, photo) VALUES (?, ?)",
                                (name.strip(), photo))
            db.commit()
            self.respond(201, {"id": result.lastrowid, "name": name.strip()})
            return
        if path == "/api/votes":
            voter = payload.get("name")
            if not isinstance(voter, str) or len(voter) > 60:
                raise RequestError(400, "Enter your name (up to 60 characters).")
            # Case and spacing are ignored so "Jane  Doe" and "jane doe" are the same voter.
            voter_key = " ".join(voter.split()).casefold()
            if not voter_key or not any(ch.isalpha() for ch in voter_key):
                raise RequestError(400, "Enter your name to vote.")
            selections = [payload.get("tasting"), payload.get("decorated")]
            if any(type(value) is not int or value <= 0 for value in selections):
                raise RequestError(400, "Choose a cookie for each category.")
            phone_hash = hmac.new(self.server.phone_key, b"name:" + voter_key.encode(),
                                  hashlib.sha256).hexdigest()
            # Lock before validating so concurrent submissions cannot both cast a ballot.
            db.execute("BEGIN IMMEDIATE")
            for value in selections:
                if not db.execute("SELECT 1 FROM cookies WHERE id = ?", (value,)).fetchone():
                    raise RequestError(400, "A selected cookie is unavailable. Refresh the gallery.")
            if db.execute("SELECT 1 FROM votes WHERE phone_hash = ?", (phone_hash,)).fetchone():
                raise RequestError(409, "Someone with this name has already voted. Each name gets one ballot.")
            db.executemany("INSERT INTO votes VALUES (?, ?, ?)",
                           [(phone_hash, "tasting", selections[0]),
                            (phone_hash, "decorated", selections[1])])
            db.commit()
            self.respond(201, {"message": "Your votes are saved. Thank you for judging!"})
            return
        raise RequestError(404, "Endpoint not found.")

    @staticmethod
    def prepare_photo(value):
        if not isinstance(value, str):
            raise RequestError(400, "Choose or take a cookie photo.")
        try:
            raw = base64.b64decode(value, validate=True)
        except (ValueError, binascii.Error) as error:
            raise RequestError(400, "Invalid photo upload.") from error
        if not raw or len(raw) > 8 * 1024 * 1024:
            raise RequestError(413, "Choose a photo smaller than 8 MB.")
        try:
            with Image.open(io.BytesIO(raw)) as image:
                if image.width * image.height > Image.MAX_IMAGE_PIXELS:
                    raise RequestError(400, "Photo dimensions are too large.")
                image = ImageOps.exif_transpose(image)
                image.thumbnail((1600, 1600))
                output = io.BytesIO()
                image.convert("RGB").save(output, "JPEG", quality=85)
                return output.getvalue()
        except (UnidentifiedImageError, OSError, ValueError,
                Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise RequestError(400, "Unable to read this photo. Try a JPEG, PNG, or WebP image.") from error


def main():
    parser = argparse.ArgumentParser(description="Run the Christmas Bake Off website.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    password = os.environ.get("BAKEOFF_ADMIN_PASSWORD", "")
    if not password:
        parser.error("Set BAKEOFF_ADMIN_PASSWORD before starting the server.")
    with BakeOffServer((args.host, args.port), args.data_dir, password,
                       secure_cookie=os.environ.get("BAKEOFF_SECURE_COOKIE") == "1") as server:
        logging.info("Site ready at http://%s:%s", args.host, args.port)
        server.serve_forever()


if __name__ == "__main__":
    main()
