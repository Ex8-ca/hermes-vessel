"""Picking the Local voice must never fall back to OpenAI (no real provider calls)."""
import importlib.util
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

spec = importlib.util.spec_from_file_location("vessel_server_priv", Path(__file__).parents[1] / "plugins/vessel/vessel_server.py")
assert spec is not None and spec.loader is not None
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class LocalPrivacyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.started = []
        setattr(server, "pair_token", lambda: "tok")

        class Broken:
            @staticmethod
            def available():
                raise SyntaxError("broken local engine")

        setattr(server, "_local", lambda: Broken)

        class Phone:
            def __init__(s, ws, voice):
                self.started.append(voice)

            async def run(s):
                pass

        setattr(server, "PhoneSession", Phone)
        self.client = TestClient(TestServer(server.make_app()))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()

    async def test_unavailable_local_refuses_instead_of_openai(self):
        ws = await self.client.ws_connect("/ws?t=tok&voice=local")
        msg = await ws.receive_json(timeout=5)
        self.assertEqual(msg["type"], "error")
        self.assertIn("local voice", msg["message"])
        self.assertEqual(self.started, [])  # no OpenAI session was opened
        await ws.close()

    async def test_other_voices_still_work(self):
        ws = await self.client.ws_connect("/ws?t=tok&voice=marin")
        await ws.receive(timeout=5)
        self.assertEqual(self.started, ["marin"])


class LocalVoiceListTests(unittest.TestCase):
    def setUp(self):
        import json
        import tempfile

        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "local-voices.json").write_text(json.dumps([
            {"id": "uk_p225", "name": "Alice", "accent": "British", "kind": "real", "credit": "VCTK (CC BY 4.0)"},
            {"id": "af_heart", "name": "Heart", "accent": "North American", "kind": "synthetic"},
            {"id": "../evil", "name": "x"}]))
        le_spec = importlib.util.spec_from_file_location("le_list", Path(__file__).parents[1] / "plugins/vessel/local_engine.py")
        assert le_spec is not None and le_spec.loader is not None
        self.le = importlib.util.module_from_spec(le_spec)
        le_spec.loader.exec_module(self.le)
        tmp = self.tmp

        class VS:
            @staticmethod
            def _data_dir():
                return tmp

        self.le._VS = VS
        self.le.available = lambda: True
        setattr(server, "_local", lambda: self.le)

    def test_each_reference_voice_is_its_own_option(self):
        ids = [v["id"] for v in server.voices_offered() if v["id"].startswith("local")]
        self.assertEqual(ids, ["local-uk_p225", "local-af_heart", "local-evil"])  # ids are sanitised
        alice = next(v for v in server.voices_offered() if v["id"] == "local-uk_p225")
        self.assertIn("British", alice["note"])
        self.assertIn("real voice", alice["note"])

    def test_voice_ids(self):
        self.assertEqual(server.normalize_voice("local-af_heart"), "local-af_heart")
        self.assertEqual(server.normalize_voice("local"), "local")       # an older app: the first Local voice
        self.assertIsNone(server.normalize_voice("local-nobody"))       # unknown: refused, never OpenAI


if __name__ == "__main__":
    unittest.main()
