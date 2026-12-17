"""Per-preset PDF indexing and authenticated, page-grounded Realtime retrieval."""
from __future__ import annotations

import asyncio
import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
import numpy as np
from openai import AsyncOpenAI, OpenAIError
from starlette.concurrency import run_in_threadpool

from server.memory import MODEL_EMBEDDING
from server.instruction_pdf import MAX_PAGES, MAX_TEXT
from server.numbered_questions import numbered_results, question_number


def _pdf_error(code):
    if code not in ('PDF_PAGE_LIMIT', 'PDF_TEXT_LIMIT', 'PDF_PASSWORD', 'PDF_NO_TEXT'):
        code = 'PDF_UNREADABLE'
    status = 413 if code in ('PDF_PAGE_LIMIT', 'PDF_TEXT_LIMIT') else 422
    # Mobile bridges discard upstream error bodies. No filenames or error text.
    return HTTPException(status, code, headers={'X-MindMate-PDF-Error': code,
                                                 'Cache-Control': 'private, no-store'})


def _extract(documents):
    results, total, pages, chars = [], 0, 0, 0
    if not 1 <= len(documents) <= 3:
        raise HTTPException(422, "Select 1 to 3 PDFs")
    for doc in documents:
        try:
            raw = base64.b64decode(doc["data"], validate=True)
            total += len(raw)
            if total > 6 * 1024 * 1024:
                raise HTTPException(413, "PDFs too large")
            # Never pass application credentials or account values to the parser.
            proc = subprocess.run(
                [sys.executable, "-I", "-B", str(Path(__file__).with_name("instruction_pdf.py"))],
                input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=9,
                env={k: os.environ[k] for k in ("SYSTEMROOT","WINDIR","PATH","TMP","TEMP") if k in os.environ},
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), check=True,
            )
            texts = json.loads(proc.stdout)
        except (ValueError, OSError, subprocess.SubprocessError):
            raise _pdf_error('PDF_UNREADABLE') from None
        if isinstance(texts, dict):
            raise _pdf_error(texts.get("error"))
        if not isinstance(texts, list) or not texts or not all(isinstance(t, str) for t in texts):
            raise _pdf_error('PDF_UNREADABLE')
        pages += len(texts)
        chars += sum(map(len, texts))
        if pages > MAX_PAGES:
            raise _pdf_error('PDF_PAGE_LIMIT')
        if chars > MAX_TEXT:
            raise _pdf_error('PDF_TEXT_LIMIT')
        results.append((doc["name"], texts))
    return results


