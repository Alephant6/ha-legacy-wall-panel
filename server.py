#!/usr/bin/env python3
"""Small LAN server that puts a Home Assistant panel on tablets too old for the HA frontend.

It serves a static ES5 page and stands between the tablet and Home Assistant:

- The HA token stays here. The page never receives it.
- The config file is the allowlist. The tablet can read and control only the entities named in it,
  and gets only the attributes the page needs.
- Actions are fixed (on, off, lock, run). There is no unlock and no way to call another service.
- Too many actions in a short time pause all controls (see "guard" in the README).

Standard library only.
"""
import ipaddress
import json
import os
import re
import signal
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
ENTITY = re.compile(r"^[a-z_]+\.[a-z0-9_]+$")
MAX_BODY = 1024
FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/panel.css": ("panel.css", "text/css; charset=utf-8"),
    "/panel.js": ("panel.js", "application/javascript; charset=utf-8"),
}
# domain -> action -> HA service. Anything not listed here cannot be called.
SERVICES = {
    "light": {"on": "turn_on", "off": "turn_off"},
    "switch": {"on": "turn_on", "off": "turn_off"},
    "fan": {"on": "turn_on", "off": "turn_off"},
    "input_boolean": {"on": "turn_on", "off": "turn_off"},
    "media_player": {"on": "turn_on", "off": "turn_off"},
    "climate": {"on": "turn_on", "off": "turn_off"},
    "lock": {"lock": "lock"},
    "script": {"run": "turn_on"},
    "scene": {"run": "turn_on"},
}
# Other attributes (camera tokens, coordinates and so on) never leave this server.
ATTRIBUTES = ("unit_of_measurement", "temperature", "current_temperature", "humidity",
              "temperature_unit", "wind_speed", "wind_speed_unit")


def log(msg):
    print(time.strftime("%Y-%m-%d %H:%M:%S ") + msg, flush=True)


class ConfigError(Exception):
    pass


def load_config(path):
    """Read the config file and work out which entities may be read and which may be controlled."""
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)
    read, control = set(), set()

    def add(entity, where, controls=False):
        if not isinstance(entity, str) or not ENTITY.match(entity):
            raise ConfigError("%s: %r is not an entity id" % (where, entity))
        read.add(entity)
        if controls and entity.split(".")[0] in SERVICES:
            control.add(entity)

    def add_tile(tile, where):
        add(tile.get("entity"), where, not tile.get("read_only"))

    add("sun.sun", "sun")
    if cfg.get("weather"):
        add(cfg["weather"], "weather")
    for i, p in enumerate(cfg.get("people", [])):
        add(p.get("entity"), "people[%d]" % i)
    if cfg.get("lock"):
        add_tile(cfg["lock"], "lock")
    for i, t in enumerate(cfg.get("tiles", [])):
        add_tile(t, "tiles[%d]" % i)
    for i, room in enumerate(cfg.get("rooms", [])):
        for key in ("temperature", "humidity", "presence"):
            if room.get(key):
                add(room[key], "rooms[%d].%s" % (i, key))
        for j, t in enumerate(room.get("tiles", [])):
            add_tile(t, "rooms[%d].tiles[%d]" % (i, j))
    helper = cfg.get("guard", {}).get("helper")
    if helper:
        add(helper, "guard.helper")
        if not helper.startswith("input_boolean."):
            raise ConfigError("guard.helper must be an input_boolean")
        # The panel must never be able to lift its own pause.
        control.discard(helper)
    return cfg, read, control


