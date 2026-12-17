"""The published notebook client and PC API share the same prompt-voice contract."""
import asyncio
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import httpx
from fastapi import FastAPI, Header, HTTPException

from server.live_voices import LiveVoiceService, create_router


NOTEBOOK = Path(__file__).resolve().parents[1] / "notebook"


@contextmanager
def module_aliases(aliases):
    """Restore only our aliases, without replacing PC packages or sys.path."""
    absent = object()
    previous = {name: sys.modules.get(name, absent) for name in aliases}
    sys.modules.update(aliases)
    try:
        yield
    finally:
        for name, module in previous.items():
            if module is absent:
                sys.modules.pop(name, None)
            else:
                sys.modules[name] = module


def load_notebook_module(relative_path, name):
    spec = importlib.util.spec_from_file_location(name, NOTEBOOK / relative_path)
    module = importlib.util.module_from_spec(spec)
    # Dataclass annotation resolution requires a registered module while loading.
    with module_aliases({name: module}):
        spec.loader.exec_module(module)
    return module


class NotebookPromptVoiceContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_client_preserves_creation_and_deletion_contract(self):
        library = load_notebook_module("pc_test_app/voice_library.py", "_contract_voice_library")
        live = load_notebook_module("src/live_client.py", "_contract_live_client")
        aliases = {"pc_test_app.voice_library": library, "src.live_client": live}
        previous = {name: sys.modules.get(name) for name in aliases}
        with module_aliases(aliases):
            prompt = load_notebook_module("pc_test_app/prompt_voices.py", "_contract_prompt_voices")
        self.assertEqual({name: sys.modules.get(name) for name in aliases}, previous)
        for module in (library, live, prompt):
            self.assertTrue(Path(module.__file__).resolve().is_relative_to(NOTEBOOK))

        requests = []

        def provider(request):
            requests.append(request)
            if request.method == "POST":
                return httpx.Response(200, json={"id": "voice_contract", "type": "prompt",
                                                "object": "audio.voice"})
            return httpx.Response(200, json={"id": "voice_contract", "deleted": True,
                                            "object": "audio.voice.deleted"})

        def authenticate(user_id: str, x_api_key: str | None = Header(default=None)):
            if x_api_key != "synthetic-" + user_id:
                raise HTTPException(401, "Invalid API key.")

        with tempfile.TemporaryDirectory() as directory, patch.dict(
                "os.environ", {"OPENAI_API_KEY": "synthetic-project"}):
            service = LiveVoiceService(directory, transport=httpx.MockTransport(provider))
            app = FastAPI()
            app.include_router(create_router(authenticate, service=service,
                                             authorize_create=lambda user: None))
            client = prompt.PromptVoiceClient(SimpleNamespace(
                memory_server_url="https://test.invalid", memory_user_id="owner",
                memory_api_key="synthetic-owner"), transport=httpx.ASGITransport(app=app))
            body = {"request_id": str(uuid4()), "name": "  계약 검증  ",
                    "prompt": "\n 차분하고 또렷한 한국어 목소리. \n"}
            try:
                self.assertEqual((await client.list())["voices"], [])
                created = await client.create(body)
                self.assertEqual(created["status"], "creating")
                self.assertEqual({key: created[key] for key in body}, body)
                await asyncio.gather(*service._jobs)
                ready = await client.get_request(body["request_id"])
                self.assertEqual(ready["status"], "ready")
                self.assertEqual(await client.create(body), ready)
                self.assertEqual((await client.list())["voices"], [ready])
                self.assertEqual(len(requests), 1)
                wire = json.loads(requests[0].content)
                self.assertEqual((wire["name"], wire["prompt"]), (body["name"], body["prompt"]))
                deleted = await client.delete(ready["voice_id"])
                self.assertEqual(deleted["status"], "deleted")
                self.assertEqual({key: deleted[key] for key in body}, body)
                self.assertEqual(deleted["voice_id"], ready["voice_id"])
                self.assertEqual(await client.delete(ready["voice_id"]), deleted)
                self.assertEqual(await client.get_request(body["request_id"]), deleted)
                self.assertEqual((await client.list())["voices"], [])
                self.assertEqual([request.method for request in requests], ["POST", "DELETE"])
            finally:
                await service.shutdown()


if __name__ == "__main__":
    unittest.main()
