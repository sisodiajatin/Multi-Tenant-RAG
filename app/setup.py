"""Creates the database and demo data. Safe to re-run. Run: python -m app.setup
This is the only code that uses the superuser connection; the API never gets it."""
import os
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo

from app.auth import hash_password
from app.ingest import store

SERVER_DSN = os.getenv("ADMIN_DSN", "postgresql://postgres:postgres@127.0.0.1:5433/postgres")
SCHEMA = Path(__file__).parent.parent / "db" / "schema.sql"

DEMO_PASSWORD = "demo"
DEMO_USERS = {  # company -> email -> roles
    "Acme": {"erin@acme.test": ["engineer"], "hana@acme.test": ["hr"], "ada@acme.test": ["admin", "engineer", "hr"]},
    "Globex": {"gus@globex.test": ["engineer"], "gina@globex.test": ["admin", "hr"]},
}
DEMO_DOCS = [  # company, title, role, text. Both companies cover the same topics on purpose.
    ("Acme", "Deploy runbook", "engineer", "Acme deploys on Tuesdays and Thursdays at 10:00. Merge to main, wait for the "
     "checks to pass, then approve the release in the deploy channel. To roll back, redeploy the previous tag; it takes "
     "about four minutes. The on-call engineer must be online during a deploy."),
    ("Acme", "Incident guide", "engineer", "For a sev-1 incident at Acme, page the on-call engineer and open an incident "
     "channel within five minutes. Post an update every 30 minutes. The write-up is due within three working days."),
    ("Acme", "Salary bands", "hr", "Acme salary bands for this year: engineer 120,000 to 150,000 dollars, senior engineer "
     "150,000 to 190,000 dollars, staff engineer 190,000 to 240,000 dollars. Bands are reviewed every January."),
    ("Acme", "Leave policy", "hr", "Acme gives 20 days of paid vacation a year and 16 weeks of paid parental leave. Up to "
     "five unused vacation days carry over to the next year."),
    ("Globex", "Deploy runbook", "engineer", "Globex deploys continuously. Every merge ships to 5 percent of traffic "
     "first, then to everyone after 20 minutes without errors. Rollback is automatic when the error rate passes 1 percent."),
    ("Globex", "Salary bands", "hr", "Globex salary bands for this year: engineer 110,000 to 140,000 dollars, senior "
     "engineer 140,000 to 175,000 dollars. Bonuses are paid in March."),
    ("Globex", "Leave policy", "hr", "Globex gives 25 days of paid vacation a year and 20 weeks of paid parental leave. "
     "Unused vacation days do not carry over."),
]


def create_database(name: str, drop: bool = False) -> None:
    """Creates `name` with the schema if it doesn't exist. drop=True starts over (tests only)."""
    with psycopg.connect(SERVER_DSN, autocommit=True) as c:
        if drop:
            c.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
        if not c.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
            c.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    with psycopg.connect(make_conninfo(SERVER_DSN, dbname=name)) as c:  # one transaction: all or nothing
        if not c.execute("SELECT to_regclass('tenants')").fetchone()[0]:
            c.execute(SCHEMA.read_text(encoding="utf-8"))


def seed_demo(name: str) -> bool:
    with psycopg.connect(make_conninfo(SERVER_DSN, dbname=name)) as admin:
        if admin.execute("SELECT 1 FROM tenants LIMIT 1").fetchone():
            return False
        tenants = {}
        for company, users in DEMO_USERS.items():
            tenants[company] = admin.execute("INSERT INTO tenants (name) VALUES (%s) RETURNING id", (company,)).fetchone()[0]
            for email, roles in users.items():
                admin.execute("INSERT INTO users (tenant_id, email, roles, password_hash) VALUES (%s, %s, %s, %s)",
                              (tenants[company], email, roles, hash_password(DEMO_PASSWORD)))
        for company, title, role, text in DEMO_DOCS:
            store(admin, tenants[company], title, text, [role])
    return True


if __name__ == "__main__":
    create_database("rag")
    print("demo data added" if seed_demo("rag") else "database already set up, nothing changed")
