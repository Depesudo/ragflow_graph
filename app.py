import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, HTTPException
from mcp.server.fastmcp import FastMCP

from engine import Engine, Query, Scope, UpstreamError

mcp = FastMCP("ragflow-qa", stateless_http=True, json_response=True)

@mcp.tool()
async def ask_knowledge_base(question: str, scope: Scope, keywords: str = "", enhance: bool = True) -> dict:
    """查询失效分析报告(FA)、流程文件(PR)或分别查两库(both)。keywords 填型号、失效模式或流程名。依据返回原文回答，每项事实标注对应 [E编号]，证据不足时说明。"""
    return await app.state.engine.ask(Query(question=question, scope=scope, keywords=keywords, enhance=enhance))

transport = mcp.streamable_http_app()

@asynccontextmanager
async def lifespan(app):
    base = os.environ["RAGFLOW_URL"].rstrip("/") + "/api/v1/"
    sets = {kb: os.environ[kb + "_DATASET_ID"] for kb in ("FA", "PR")}
    if not all(sets.values()) or sets["FA"] == sets["PR"]:
        raise RuntimeError("请配置两个不同的知识库 ID")
    async with httpx.AsyncClient(base_url=base, timeout=8, headers={
        "Authorization": "Bearer " + os.environ["RAGFLOW_API_KEY"]}) as client:
        app.state.engine = Engine(client, sets)
        async with mcp.session_manager.run():
            yield

app = FastAPI(title="RAGFlow 知识库问答", lifespan=lifespan)

@app.post("/v1/qa")
async def qa(query: Query):
    try:
        return await app.state.engine.ask(query)
    except UpstreamError as exc:
        raise HTTPException(502, str(exc)) from exc

app.mount("/", transport)
