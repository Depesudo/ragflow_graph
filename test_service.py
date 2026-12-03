"""Exercise both public transports against a synthetic RAGFlow HTTP server."""
import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch
from urllib.parse import urlsplit

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client


class Fixture(BaseHTTPRequestHandler):
    def reply(self, data, code=0):
        body = json.dumps(dict(code=code, data=data)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/api/v1/retrieval"
        kb, = body["dataset_ids"]
        assert body["include_knowledge_compilation"] is False
        if body["question"] == "fault":
            return self.reply(None, 500)
        rows = [] if body["question"] == "empty" else [
            dict(id="s1", document_id=kb+"-doc", content="基础证据")]
        self.reply(dict(chunks=rows))

    def do_GET(self):
        path = urlsplit(self.path).path
        source = dict(source_doc_ids=["report"], source_chunk_ids=["s2"])
        if "unavailable" in self.path:
            self.reply(None, 500)
        elif path.endswith("/structure"):
            self.reply(dict(templates=[dict(entities=[source], relations=[])]))
        elif path.endswith("/artifacts"):
            self.reply(dict(pages=[dict(page_type="other", slug="other/flow")]))
        elif path.endswith("/other/flow"):
            self.reply(source)
        elif path.endswith("/report/chunks/s2"):
            self.reply(dict(id="s2", doc_id="report", content_with_weight="补充原文"))
        else:
            self.reply(None, 404)


class Integration(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        # All test traffic stays on loopback, including MCP and the child service.
        cls.enterClassContext(patch.dict(os.environ))
        for name in ("http_proxy", "https_proxy", "all_proxy"):
            os.environ.pop(name, None)
            os.environ.pop(name.upper(), None)

        upstream = ThreadingHTTPServer(("127.0.0.1", 0), Fixture)
        threading.Thread(target=upstream.serve_forever, daemon=True).start()
        cls.addClassCleanup(upstream.server_close)
        cls.addClassCleanup(upstream.shutdown)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        cls.url = f"http://127.0.0.1:{port}"
        env = dict(os.environ, RAGFLOW_URL=f"http://127.0.0.1:{upstream.server_port}",
                   RAGFLOW_API_KEY="fixture", FA_DATASET_ID="fa", PR_DATASET_ID="pr", RERANK_URL="")
        proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app:app", "--port", str(port)],
                                env=env, stdout=subprocess.DEVNULL)
        cls.addClassCleanup(proc.wait, 5)
        cls.addClassCleanup(proc.terminate)
        for _ in range(80):
            try:
                if httpx.get(cls.url+"/openapi.json").status_code == 200:
                    return
            except httpx.ConnectError:
                time.sleep(.1)
        raise RuntimeError("服务启动失败")

    async def test_mcp(self):
        async with streamablehttp_client(self.url+"/mcp") as (r, w, _):
            async with ClientSession(r, w) as session:
                await session.initialize()
                self.assertIn("ask_knowledge_base", [t.name for t in (await session.list_tools()).tools])
                result = await session.call_tool("ask_knowledge_base", {"scope":"both","question":"check"})
                self.assertFalse(result.isError)
                data = json.loads(result.content[0].text)
                self.assertEqual(["chunk","graph","chunk","wiki"], [x["channels"][0] for x in data["citations"]])
                self.assertEqual("E4", data["citations"][-1]["ref"])

    async def test_http(self):
        async with httpx.AsyncClient(base_url=self.url) as client:
            response = await client.post("/v1/qa",json=dict(scope="FA", question="check",keywords="unavailable"))
            self.assertIn("graph", response.json()["notes"][0])
            self.assertEqual(1,len(response.json()["citations"]))
            response = await client.post("/v1/qa",json=dict(scope="PR",question="empty",enhance=False))
            self.assertFalse(response.json()["citations"])
            response = await client.post("/v1/qa",json=dict(scope="both",question="fault"))
            self.assertEqual(502,response.status_code)