class HomeAssistant:
    def __init__(self, url, token, timeout=8):
        self.url, self.token, self.timeout = url.rstrip("/"), token, timeout

    def request(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Authorization", "Bearer " + self.token)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return r.status, json.loads(r.read() or b"null")
        except urllib.error.HTTPError as e:
            return e.code, None
        except (OSError, ValueError):
            return 502, None


class Guard:
    """Pauses all actions after too many of them, for example a stuck touch screen or a child."""

    def __init__(self, cfg, ha, state_file):
        self.ha, self.state_file = ha, state_file
        self.helper = cfg.get("helper")
        self.pause = float(cfg.get("pause_minutes", 15)) * 60
        self.limits = [(int(n), float(s)) for n, s in cfg.get("limits", [[20, 60], [100, 600]])]
        self.lock = threading.Lock()
        self.recent = deque()
        self.latched, self.since, self.seen_on = False, 0, False
        self._load()

    def _load(self):
        try:
            with open(self.state_file) as f:
                d = json.load(f)
            self.latched, self.since, self.seen_on = bool(d["latched"]), float(d["since"]), bool(d["seen_on"])
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError) as e:
            log("guard state unreadable, pausing: %s" % e)
            self.latched, self.since, self.seen_on = True, time.time(), False

    def _save(self):
        try:
            tmp = self.state_file + ".tmp"
            with open(tmp, "w") as f:
                json.dump({"latched": self.latched, "since": self.since, "seen_on": self.seen_on}, f)
            os.replace(tmp, self.state_file)
        except OSError as e:
            log("guard state not saved: %s" % e)

    def _set(self, latched, seen_on=False):
        self.latched, self.since, self.seen_on = latched, time.time(), seen_on
        self.recent.clear()
        self._save()

    def paused(self):
        with self.lock:
            return self._paused()

    def _paused(self):
        # Without a helper in HA the pause ends by itself.
        if self.latched and not self.helper and time.time() - self.since >= self.pause:
            log("guard: pause over")
            self._set(False)
        return self.latched

    def allow(self):
        """Count one action. False means paused."""
        with self.lock:
            if self._paused():
                return False
            now = time.time()
            self.recent.append(now)
            while self.recent and self.recent[0] < now - max(s for _, s in self.limits):
                self.recent.popleft()
            for count, secs in self.limits:
                if sum(1 for t in self.recent if t >= now - secs) > count:
                    log("guard: more than %d actions in %d s, pausing" % (count, secs))
                    self._set(True)
                    threading.Thread(target=self._alert, daemon=True).start()
                    return False
            return True

    def _switch_helper_on(self):
        self.ha.request("POST", "/api/services/input_boolean/turn_on", {"entity_id": self.helper})

    def _alert(self):
        how = "Turn off %s to resume." % self.helper if self.helper else "It resumes in %d minutes." % (self.pause / 60)
        if self.helper:
            self._switch_helper_on()
        self.ha.request("POST", "/api/services/persistent_notification/create", {
            "title": "Wall panel paused", "notification_id": "legacy_panel_guard",
            "message": "The wall panel sent too many actions in a short time, so its controls are paused. " + how})

    def follow(self, state):
        """Follow the helper in HA: on = paused, off after it was on = resume."""
        with self.lock:
            if state == "on":
                if not self.latched:
                    log("guard: paused from HA")
                    self._set(True, True)
                elif not self.seen_on:
                    self.seen_on = True
                    self._save()
            elif state == "off" and self.latched:
                if self.seen_on:
                    log("guard: resumed from HA")
                    self._set(False)
                else:
                    # Paused, but HA has not shown the helper on yet: the first call failed or is slow.
                    threading.Thread(target=self._switch_helper_on, daemon=True).start()

    def poll(self, seconds=10):
        while True:
            code, body = self.ha.request("GET", "/api/states/" + self.helper)
            if code == 200 and isinstance(body, dict):
                self.follow(body.get("state"))
            elif code == 404 and self.latched:
                log("guard: %s does not exist in HA, staying paused" % self.helper)
            time.sleep(seconds)


class Panel:
    def __init__(self, config_path, ha, state_file, clients, hosts=()):
        self.cfg, self.read, self.control = load_config(config_path)
        self.ha = ha
        self.guard = Guard(self.cfg.get("guard", {}), ha, state_file)
        self.clients = [ipaddress.ip_network(c.strip()) for c in clients if c.strip()]
        self.hosts = set(h.strip().lower() for h in hosts if h.strip())
        self.cooldown = float(self.cfg.get("guard", {}).get("run_cooldown_seconds", 10))
        self.last_run = {}
        self.lock = threading.Lock()
        self.cache, self.cached_at = None, 0
        self.missing = None

    def client_ok(self, ip):
        addr = ipaddress.ip_address(ip.split("%")[0])
        addr = getattr(addr, "ipv4_mapped", None) or addr
        return any(addr in n for n in self.clients if n.version == addr.version)

    def host_ok(self, host):
        """Only IP addresses, .local names and listed names, so a web page cannot reach us by DNS rebinding."""
        name = (urlsplit("//" + (host or "")).hostname or "").lower()
        if name == "localhost" or name.endswith(".local") or name in self.hosts:
            return True
        try:
            ipaddress.ip_address(name)
            return True
        except ValueError:
            return False

    def states(self):
        """Current state of the configured entities. Cached briefly so more tablets do not mean more load."""
        with self.lock:
            if self.cache is not None and time.time() - self.cached_at < 2:
                return 200, self.cache
            code, body = self.ha.request("GET", "/api/states")
            if code != 200 or not isinstance(body, list):
                return (502 if code == 200 else code), None
            out = {}
            for s in body:
                if s.get("entity_id") in self.read:
                    a = s.get("attributes") or {}
                    out[s["entity_id"]] = {
                        "state": s.get("state"),
                        "seen": s.get("last_reported") or s.get("last_updated"),
                        "attributes": {k: a[k] for k in ATTRIBUTES if k in a},
                    }
            missing = sorted(self.read - set(out))
            if missing != self.missing:
                self.missing = missing
                if missing:
                    log("not in Home Assistant (check the config): " + ", ".join(missing))
            self.cache, self.cached_at = out, time.time()
            return 200, out

    def act(self, body):
        """Run one action. Returns an HTTP status code."""
        entity, action = body.get("entity_id"), body.get("action")
        if not isinstance(entity, str) or not isinstance(action, str) or entity not in self.control:
            return 403
        domain = entity.split(".")[0]
        service = SERVICES[domain].get(action)
        if not service:
            return 403
        if action == "run":
            with self.lock:
                if time.time() - self.last_run.get(entity, 0) < self.cooldown:
                    return 429
        if not self.guard.allow():
            return 423
        code, _ = self.ha.request("POST", "/api/services/%s/%s" % (domain, service), {"entity_id": entity})
        with self.lock:
            self.cached_at = 0
            if action == "run" and code < 300:
                self.last_run[entity] = time.time()
        log("%s %s -> %d" % (entity, action, code))
        return code


