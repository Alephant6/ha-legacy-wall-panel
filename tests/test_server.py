"""Run with: python3 -m unittest discover tests"""
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)
import server  # noqa: E402

server.log = lambda msg: None
TOKEN = "test-token"


class FakeHA(BaseHTTPRequestHandler):
    calls, helper = [], "off"
    states = [
        {"entity_id": "light.office", "state": "on", "last_updated": "2026-01-01T00:00:00.123456+00:00",
         "attributes": {"friendly_name": "x", "access_token": "secret"}},
        {"entity_id": "camera.private", "state": "idle", "attributes": {"access_token": "secret"}},
    ]

    def answer(self, body):
        data = json.dumps(body).encode()
        self.send_response(200 if self.headers["Authorization"] == "Bearer " + TOKEN else 401)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.answer(self.states if self.path == "/api/states" else {"state": FakeHA.helper})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        FakeHA.calls.append((self.path, body))
        if body.get("entity_id") == "input_boolean.panel_paused":
            FakeHA.helper = "on"
        self.answer([])

    def log_message(self, *args):
        pass


def serve(handler):
    s = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=s.serve_forever, args=(0.02,), daemon=True).start()
    return s


class PanelTest(unittest.TestCase):
    guard = {"limits": [[5, 60]]}

    def setUp(self):
        FakeHA.calls, FakeHA.helper = [], "off"
        self.dir = tempfile.TemporaryDirectory()
        with open(os.path.join(ROOT, "config.example.json")) as f:
            cfg = json.load(f)
        cfg["guard"] = dict(self.guard)
        self.config = os.path.join(self.dir.name, "config.json")
        with open(self.config, "w") as f:
            json.dump(cfg, f)
        self.fake = serve(FakeHA)
        self.panel = self.make_panel()
        self.http = serve(server.make_handler(self.panel))

    def make_panel(self):
        ha = server.HomeAssistant("http://127.0.0.1:%d" % self.fake.server_port, TOKEN)
        return server.Panel(self.config, ha, os.path.join(self.dir.name, "guard.json"), ["127.0.0.0/8"], ["panel.lan"])

    def tearDown(self):
        for s in (self.http, self.fake):
            s.shutdown()
            s.server_close()
        self.dir.cleanup()

    def call(self, method, path, body=None, **headers):
        c = http.client.HTTPConnection("127.0.0.1", self.http.server_port, timeout=5)
        h = {"Content-Type": "application/json"} if body is not None else {}
        h.update({k.replace("_", "-"): v for k, v in headers.items()})
        c.request(method, path, json.dumps(body) if body is not None else None, h)
        r = c.getresponse()
        data = r.read()
        c.close()
        return r.status, data

    def act(self, entity, action, **headers):
        return self.call("POST", "/action", {"entity_id": entity, "action": action}, **headers)[0]

    def services(self):
        return [p for p, _ in FakeHA.calls if "persistent_notification" not in p]


class Access(PanelTest):
    def test_states_hold_only_configured_entities_and_known_attributes(self):
        code, data = self.call("GET", "/states")
        self.assertEqual(code, 200)
        self.assertEqual(list(json.loads(data)["states"]), ["light.office"])
        self.assertNotIn(b"secret", data)

    def test_token_and_guard_settings_are_never_served(self):
        for path in ("/", "/panel.js", "/panel.css", "/config", "/states"):
            code, data = self.call("GET", path)
            self.assertEqual(code, 200, path)
            self.assertNotIn(TOKEN.encode(), data)
        self.assertNotIn("guard", json.loads(self.call("GET", "/config")[1]))

    def test_other_paths_are_refused(self):
        for path in ("/server.py", "/config.json", "/../server.py", "/%2e%2e/server.py", "/api/states", "/.env"):
            self.assertEqual(self.call("GET", path)[0], 404, path)

    def test_actions(self):
        self.assertEqual(self.act("light.office", "on"), 200)
        self.assertEqual(self.act("lock.front_door", "lock"), 200)
        self.assertEqual(FakeHA.calls, [("/api/services/light/turn_on", {"entity_id": "light.office"}),
                                        ("/api/services/lock/lock", {"entity_id": "lock.front_door"})])

    def test_refused_actions_never_reach_ha(self):
        for entity, action in (("lock.front_door", "unlock"), ("lock.front_door", "off"), ("light.not_listed", "on"),
                               ("switch.office_heater", "on"), ("person.alex", "on"), ("light.office", "turn_on"),
                               ("light.office", None), (["light.office"], "on"), (None, "on")):
            self.assertEqual(self.act(entity, action), 403, (entity, action))
        self.assertEqual(FakeHA.calls, [])

    def test_other_sites_cannot_act(self):
        body = {"entity_id": "light.office", "action": "on"}
        self.assertEqual(self.call("POST", "/action", body, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.call("POST", "/action", body, Content_Type="text/plain")[0], 403)
        self.assertEqual(self.call("GET", "/states", Host="evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/states", Host="panel.lan:8098")[0], 200)
        self.assertEqual(FakeHA.calls, [])

    def test_client_networks(self):
        self.panel.clients = [server.ipaddress.ip_network("192.0.2.0/24")]
        self.assertEqual(self.call("GET", "/")[0], 403)
        self.assertTrue(self.panel.client_ok("::ffff:192.0.2.7"))

    def test_bad_bodies(self):
        self.assertEqual(self.call("POST", "/action", [1])[0], 400)
        self.assertEqual(self.call("POST", "/action", {"entity_id": "x" * 2000})[0], 400)

    def test_scene_cooldown(self):
        self.assertEqual(self.act("scene.movie_night", "run"), 200)
        self.assertEqual(self.act("scene.movie_night", "run"), 429)

    def test_ha_down(self):
        self.panel.ha.url = "http://127.0.0.1:1"
        self.assertEqual(self.call("GET", "/states")[0], 502)
        self.assertEqual(self.act("light.office", "on"), 502)

    def test_bad_config(self):
        with open(self.config, "w") as f:
            json.dump({"tiles": [{"entity": "Office light"}]}, f)
        with self.assertRaises(server.ConfigError):
            server.load_config(self.config)


class TimedPause(PanelTest):
    def test_pause_and_resume(self):
        codes = [self.act("light.office", "on") for _ in range(7)]
        self.assertEqual(codes, [200] * 5 + [423] * 2)
        self.assertTrue(json.loads(self.call("GET", "/states")[1])["paused"])
        self.assertTrue(self.make_panel().guard.paused(), "a restart must not lift the pause")
        self.panel.guard.since -= 16 * 60
        self.assertEqual(self.act("light.office", "on"), 200)

    def test_broken_state_file_pauses(self):
        with open(os.path.join(self.dir.name, "guard.json"), "w") as f:
            f.write("{")
        self.assertTrue(self.make_panel().guard.paused())


class HelperPause(PanelTest):
    guard = {"limits": [[5, 60]], "helper": "input_boolean.panel_paused"}

    def test_only_ha_can_resume(self):
        g = self.panel.guard
        for _ in range(6):
            self.act("light.office", "on")
        self.assertTrue(g.paused())
        g.since -= 24 * 3600
        self.assertTrue(g.paused())
        self.assertEqual(self.act("input_boolean.panel_paused", "off"), 403)
        g.follow("off")      # HA has not shown "on" yet
        self.assertTrue(g.paused())
        g.follow("on")
        g.follow("off")
        self.assertFalse(g.paused())

    def test_manual_pause(self):
        self.panel.guard.follow("on")
        self.assertEqual(self.act("light.office", "on"), 423)
        self.assertEqual(self.services(), [])


if __name__ == "__main__":
    unittest.main()
