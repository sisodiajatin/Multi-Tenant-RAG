# Multi-Tenant RAG

Several companies share one document search and question-answering system. Each person only gets answers from the
documents their company and role allow, and **PostgreSQL enforces that, not the application code**.

Ask "What are the salary bands?" as an Acme engineer, someone in Acme HR and someone in Globex HR, and you get a
refusal, Acme's bands and Globex's bands.

![The same question asked by HR at two companies, with two different answers](docs/demo.jpg)

## Run it

You need [Docker](https://docs.docker.com/get-docker/). For free local answers, also install
[Ollama](https://ollama.com) and run `ollama pull qwen2.5:7b-instruct`. Search works without it.

```
docker compose up --build
```

Open http://localhost:8000 and pick a demo account (the password for all of them is `demo`).

To use Claude instead of a local model, set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY`.

## How a question is answered

```mermaid
flowchart LR
    U[Browser] -->|question + signed token| A[FastAPI]
    A -->|sets company and roles<br>for this transaction| P[(PostgreSQL + pgvector)]
    P -->|only passages this<br>person may see| A
    P -.->|same transaction| L[(Audit log)]
    A -->|question + those passages| M[Ollama or Claude]
    M -->|answer with citations| A
    A --> U
```

1. The company, user and roles come from a signed token, never from the request body.
2. The app opens a transaction, sets the company and roles on it, and runs a vector search with no company filter of its own.
3. PostgreSQL row-level security drops every row the person may not see, before anything is ranked or returned.
4. The query and the passages it returned are written to the audit log in the same transaction. If that fails, nothing is returned.
5. Only those passages reach the model, so a prompt injection in a question or document can't widen access.

## Why the database does the filtering

If each query needs its own `WHERE tenant_id = ...`, one forgotten line leaks another company's data. Here the rule is
attached to the tables ([db/schema.sql](db/schema.sql)). The app connects as a role that is not a superuser and does not
own the tables, so it can't skip the rule. If the company isn't set, every query returns nothing.

The audit log is append-only: the app's role has no permission to update or delete it. Only a company's admins can read
it, and only their own company's entries.

## API

| Endpoint | What it does |
|---|---|
| `POST /login` | Checks a password and returns a token that lasts one hour |
| `POST /documents` | Splits, embeds and stores a text document. You can only share it with roles you hold |
| `GET /documents` | Lists the documents you can see |
| `POST /search` | Returns the closest passages |
| `POST /ask` | Answers a question with citations |
| `GET /audit` | Shows your company's queries (admins only) |

Interactive docs are at http://localhost:8000/docs.

## Tests

With the database running (`docker compose up -d db`):

```
pip install -r requirements.txt
python -m tests.test_isolation
python -m tests.test_ingestion
python -m tests.test_search
python -m tests.test_ask
python -m tests.test_login_audit
python -m tests.test_leaks
```

`test_leaks` sets up three companies with overlapping documents and sends 360 hostile queries: other companies'
documents word for word, prompt injections, SQL injections and fake admin claims. It expects 0 leaks. It then turns
row-level security off and checks that the same attacks **do** leak, which shows the test can catch a failure.

Tests use their own database and never touch the demo data. No API key is needed.

## Limits

This is a demo, not a production deployment.

- Passwords and secrets in `docker-compose.yml` are public defaults, so ports are only opened to your own computer.
  Set your own `JWT_SECRET` and database passwords before hosting it.
- Login attempts aren't rate limited.
- Roles are stored in the token, so a role change takes up to an hour to apply.
- Documents are plain text only, and are split by word count rather than by heading.
- The leak test covers which passages are returned. It doesn't measure how good the answers are.
