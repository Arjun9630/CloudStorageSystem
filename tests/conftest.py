import pytest
import os
import sys
from unittest.mock import MagicMock
from contextlib import contextmanager

# Ensure test secret key and env variables are present before importing any modules
os.environ["TESTING"] = "1"
os.environ["DATABASE_URL"] = ""
os.environ["JWT_SECRET_KEY"] = "test-secret-key-for-unit-testing-32-chars-min"
os.environ["CORS_ALLOWED_ORIGINS"] = "http://localhost:5173"
os.environ["DEFAULT_STORAGE_QUOTA_BYTES"] = str(1024 * 1024 * 1024)

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../backend")))
import database

# Mock DB cursor for tests so they don't block attempting cloud network connections
@contextmanager
def mock_get_db_cursor(commit=False, dict_cursor=True):
    mock_cur = MagicMock()
    mock_cur.fetchone.return_value = None
    mock_cur.fetchall.return_value = []
    yield mock_cur

database.get_db_cursor = mock_get_db_cursor
database.get_db_connection = lambda: None
