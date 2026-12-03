import os

# app/__init__.py imports config, which refuses to load without a secret key.
os.environ.setdefault("SECRET_KEY", "test-secret")
os.environ.setdefault("ENABLE_SCHEDULER", "false")