async def document_overview(documents):
    # Purpose-specific drafting uses a bounded sample from each page. The complete
    # searchable text is indexed separately only when the owner saves the draft.
    parsed = await run_in_threadpool(_extract, documents)
    limit = min(1400, 16000 // sum(len(texts) for _, texts in parsed))
    return [{"name": name, "pages": [{"page": i, "extract": text[:limit]}
             for i,text in enumerate(texts, 1) if text]} for name,texts in parsed]


def split_page(text):
    start = 0
    while start < len(text):
        end = min(len(text), start + 1000)
        if end < len(text):
            end = max(text.rfind("\n",start+630,end), text.rfind(". ",start+630,end)) + 1 or end
        if piece := text[start:end].strip():
            yield piece
        if end == len(text):
            break
        start = end - 110


async def vectors(texts):
    if not os.getenv("OPENAI_API_KEY", "").strip():
        raise HTTPException(503, "Document index unavailable")
    try:
        async with asyncio.timeout(50), AsyncOpenAI(timeout=24, max_retries=0) as client:
            result = []
            for start in range(0, len(texts), 64):
                batch = texts[start:start+64]
                data = await client.embeddings.create(model=MODEL_EMBEDDING, input=batch, dimensions=1536)
                ordered = sorted(data.data, key=lambda x: x.index)
                if [r.index for r in ordered] != list(range(len(batch))):
                    raise ValueError()
                for row in ordered:
                    if len(row.embedding) != 1536 or not np.isfinite(row.embedding).all():
                        raise ValueError()
                    result.append(row.embedding)
            return result
    except (OpenAIError, ValueError, TimeoutError, TypeError):
        raise HTTPException(502, "Document embedding failed") from None


async def index_documents(documents):
    parsed = await run_in_threadpool(_extract, documents)
    result, pending = [], []
    for name, texts in parsed:
        chunks = [{"page": i, "text": part} for i, page in enumerate(texts,1) for part in split_page(page)]
        result.append({"name":name, "pages":len(texts), "chunks":chunks})
        pending.extend(chunks)
    embeddings = await vectors([c["text"] for c in pending])
    for chunk, vector in zip(pending, embeddings, strict=True):
        chunk["embedding"] = vector
    return result


def _terms(text):
    return set(re.findall(r"[가-힣a-z0-9]{2,}", text.lower()))


def _matches(conn, owner, preset_id, query, vector):
    rows = conn.execute("""
        SELECT d.name,c.doc_index,c.page,c.chunk_index,c.text,
               1 - (c.embedding <=> %s) AS similarity
          FROM instruction_document_chunks c
          JOIN instruction_documents d USING (preset_id,doc_index)
          JOIN instruction_presets p ON p.id=c.preset_id
         WHERE p.user_id=%s AND c.preset_id=%s
        """, (np.asarray(vector, dtype=np.float32),owner,preset_id)).fetchall()
    terms = _terms(query)
    page = re.search(r"(?:^|\D)(\d{1,2})\s*(?:쪽|페이지)", query)
    def score(row):
        exact = len(terms & _terms(row["text"] + " " + row["name"])) / max(len(terms),1)
        same_page = page is not None and int(page.group(1)) == row["page"]
        return float(row["similarity"]) + 0.22 * exact + (0.45 if same_page else 0)
    ranked = sorted(rows, key=lambda row: (-score(row),row["doc_index"],row["chunk_index"]))
    return [dict(name=r["name"], page=r["page"], excerpt=r["text"]) for r in ranked[:4] if score(r) >= 0.16]


def create_search_router(get_conn, authenticate, active_documents):
    router = APIRouter(prefix="/users/{user_id}/instructions", tags=["users"],
                       dependencies=[Depends(authenticate)])

    def scoped(user_id, preset_id, query, vector=None):
        with get_conn() as conn:
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            active = active_documents(conn,user_id)
            if not active or active["preset_id"] != preset_id:
                raise HTTPException(409, "Document selection changed")
            if vector is not None:
                return _matches(conn,user_id,preset_id,query,vector)
            if question_number(query) is not None:
                rows = conn.execute("""
                    SELECT d.name,c.page,c.text FROM instruction_document_chunks c
                    JOIN instruction_documents d USING (preset_id,doc_index)
                    JOIN instruction_presets p ON p.id=c.preset_id
                    WHERE p.user_id=%s AND c.preset_id=%s
                    ORDER BY c.doc_index,c.chunk_index
                """, (user_id,preset_id)).fetchall()
                return numbered_results(rows,query)

    @router.post("/search")
    async def search(user_id: str, request: Request, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw)+len(chunk)>8192:
                raise HTTPException(413, "Query too long")
            raw.extend(chunk)
        try:
            body = json.loads(raw)
            if not isinstance(body,dict) or set(body) != {"preset_id","query"}:
                raise ValueError()
            pid = str(UUID(body["preset_id"]))
            query = body["query"].strip()
            if not 1 <= len(query) <= 400 or "\0" in query:
                raise ValueError()
            query.encode()
        except (ValueError, TypeError, AttributeError, RecursionError):
            raise HTTPException(422, "Invalid document search") from None
        # No DB connection is held across the embedding call. Check again afterwards
        # so an old session cannot read a newly selected document set.
        exact = await run_in_threadpool(scoped, user_id, pid, query)
        if exact is not None:
            return {"ok": True, "question_number": question_number(query), "results": exact}
        vector, = await vectors([query])
        hits = await run_in_threadpool(scoped, user_id, pid, query, vector)
        return {"ok": True, "results": hits}
    return router
