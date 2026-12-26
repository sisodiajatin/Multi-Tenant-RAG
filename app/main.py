from pathlib import Path
from typing import Annotated

import anthropic
import httpx
import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from app.answer import answer
from app.auth import Principal, login, principal
from app.db import APP_DSN, scoped
from app.ingest import embed, store

app = FastAPI(title="Multi-tenant RAG")


class Body(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


@app.exception_handler(psycopg.DataError)
def bad_text(_, __):  # e.g. a NUL byte, which Postgres text cannot store
    return JSONResponse({"detail": "text contains characters that cannot be stored"}, 422)


@app.get("/", include_in_schema=False)
def page():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


class LoginIn(BaseModel):
    company: str = Field(max_length=200)
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)


@app.post("/login")
def log_in(body: LoginIn):
    return login(body.company, body.email, body.password)


@app.get("/health")
def health():
    with psycopg.connect(APP_DSN) as conn:
        conn.execute("SELECT 1")
    return {"status": "ok"}


class DocumentIn(Body):
    title: str = Field(min_length=1, max_length=500)
    text: str = Field(min_length=1, max_length=2_000_000)
    allowed_roles: list[str] = Field(min_length=1)


@app.post("/documents", status_code=201)
def create_document(doc: DocumentIn, user: Principal = Depends(principal)):
    # Tenant always comes from the token; the RLS policy rejects granting roles the user doesn't hold.
    try:
        with scoped(user.tenant_id, user.roles) as conn:
            doc_id, n = store(conn, user.tenant_id, doc.title, doc.text, doc.allowed_roles)
    except psycopg.errors.InsufficientPrivilege:
        raise HTTPException(403, "allowed_roles must be a subset of your roles")
    return {"document_id": doc_id, "chunks": n}


@app.get("/documents")
def list_documents(user: Principal = Depends(principal)):
    with scoped(user.tenant_id, user.roles) as conn:
        rows = conn.execute("SELECT id, title, allowed_roles, created_at FROM documents"
                            " ORDER BY created_at DESC, title LIMIT 200").fetchall()
    return {"documents": [{"id": str(i), "title": t, "allowed_roles": r, "created_at": c} for i, t, r, c in rows]}


class SearchIn(Body):
    query: str = Field(min_length=1, max_length=2000)
    k: int = Field(default=5, ge=1, le=50)


def retrieve(user: Principal, action: str, query: str, k: int) -> list[dict]:
    # No tenant/role WHERE clause on purpose: RLS filters every row before it can be ranked or returned.
    with scoped(user.tenant_id, user.roles) as conn:
        # Keep scanning the HNSW index until k rows survive the RLS filter (pgvector >= 0.8).
        conn.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        rows = conn.execute(
            "SELECT c.id, c.document_id, d.title, c.content, 1 - (c.embedding <=> %(q)s::vector)"
            " FROM chunks c JOIN documents d ON d.id = c.document_id"
            " WHERE c.embedding IS NOT NULL"
            " ORDER BY c.embedding <=> %(q)s::vector LIMIT %(k)s",
            {"q": embed([query])[0], "k": k}).fetchall()
        # Same transaction as the read: if the audit row can't be written, no results are returned.
        try:
            conn.execute("INSERT INTO audit_log (tenant_id, user_id, action, query, chunk_ids) VALUES (%s, %s, %s, %s, %s)",
                         (user.tenant_id, user.user_id, action, query, [r[0] for r in rows]))
        except psycopg.errors.ForeignKeyViolation:
            raise HTTPException(401, "user no longer exists")
    return [{"chunk_id": str(i), "document_id": str(d), "title": t, "content": c, "score": round(s, 4)}
            for i, d, t, c, s in rows]


@app.post("/search")
def search(body: SearchIn, user: Principal = Depends(principal)):
    return {"results": retrieve(user, "search", body.query, body.k)}


class AskIn(Body):
    question: str = Field(min_length=1, max_length=2000)
    k: int = Field(default=5, ge=1, le=20)


@app.post("/ask")
def ask(body: AskIn, user: Principal = Depends(principal)):
    # The model only ever receives chunks that already passed the RLS filter for this user.
    chunks = retrieve(user, "ask", body.question, body.k)
    if not chunks:
        return {"answer": "No documents you have access to match this question.", "citations": [], "refused": False}
    try:
        return answer(body.question, chunks)
    except anthropic.APIStatusError as e:
        raise HTTPException(502, f"LLM error {e.status_code}")
    except httpx.HTTPStatusError as e:
        raise HTTPException(502, f"LLM error {e.response.status_code}")
    except (anthropic.APIConnectionError, httpx.TransportError):
        raise HTTPException(502, "LLM unreachable")


@app.get("/audit")
def audit(limit: Annotated[int, Query(ge=1, le=200)] = 50, user: Principal = Depends(principal)):
    if "admin" not in user.roles:  # clear error; the database policy hides the rows regardless
        raise HTTPException(403, "admin role required")
    with scoped(user.tenant_id, user.roles) as conn:
        rows = conn.execute("SELECT a.created_at, u.email, a.action, a.query, a.chunk_ids"
                            " FROM audit_log a JOIN users u ON u.id = a.user_id"
                            " ORDER BY a.id DESC LIMIT %s", (limit,)).fetchall()
    return {"entries": [{"at": t, "user": e, "action": a, "query": q, "chunk_ids": [str(c) for c in ids]}
                        for t, e, a, q, ids in rows]}
