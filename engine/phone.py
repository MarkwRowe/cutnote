"""Opt-in access to Cutnote from a phone or from an AI working in a web browser.

Both stay off until the person turns them on in the desktop app.
- Phone notes listen on the home network. A phone joins by scanning a code that works once.
- The AI page listens on this computer only. An AI that uses the person's browser opens a
  link that works for 30 minutes.
Joining sets a cookie for that browser only. Only private network addresses get an answer,
and only the routes below exist: clips, playback, notes, requests, creator styles, uploads,
the AI pages, and sending the review round to the editor. Nothing here edits or renders video.
"""

import ipaddress
import logging
import secrets
import socket
import threading
import time

from flask import Flask, abort, jsonify, make_response, redirect, request, send_from_directory
from werkzeug.exceptions import HTTPException
from werkzeug.serving import make_server

from . import agent, brain, qr

PORT = 8765
AGENT_PORT = 8766
SESSION_LIFE = 12 * 3600
MAX_SESSIONS = 6
FILES = {"phone.html", "phone.js", "phone.css", "icons.svg", "peach.png", "DM.woff2", "Manrope.ttf"}
NOTE_FIELDS = ("id", "a", "b", "frame", "rect", "tag", "text", "done")


def lan_address():
    """This computer's address on the home network, or None."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # Picks the outgoing interface. No packet is sent.
            ip = s.getsockname()[0]
        except OSError:
            return None
    address = ipaddress.ip_address(ip)
    if address.is_private and not (address.is_loopback or address.is_link_local):
        return ip
    return None


def private(address):
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    return ip.is_private or ip.is_loopback


class Changes:
    """Counts changes made from a phone or an AI, so the desktop knows when to refresh."""

    def __init__(self):
        self.value = 0
        self.lock = threading.Lock()

    def bump(self):
        with self.lock:
            self.value += 1


class Phone:
    """One access server. mode is "phone" (home network) or "agent" (this computer only)."""

    def __init__(self, studio, changes=None, mode="phone"):
        self.studio = studio
        self.mode = mode
        self.changes = changes or Changes()
        self.server = None
        self.address = None
        self.code = None  # (code, expires, failures)
        self.sessions = {}  # cookie -> dict(expires, made, form)
        self.guard = threading.Lock()
        self.cookie_name = "cutnote_" + mode
        self.app = self._routes()

    @property
    def revision(self):
        return self.changes.value

    @property
    def code_life(self):
        return 1800 if self.mode == "agent" else 600

    # Desktop side.

    def state(self):
        with self.guard:
            self._expire()
            on = self.server is not None
            data = dict(on=on, phones=len(self.sessions), revision=self.revision)
            if on:
                if not self.code or self.code[1] < time.time():
                    self._new_code()
                if self.mode == "agent":
                    link = self.url + "/start?code=" + self.code[0]
                    data.update(url=self.url, link=link)
                else:
                    data.update(url=self.url, qr=qr.svg(self.url + "/#" + self.code[0]))
                data["expires"] = int(self.code[1] - time.time())
            return data

    @property
    def url(self):
        return f"http://{self.address}:{self.server.server_port}"

    def start(self, address=None, port=None):
        with self.guard:
            if self.server is None:
                if self.mode == "agent":
                    address, port = address or "127.0.0.1", AGENT_PORT if port is None else port
                else:
                    address, port = address or lan_address(), PORT if port is None else port
                if not address:
                    raise ValueError(
                        "Connect this computer to your home or office Wi-Fi first. "
                        "Phone access only works on a private network."
                    )
                try:
                    server = make_server(address, port, self.app, threaded=True)
                except OSError:
                    server = make_server(address, 0, self.app, threaded=True)
                self.server, self.address = server, address
                threading.Thread(target=server.serve_forever, daemon=True).start()
        return self.state()

    def stop(self):
        with self.guard:
            server, self.server = self.server, None
            self.sessions.clear()
            self.code = None
        if server:
            server.shutdown()
            server.server_close()
        return self.state()

    def renew(self):
        with self.guard:
            self._new_code()
        return self.state()

    def _new_code(self):
        self.code = (secrets.token_urlsafe(18), time.time() + self.code_life, 0)

    def _expire(self):
        now = time.time()
        for key in [k for k, s in self.sessions.items() if s["expires"] < now]:
            del self.sessions[key]

    def changed(self):
        self.changes.bump()

    # Shared by the phone page and the AI pages.

    def join(self, code):
        """Check a pairing code. Returns a new session cookie value, or None."""
        with self.guard:
            self._expire()
            if not self.code or self.code[1] < time.time() or len(self.sessions) >= MAX_SESSIONS:
                return None
            if not secrets.compare_digest(code.encode(), self.code[0].encode()):
                value, expires, failures = self.code
                self.code = (value, expires, failures + 1) if failures < 20 else None
                return None
            token = secrets.token_urlsafe(32)
            self.sessions[token] = dict(expires=time.time() + SESSION_LIFE, made=set(),
                                        form=secrets.token_urlsafe(18))
            if self.mode == "phone":
                self._new_code()  # Each phone code joins one phone.
        self.changed()
        return token

    def cookie(self, response, token):
        response.set_cookie(self.cookie_name, token, max_age=SESSION_LIFE, httponly=True,
                            samesite="Strict", path="/")

    def _session(self):
        with self.guard:
            self._expire()
            return self.sessions.get(request.cookies.get(self.cookie_name, ""))

    def form_token(self):
        return self._session()["form"]

    def add_notes(self, id, steps):
        """Save notes from accepted steps, as the desktop's accept route does."""
        studio, session = self.studio, self._session()
        with studio.lock:
            p = studio.locate(id) / "clip.json"
            doc = studio.get(p)
            result = brain.apply(doc, steps)
            doc["version"] += 1
            studio.put(p, doc)
            session["made"].update(result["ids"])
            refresh(studio)
        self.changed()
        return dict(result, clip=doc)

    def _clip(self, doc, made=()):
        return dict(
            id=doc["id"], title=doc["title"], frames=doc["frames"], aspect=doc.get("aspect", "9:16"),
            layout=doc.get("layout", "fill"), pan=doc.get("pan", 50), version=doc["version"],
            notes=[{k: n.get(k) for k in NOTE_FIELDS} | dict(mine=n["id"] in made) for n in doc["notes"]],
        )

    def _routes(self):
        studio, phone = self.studio, self
        app = Flask(__name__, static_folder=None)

        @app.before_request
        def check():
            if not private(request.remote_addr):
                abort(403)
            if phone.server is None or request.host != f"{phone.address}:{phone.server.server_port}":
                abort(403)
            origin = request.headers.get("Origin")
            if origin is not None and origin != phone.url:
                abort(403)
            if request.endpoint != "upload":
                request.max_content_length = 1024 * 1024
            public = request.endpoint in ("page", "asset", "pair", "agent_start")
            session = None if public else phone._session()
            if not public and not session:
                abort(401)
            if request.method == "POST" and request.headers.get("X-Cutnote") != "phone":
                # Plain forms on the AI pages carry a token instead of the header.
                sent = request.form.get("token", "") if request.mimetype == "application/x-www-form-urlencoded" else ""
                if not (session and sent and secrets.compare_digest(sent.encode(), session["form"].encode())):
                    abort(403)
            studio.last_visit = time.monotonic()

        @app.after_request
        def headers(r):
            r.headers.update({
                "X-Frame-Options": "DENY",
                "Cache-Control": "no-store",
                "Referrer-Policy": "same-origin",  # Keeps the real Origin on form posts.
                "X-Content-Type-Options": "nosniff",
                "Cross-Origin-Resource-Policy": "same-origin",
                "Permissions-Policy": "camera=(),microphone=(),geolocation=(),payment=(),usb=()",
                "Content-Security-Policy": (
                    "default-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; "
                    "img-src 'self' data: blob:; frame-ancestors 'none'; object-src 'none'; "
                    "base-uri 'none'; form-action 'self'"
                ),
            })
            return r

        @app.errorhandler(Exception)
        def failed(e):
            if isinstance(e, HTTPException):
                if e.response is not None:
                    return e.response
                if phone.mode == "agent":
                    messages = {401: "Open the link from Cutnote first.",
                                403: "Cutnote refused this. Open the link from Cutnote again, then try once more."}
                    body = f"<h1>{messages.get(e.code, e.description)}</h1><p><a href=\"/agent\">Back to the videos</a></p>"
                    return make_response(agent.PAGE.format(title="Not allowed", body=body), e.code)
                messages = {401: "Scan the code on your computer again to reconnect.",
                            403: "This page only works on the same Wi-Fi as your computer."}
                return jsonify(error=messages.get(e.code, e.description)), e.code
            if isinstance(e, ValueError):
                return jsonify(error=str(e)), 400
            logging.exception("Access request failed")
            return jsonify(error="Request failed."), 400

        @app.get("/")
        def page():
            if phone.mode == "agent":
                return redirect("/agent", 303)
            return send_from_directory(studio.APP / "ui", "phone.html")

        @app.get("/ui/<name>")
        def asset(name):
            if name not in FILES:
                abort(404)
            return send_from_directory(studio.APP / "ui", name)

        @app.post("/pair")
        def pair():
            token = phone.join(str((request.json or {}).get("code") or ""))
            if not token:
                return jsonify(error="That code didn’t work. Scan the code on your computer again."), 403
            r = make_response({"ok": True})
            phone.cookie(r, token)
            return r

        @app.get("/api/library")
        def library():
            made = phone._session()["made"]
            with studio.lock:
                return dict(clips=[phone._clip(d, made) for d in studio.docs()][::-1])

        @app.get("/media/<id>/<kind>")
        def media(id, kind):
            if kind not in ("movie", "poster"):
                abort(404)
            return studio.media(id, kind)

        @app.get("/api/styles")
        def style_list():
            return studio.style_list()

        @app.post("/api/import")
        def upload():
            result = studio.upload()
            phone.changed()
            return result

        @app.get("/api/job/<key>")
        def job(key):
            j = studio.jobs.get(key) or abort(404)
            if j["status"] != "busy":
                phone.changed()
            return dict(status=j["status"], progress=j["progress"], error=j.get("error"))

        @app.post("/api/note/<id>")
        def note(id):
            data = request.json or {}
            note = {k: data.get(k) for k in ("a", "b", "rect", "text", "tag")}
            result = phone.add_notes(id, [dict(notes=[note])])
            return dict(clip=phone._clip(result["clip"], phone._session()["made"]))

        @app.post("/api/remove/<id>/<note>")
        def remove(id, note):
            session = phone._session()
            if note not in session["made"]:
                return jsonify(error="You can remove notes you added from this phone."), 403
            with studio.lock:
                p = studio.locate(id) / "clip.json"
                doc = studio.get(p)
                doc["notes"] = [n for n in doc["notes"] if n["id"] != note]
                doc["version"] += 1
                studio.put(p, doc)
                session["made"].discard(note)
                refresh(studio)
            phone.changed()
            return dict(clip=phone._clip(doc, session["made"]))

        @app.post("/api/plan/<id>")
        def plan(id):
            return studio.make_plan(id)

        @app.post("/api/answer/<id>")
        def answer(id):
            return studio.read_reply(id)

        @app.post("/api/accept/<id>")
        def accept(id):
            session = phone._session()
            result = studio.accept_notes(id)
            if isinstance(result, tuple):
                return result
            session["made"].update(result["ids"])
            phone.changed()
            return dict(added=result["added"], clip=phone._clip(result["clip"], session["made"]))

        @app.post("/api/round")
        def send_round():
            studio.round_notes()
            return {"ok": True}

        agent.register(app, phone)
        return app


def refresh(studio):
    try:
        studio.snapshot()
    except Exception:
        logging.exception("Review refresh failed after a note from a phone or AI")
