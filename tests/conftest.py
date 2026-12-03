import os
import tempfile

# config.py reads these at import time, so set them before anything imports `app`.
_db_dir = tempfile.mkdtemp(prefix="leprem-test-")
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENABLE_SCHEDULER", "false")
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(_db_dir, "test.db")
os.environ["ADMIN_USERNAME"] = "admin"
os.environ["ADMIN_EMAIL"] = "admin@example.com"
os.environ["ADMIN_PASSWORD"] = "password1"
