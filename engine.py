"""Shared retrieval and citation pipeline for HTTP and MCP."""
import asyncio
import os
from urllib.parse import quote

import httpx
from pydantic import BaseModel, StringConstraints
from typing import Annotated, Literal

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
Scope = Literal["FA", "PR", "both"]
class Query(BaseModel):
    question: Text
    scope: Scope
    keywords: Annotated[str, StringConstraints(max_length=150)] = ""
    enhance: bool = True


class UpstreamError(Exception):
    pass


def segment(value):
    if not isinstance(value, str) or not value or value in (".", ".."):
        raise ValueError("无效的路径标识")
    return quote(value, safe="")


def evidence(row, kb, channel):
    if row.get("available_int", 1) in (0, "0") or row.get("available") is False:
        return None
    chunk = row.get("id") or row.get("chunk_id")
    doc = row.get("document_id") or row.get("doc_id")
    body = row.get("content") or row.get("content_with_weight")
    if not all(isinstance(v, str) and v.strip() for v in (chunk, doc, body)):
        return None
    return dict(kb=kb, chunk_id=chunk, doc_id=doc, text=body.strip(),
                document=row.get("document_keyword") or row.get("docnm_kwd") or doc,
                positions=row.get("positions", []), channels=[channel])


class Engine:
    def __init__(self, http, datasets):
        self.http = http
        self.datasets = datasets

    async def data(self, method, path, **kwargs):
        try:
            response = await self.http.request(method, path, **kwargs)
            response.raise_for_status()
            envelope = response.json()
            if envelope["code"] != 0:
                raise UpstreamError("RAGFlow 返回业务错误")
            return envelope["data"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise UpstreamError("RAGFlow 请求失败或响应格式异常") from exc

    async def artifacts(self, kb, base, key):
        if kb == "FA":
            graph = await self.data("GET", base + "/structure",
                                    params={"kind": "graph", "keywords": key})
            return [node for template in graph["templates"]
                    for group in ("entities", "relations") for node in template.get(group, [])]
        listing = await self.data("GET", base, params={"keywords": key, "page": 1, "page_size": 5})
        pages = listing if isinstance(listing, list) else listing.get("pages", listing.get("artifacts"))
        records = []
        for page in pages[:5]:
            kind = page["page_type"]
            slug = page["slug"].removeprefix(kind + "/")
            path = "/".join(segment(part) for part in slug.split("/"))
            detail = await self.data("GET", f"{base}/{segment(kind)}/{path}")
            records.append(detail.get("page", detail))
        return records

    async def pipeline(self, kb, q):
        dataset = self.datasets[kb]
        root = "datasets/" + segment(dataset)
        request = dict(question=q.question, dataset_ids=[dataset], page_size=30,
                       vector_similarity_weight=0.3 if kb == "FA" else 0.5,
                       similarity_threshold=0.2, include_knowledge_compilation=False)
        baseline = await self.data("POST", "retrieval", json=request)
        pool = {}
        for row in baseline["chunks"]:
            item = evidence(row, kb, "chunk")
            if item:
                pool[(item["doc_id"], item["chunk_id"])] = item
        order = list(pool)
        additions = []
        notes = []
        if q.enhance:
            channel = "graph" if kb == "FA" else "wiki"
            try:
                async with asyncio.timeout(10):
                    records = await self.artifacts(kb, root + "/artifacts", q.keywords or q.question)
                    attempts = set()
                    for record in records:
                        chunks = record.get("source_chunk_ids") or []
                        docs = record.get("source_doc_ids") or []
                        if not isinstance(chunks, list) or not isinstance(docs, list):
                            continue
                        for chunk in chunks:
                            matches = [pair for pair in pool if pair[1] == chunk and
                                       (not docs or pair[0] in docs)]
                            for pair in matches:
                                if channel not in pool[pair]["channels"]:
                                    pool[pair]["channels"].append(channel)
                            if matches:
                                continue
                            for doc in docs:
                                pair = (doc, chunk)
                                if pair in attempts or len(attempts) >= 24:
                                    continue
                                attempts.add(pair)
                                try:
                                    row = await self.data("GET", f"{root}/documents/{segment(doc)}/chunks/{segment(chunk)}")
                                except UpstreamError:
                                    continue
                                item = evidence(row, kb, channel)
                                if item and (item["doc_id"], item["chunk_id"]) == pair:
                                    pool[pair] = item
                                    additions.append(pair)
                                    break
                    if not any(channel in item["channels"] for item in pool.values()):
                        notes.append(f"{channel} 未取得可核验原文")
            except (TimeoutError, UpstreamError, KeyError, TypeError, ValueError, AttributeError):
                notes.append(f"{channel} 通道不可用，已使用原文检索")
        # Keep baseline leaders while reserving places for recovered source chunks.
        ranking = order[:6] + additions + order[6:]
        url = os.getenv("RERANK_URL")
        if url and ranking:
            try:
                headers = {}
                if token := os.getenv("RERANK_KEY"):
                    headers["Authorization"] = "Bearer " + token
                async with httpx.AsyncClient(timeout=15) as client:
                    result = await client.post(url, headers=headers, json={
                        "model": os.environ["RERANK_MODEL"], "query": q.question,
                        "documents": [pool[k]["text"] for k in ranking], "top_n": min(10, len(ranking))})
                    result.raise_for_status()
                    indices = [entry["index"] for entry in result.json()["results"]]
                    if len(set(indices)) != min(10, len(ranking)) or any(type(i) != int or not 0 <= i < len(ranking) for i in indices):
                        raise ValueError("无效排序")
                    ranking = [ranking[i] for i in dict.fromkeys(indices)]
            except (httpx.HTTPError, KeyError, ValueError, TypeError):
                notes.append("外部重排不可用，已使用候选顺序")
        return [pool[k] for k in ranking[:10]], notes

    async def ask(self, query):
        scopes = ("FA", "PR") if query.scope == "both" else (query.scope,)
        citations, notes = [], []
        results = await asyncio.gather(*(self.pipeline(kb, query) for kb in scopes), return_exceptions=True)
        for kb, result in zip(scopes, results):
            if isinstance(result, (UpstreamError, KeyError, TypeError, AttributeError)):
                if len(scopes) == 1:
                    raise UpstreamError(f"{kb} 原文检索不可用") from None
                notes.append(f"{kb} 原文检索不可用")
                continue
            if isinstance(result, BaseException):
                raise result
            items, warnings = result
            notes.extend(warnings)
            if not items:
                notes.append(f"{kb} 无可引用原文")
            for item in items:
                citations.append(dict(ref=f"E{len(citations)+1}", **item))
        if all(f"{kb} 原文检索不可用" in notes for kb in scopes):
            raise UpstreamError("原文检索不可用")
        answer = "\n".join(f"[{c['ref']}] {c['text']}" for c in citations)
        return dict(answer=answer or "当前资料中没有可引用的原文。", citations=citations, notes=notes)
