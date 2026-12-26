"""Runs the MarketOS API inside a browser worker: no sockets, no threads, one SQLite file."""

import os
import sys
import traceback

DATABASE = "/data/marketos.db"


def configure(secret: str) -> None:
    os.makedirs("/data", exist_ok=True)
    os.environ.update(
        DATABASE_URL=f"sqlite:///{DATABASE}",
        MARKETOS_JWT_SECRET=secret,
        MARKETOS_DEMO_MODE="true",
        MARKETOS_RATE_LIMIT="false",
        LLM_PROVIDER="rules",
    )


def _pbkdf2_hmac(name, password, salt, iterations, dklen=None):
    """hashlib only has this when Python is built with OpenSSL."""
    import hmac

    keyed = hmac.new(password, digestmod=name)
    size = dklen or keyed.digest_size
    output = b""
    for block in range(1, -(-size // keyed.digest_size) + 1):
        digest = keyed.copy()
        digest.update(salt + block.to_bytes(4, "big"))
        latest = digest.digest()
        total = int.from_bytes(latest, "big")
        for _ in range(iterations - 1):
            digest = keyed.copy()
            digest.update(latest)
            latest = digest.digest()
            total ^= int.from_bytes(latest, "big")
        output += total.to_bytes(keyed.digest_size, "big")
    return output[:size]


def _use_available_primitives() -> None:
    """Browsers have no threads and bcrypt has no WebAssembly build."""
    import hashlib

    if not hasattr(hashlib, "pbkdf2_hmac"):
        hashlib.pbkdf2_hmac = _pbkdf2_hmac

    import anyio.to_thread
    import passlib.context

    async def run_sync(function, *args, **_options):
        return function(*args)

    anyio.to_thread.run_sync = run_sync
    class Context(passlib.context.CryptContext):
        def __init__(self, schemes=None, **options):
            super().__init__(schemes=["pbkdf2_sha256" if item == "bcrypt" else item for item in schemes or []], **options)

    passlib.context.CryptContext = Context


def load(path: str) -> None:
    global app
    sys.path.insert(0, path)
    _use_available_primitives()
    import app.models  # noqa: F401
    from app.database import Base, engine
    from app.main import app as application

    Base.metadata.create_all(engine)
    app = application


async def handle(method: str, target: str, headers: list, body: bytes) -> dict:
    path, _, query = target.partition("?")
    sent = {"status": 500, "headers": [], "body": b""}
    waiting = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        return waiting.pop() if waiting else {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.start":
            sent["status"] = message["status"]
            sent["headers"] = [(name.decode("latin-1"), value.decode("latin-1")) for name, value in message["headers"]]
        else:
            sent["body"] += message.get("body", b"")

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": query.encode(),
        "root_path": "",
        "headers": [(name.lower().encode("latin-1"), value.encode("latin-1")) for name, value in headers],
        "client": ("browser", 0),
        "server": ("localhost", 80),
    }
    try:
        await app(scope, receive, send)
    except Exception:  # noqa: BLE001 - Starlette re-raises after sending its own 500 response
        traceback.print_exc()
    return sent
