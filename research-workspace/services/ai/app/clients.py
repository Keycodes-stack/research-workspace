import io
from pathlib import Path
from typing import Any
import asyncpg
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
import redis.asyncio as aioredis
from pgvector.asyncpg import register_vector

from .config import get_settings

_pool: asyncpg.Pool | None = None
_redis: aioredis.Redis | None = None
_s3 = None


class LocalStorageClient:
    """Local file-system storage fallback when MinIO/S3 is not running."""

    def __init__(self, root: Path | str | None = None):
        if root is None:
            self.root = Path(__file__).resolve().parents[3] / "storage"
        else:
            self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def head_bucket(self, Bucket: str):
        (self.root / Bucket).mkdir(parents=True, exist_ok=True)
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def put_object(self, Bucket: str, Key: str, Body: Any):
        dest = self.root / Bucket / Key
        dest.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(Body, bytes):
            dest.write_bytes(Body)
        elif hasattr(Body, "read"):
            dest.write_bytes(Body.read())
        else:
            dest.write_bytes(bytes(Body))
        return {"ResponseMetadata": {"HTTPStatusCode": 200}}

    def get_object(self, Bucket: str, Key: str):
        target = self.root / Bucket / Key
        if not target.exists():
            raise FileNotFoundError(f"Key not found: {Key}")
        return {"Body": io.BytesIO(target.read_bytes())}

    def delete_object(self, Bucket: str, Key: str):
        (self.root / Bucket / Key).unlink(missing_ok=True)
        return {"ResponseMetadata": {"HTTPStatusCode": 204}}


async def _init_conn(conn: asyncpg.Connection) -> None:
    await register_vector(conn)


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        # Hosted Postgres (Neon) closes idle connections and suspends idle compute; asyncpg's default keeps an idle
        # connection for 300 s, so a request could pick up one the server already closed ("connection was closed in
        # the middle of operation"). Retire idle connections well before that; a new one is opened on demand.
        _pool = await asyncpg.create_pool(
            get_settings().database_url, min_size=1, max_size=10, init=_init_conn,
            max_inactive_connection_lifetime=60,
        )
    return _pool


def get_redis() -> aioredis.Redis:
    global _redis
    if _redis is None:
        _redis = aioredis.from_url(get_settings().redis_url, decode_responses=True)
    return _redis


def get_s3():
    global _s3
    if _s3 is None:
        s = get_settings()
        if s.s3_endpoint_url in ("local", "", None):
            _s3 = LocalStorageClient()
        else:
            try:
                client = boto3.client(
                    "s3",
                    endpoint_url=s.s3_endpoint_url,
                    aws_access_key_id=s.s3_access_key,
                    aws_secret_access_key=s.s3_secret_key,
                    region_name=s.s3_region,
                    # boto3 has no timeout by default: a stalled put would hang the storing thread until
                    # the per-paper timeout ends the run. Bound each connect and each read instead, so a
                    # dead store fails fast. (The timeouts are per attempt, so botocore's retries can
                    # still stretch a fully wedged endpoint; the per-paper timeout is the backstop.)
                    config=Config(connect_timeout=10, read_timeout=60),
                )
                try:
                    client.head_bucket(Bucket=s.s3_bucket)
                except ClientError as e:
                    if e.response["Error"]["Code"] not in ("404", "NoSuchBucket", "NotFound"):
                        raise
                    client.create_bucket(Bucket=s.s3_bucket)  # first run: no separate init step needed
                _s3 = client
            except Exception:
                return LocalStorageClient()  # not cached, so a later call retries the real store
    return _s3


async def close_all() -> None:
    global _pool, _redis
    if _pool is not None:
        await _pool.close()
        _pool = None
    if _redis is not None:
        await _redis.aclose()
        _redis = None
