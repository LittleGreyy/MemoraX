"""一键演示启动脚本：真实模式优先 / 离线模拟兜底（主办方要求核心链路基于 MemoraX）。"""

import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts import open_demo


class PreferLiveTest(unittest.TestCase):
    def test_default_live_when_key_available(self):
        self.assertTrue(open_demo.prefer_live(force_offline=False, key_available=True))

    def test_force_offline_wins_even_with_key(self):
        self.assertFalse(open_demo.prefer_live(force_offline=True, key_available=True))

    def test_no_key_falls_back_to_offline(self):
        self.assertFalse(open_demo.prefer_live(force_offline=False, key_available=False))

    def test_has_real_key_is_bool(self):
        self.assertIsInstance(open_demo.has_real_key(), bool)


class PickPortTest(unittest.TestCase):
    def test_reuses_only_same_mode(self):
        table = {8765: "offline", 8766: "live"}
        with mock.patch.object(open_demo, "health", lambda p: table.get(p)), \
             mock.patch.object(open_demo, "port_busy", lambda p: p in table):
            self.assertEqual(open_demo.pick_port(8765, "live"), (8766, True))
            self.assertEqual(open_demo.pick_port(8765, "offline"), (8765, True))

    def test_skips_other_mode_to_free_port(self):
        with mock.patch.object(open_demo, "health", lambda p: "live" if p == 8765 else None), \
             mock.patch.object(open_demo, "port_busy", lambda p: p == 8765):
            self.assertEqual(open_demo.pick_port(8765, "offline"), (8766, False))
        with mock.patch.object(open_demo, "health", lambda p: "offline" if p == 8765 else None), \
             mock.patch.object(open_demo, "port_busy", lambda p: p == 8765):
            self.assertEqual(open_demo.pick_port(8765, "live"), (8766, False))

    def test_no_mode_reuses_or_busy_skips(self):
        with mock.patch.object(open_demo, "health", lambda p: None), \
             mock.patch.object(open_demo, "port_busy", lambda p: False):
            self.assertEqual(open_demo.pick_port(8800, "live"), (8800, False))


class StartServerTest(unittest.TestCase):
    def setUp(self):
        fd, self.log_path = tempfile.mkstemp(suffix=".log")
        os.close(fd)
        self.addCleanup(lambda: os.path.exists(self.log_path) and os.remove(self.log_path))

    def _start(self, live):
        captured = {}

        def fake_popen(cmd, **kw):
            captured["cmd"] = list(cmd)
            captured["cwd"] = kw.get("cwd")
            return object()

        with mock.patch.object(open_demo, "LOG", self.log_path), \
             mock.patch.object(open_demo.subprocess, "Popen", fake_popen):
            open_demo.start_server(8791, live=live)
        return captured["cmd"]

    def test_live_flag(self):
        cmd = self._start(True)
        self.assertIn("--live", cmd)
        self.assertNotIn("--offline", cmd)
        self.assertEqual(cmd[-2:], ["--port", "8791"])

    def test_offline_flag(self):
        cmd = self._start(False)
        self.assertIn("--offline", cmd)
        self.assertNotIn("--live", cmd)
        self.assertEqual(cmd[-2:], ["--port", "8791"])

    def test_token_passed_to_child_env_not_cmdline(self):
        captured = {}

        def fake_popen(cmd, **kw):
            captured["cmd"] = list(cmd)
            captured["kwargs"] = kw
            return object()

        with mock.patch.object(open_demo, "LOG", self.log_path), \
             mock.patch.object(open_demo.subprocess, "Popen", fake_popen):
            open_demo.start_server(8791, live=True, token="tok-open-demo")
        env = captured["kwargs"].get("env") or {}
        self.assertEqual(env.get("MEMORAX_API_TOKEN"), "tok-open-demo")
        # 令牌不能进命令行（进程列表可见）
        self.assertNotIn("tok-open-demo", " ".join(captured["cmd"]))


class ApiTokenClientTest(unittest.TestCase):
    """open_demo 自己起完服务后读状态 / 重置要带同一个令牌。"""

    def _capture(self, fn):
        seen = {}

        class Resp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return b'{"ok": true}'

        def fake_urlopen(req, timeout=None):
            seen["req"] = req
            return Resp()

        with mock.patch.object(open_demo.urllib.request, "urlopen", fake_urlopen):
            fn()
        return seen["req"]

    def test_get_and_post_send_token_header(self):
        req = self._capture(lambda: open_demo.get_json(
            "http://127.0.0.1:8765/api/state", token="tok-1"))
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers.get("x-memorax-token"), "tok-1")
        self.assertEqual(req.get_method(), "GET")

        req = self._capture(lambda: open_demo.post_json(
            "http://127.0.0.1:8765/api/demo/reset", {}, token="tok-2"))
        headers = {k.lower(): v for k, v in req.header_items()}
        self.assertEqual(headers.get("x-memorax-token"), "tok-2")
        self.assertEqual(req.get_method(), "POST")


if __name__ == "__main__":
    unittest.main()