def make_handler(panel):
    class Handler(BaseHTTPRequestHandler):
        server_version = "legacy-panel"
        sys_version = ""
        timeout = 15

        def reply(self, code, data=b"", kind="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-cache")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(data)

        def allowed(self):
            if panel.client_ok(self.client_address[0]) and panel.host_ok(self.headers.get("Host")):
                return True
            self.reply(403, {"message": "not allowed"})
            return False

        def do_GET(self):
            if not self.allowed():
                return
            path = urlsplit(self.path).path
            if path in FILES:
                name, kind = FILES[path]
                with open(os.path.join(HERE, "www", name), "rb") as f:
                    return self.reply(200, f.read(), kind)
            if path == "/config":
                return self.reply(200, {k: v for k, v in panel.cfg.items() if k != "guard"})
            if path == "/states":
                code, states = panel.states()
                if code != 200:
                    return self.reply(502, {"message": "Home Assistant answered %d" % code})
                return self.reply(200, {"paused": panel.guard.paused(), "states": states})
            self.reply(404, {"message": "not found"})

        def do_POST(self):
            if not self.allowed():
                return
            origin = self.headers.get("Origin")
            # A page from another site cannot send this content type without a CORS preflight, which we never answer.
            if self.headers.get_content_type() != "application/json" or (
                    origin and urlsplit(origin).netloc != self.headers.get("Host")):
                return self.reply(403, {"message": "not allowed"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n)) if 0 < n <= MAX_BODY else None
            except ValueError:
                body = None
            if not isinstance(body, dict):
                return self.reply(400, {"message": "bad request"})
            if urlsplit(self.path).path != "/action":
                return self.reply(404, {"message": "not found"})
            code = panel.act(body)
            self.reply(code if code in (200, 403, 423, 429) else 502, {"code": code})

        def log_message(self, fmt, *args):
            pass

    return Handler


def main():
    # As the container's first process, Python ignores SIGTERM unless it is handled, and "docker stop" would wait and then kill it.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    token, url = os.environ.get("HA_TOKEN", ""), os.environ.get("HA_URL", "")
    if not token or not url:
        raise SystemExit("Set HA_URL and HA_TOKEN")
    clients = os.environ.get("ALLOW_CLIENTS", "127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,::1/128,fc00::/7,fe80::/10")
    port = int(os.environ.get("PORT", "8098"))
    try:
        panel = Panel(os.environ.get("CONFIG", os.path.join(HERE, "config.json")), HomeAssistant(url, token),
                      os.environ.get("STATE_FILE", "/data/guard.json"), clients.split(","),
                      os.environ.get("ALLOW_HOSTS", "").split(","))
    except (OSError, ValueError, ConfigError) as e:
        raise SystemExit("config: %s" % e)
    if panel.guard.helper:
        threading.Thread(target=panel.guard.poll, daemon=True).start()
    log("panel on :%d, %d entities, %d of them controllable" % (port, len(panel.read), len(panel.control)))
    ThreadingHTTPServer(("0.0.0.0", port), make_handler(panel)).serve_forever()


if __name__ == "__main__":
    main()
