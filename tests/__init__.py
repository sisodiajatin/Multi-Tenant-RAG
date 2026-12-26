"""Every test run gets a fresh database (TEST_DB), so tests never touch the real one.
To run test files at the same time, give each its own TEST_DB."""
import os

from psycopg.conninfo import make_conninfo

os.environ["JWT_SECRET"] = "test-secret-only-for-local-testing-0123456789"  # test only
TEST_DB = os.getenv("TEST_DB", "rag_test")
assert TEST_DB.startswith("rag_test"), "TEST_DB is dropped and recreated"
_server = os.getenv("ADMIN_DSN", "postgresql://postgres:postgres@127.0.0.1:5433/postgres")
os.environ["APP_DSN"] = make_conninfo(_server, dbname=TEST_DB, user="app", password="app")

from app.setup import create_database  # noqa: E402  (reads the variables above)

create_database(TEST_DB, drop=True)
os.environ["ADMIN_DSN"] = make_conninfo(_server, dbname=TEST_DB)
