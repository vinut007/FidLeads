"""Durable storage for job output files (CSV / JSON).

Backends are selected with ``settings.STORAGE_BACKEND``:

``local`` (default)
    Files live under ``settings.STORAGE_DIR``. Development and the test
    suite run this way.

``b2``
    Every output file is mirrored to a Backblaze B2 bucket right after it
    is written, and fetched back into the local cache on demand when the
    local copy is missing. That is what keeps /results and /download
    working on hosts with an ephemeral filesystem (a free Render instance
    wipes local files on every redeploy and spin-down).

B2's native REST API is called directly with ``httpx`` (already a core
dependency): Backblaze token auth needs no extra SDK and no AWS-style
signing.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import os
import threading
import time
from typing import Any, Callable
from urllib.parse import quote

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

_RETRY_DELAYS = (0.5, 1.5)  # seconds between the 3 attempts


class StorageError(RuntimeError):
    """A durable storage operation failed (after retries)."""


class LocalStore:
    """Files stay on local disk only — no durability across restarts."""

    remote = False

    def upload(self, local_path: str, key: str) -> None:
        return None

    def download_to(self, key: str, local_path: str) -> None:
        raise StorageError(f"local store cannot fetch '{key}' from anywhere")


class B2Store:
    """Backblaze B2 via its native REST API (httpx)."""

    remote = True
    _AUTH_URL = "https://api.backblazeb2.com/b2api/v2/b2_authorize_account"

    def __init__(
        self,
        key_id: str,
        application_key: str,
        bucket_name: str,
        *,
        client: httpx.Client | None = None,
        retry_delays: tuple[float, ...] = _RETRY_DELAYS,
    ) -> None:
        if not (key_id and application_key and bucket_name):
            raise StorageError(
                "STORAGE_BACKEND=b2 requires B2_KEY_ID, B2_APPLICATION_KEY "
                "and B2_BUCKET_NAME to be set."
            )
        self._key_id = key_id
        self._application_key = application_key
        self._bucket_name = bucket_name
        # Metadata/auth calls must fail fast: B2 occasional 5xx or egress
        # stalls used to keep a finished job in `running` for minutes.
        # Large uploads override the write/read budget per request.
        self._client = client or httpx.Client(
            timeout=httpx.Timeout(
                connect=5.0, read=30.0, write=30.0, pool=5.0
            )
        )
        self._retry_delays = retry_delays
        self._lock = threading.RLock()
        self._auth: dict[str, Any] | None = None
        self._bucket_id: str | None = None
        self._upload_target: tuple[str, str] | None = None

    # ---- internals ----------------------------------------------------
    @staticmethod
    def _check(op: str, resp: httpx.Response) -> None:
        """Map B2 status codes onto retryable vs. permanent failures."""
        if resp.status_code >= 500:
            raise httpx.HTTPStatusError(
                f"B2 {op}: HTTP {resp.status_code}",
                request=resp.request,
                response=resp,
            )
        if resp.status_code >= 400:
            raise StorageError(
                f"B2 {op} failed: HTTP {resp.status_code} {resp.text[:300]}"
            )

    def _invalidate(self) -> None:
        """Drop cached tokens (they expire) so the next call re-auths."""
        with self._lock:
            self._auth = None
            self._upload_target = None

    def _authorize(self) -> dict[str, Any]:
        with self._lock:
            if self._auth is None:
                credentials = base64.b64encode(
                    f"{self._key_id}:{self._application_key}".encode()
                ).decode()
                resp = self._client.get(
                    self._AUTH_URL,
                    headers={"Authorization": f"Basic {credentials}"},
                )
                if resp.status_code >= 400:
                    self._check("authorize_account", resp)
                self._auth = resp.json()
            return self._auth

    def _get_bucket_id(self) -> str:
        with self._lock:
            if self._bucket_id is None:
                auth = self._authorize()
                resp = self._client.post(
                    f"{auth['apiUrl']}/b2api/v2/b2_list_buckets",
                    headers={"Authorization": auth["authorizationToken"]},
                    json={"accountId": auth["accountId"]},
                )
                self._check("list_buckets", resp)
                for bucket in resp.json().get("buckets", []):
                    if bucket.get("bucketName") == self._bucket_name:
                        self._bucket_id = bucket["bucketId"]
                        break
                if self._bucket_id is None:
                    raise StorageError(
                        f"B2 bucket '{self._bucket_name}' not found in this account."
                    )
            return self._bucket_id

    def _get_upload_target(self) -> tuple[str, str]:
        with self._lock:
            if self._upload_target is None:
                auth = self._authorize()
                resp = self._client.post(
                    f"{auth['apiUrl']}/b2api/v2/b2_get_upload_url",
                    headers={"Authorization": auth["authorizationToken"]},
                    json={"bucketId": self._get_bucket_id()},
                )
                self._check("get_upload_url", resp)
                data = resp.json()
                # The token comes back as `authorizationToken`; older B2
                # docs named it `uploadAuthorizationToken` — accept both.
                self._upload_target = (
                    data["uploadUrl"],
                    data.get("authorizationToken")
                    or data["uploadAuthorizationToken"],
                )
            return self._upload_target

    def _call(self, op: str, fn: Callable[[], httpx.Response]) -> httpx.Response:
        """Run ``fn`` with retries; refresh expired tokens once on 401/403."""
        attempts = 1 + len(self._retry_delays)
        last: Exception | None = None
        for attempt in range(attempts):
            resp: httpx.Response | None = None
            try:
                resp = fn()
            except httpx.HTTPError as exc:  # network / 5xx transport errors
                last = exc
            if resp is not None:
                if resp.status_code < 400:
                    return resp
                if resp.status_code in (401, 403):
                    # Cached tokens expire: drop them and retry immediately.
                    self._invalidate()
                    last = StorageError(
                        f"B2 {op}: HTTP {resp.status_code} {resp.text[:200]}"
                    )
                    continue
                if resp.status_code < 500:
                    raise StorageError(
                        f"B2 {op} failed: HTTP {resp.status_code} {resp.text[:300]}"
                    )
                last = httpx.HTTPStatusError(
                    f"B2 {op}: HTTP {resp.status_code}",
                    request=resp.request,
                    response=resp,
                )
            if attempt < attempts - 1:
                time.sleep(self._retry_delays[attempt])
        raise StorageError(f"B2 {op} failed after {attempts} attempts: {last}")

    # ---- public API ---------------------------------------------------
    def upload(self, local_path: str, key: str) -> None:
        """Mirror a local file to B2 (single request; streamed when large).

        A 1M-row CSV can be hundreds of MB. Reading it whole into memory
        and posting one ``bytes`` body OOM-killed the 512 MB free instance,
        so anything above a small cutoff is streamed from disk.
        """
        size = os.path.getsize(local_path)
        sha1 = hashlib.sha1()
        with open(local_path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                sha1.update(chunk)
        digest = sha1.hexdigest()
        encoded_name = quote(key, safe="")

        body: bytes | None = None
        if size <= 8 * 1024 * 1024:
            with open(local_path, "rb") as fh:
                body = fh.read()

        def op() -> httpx.Response:
            upload_url, token = self._get_upload_target()
            headers = {
                "Authorization": token,
                "X-Bz-File-Name": encoded_name,
                "Content-Type": "b2/x-auto",
                "X-Bz-Content-Sha1": digest,
            }
            if body is not None:
                # Small files should never hold finalization for minutes.
                return self._client.post(
                    upload_url,
                    headers=headers,
                    content=body,
                    timeout=httpx.Timeout(
                        connect=5.0, read=60.0, write=60.0, pool=5.0
                    ),
                )
            headers["Content-Length"] = str(size)
            with open(local_path, "rb") as fh:
                return self._client.post(
                    upload_url,
                    headers=headers,
                    content=fh,
                    timeout=httpx.Timeout(
                        connect=5.0, read=600.0, write=600.0, pool=5.0
                    ),
                )

        self._call("upload", op)
        logger.info("object store: uploaded %s (%d bytes)", key, size)

    def download_to(self, key: str, local_path: str) -> None:
        """Fetch ``key`` from B2 into ``local_path`` (streamed, atomic).

        Streaming keeps a 1M-row restore from holding the whole file in
        memory as ``response.content``.
        """
        auth = self._authorize()
        # Private-bucket download: downloadUrl + /file/<bucket>/<name>
        # with the account authorization token. (The b2api
        # download-by-name endpoint is not served on current hosts.)
        url = (
            f"{auth['downloadUrl']}/file/"
            f"{self._bucket_name}/{quote(key, safe='/')}"
        )
        directory = os.path.dirname(local_path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp_path = f"{local_path}.part"

        attempts = len(self._retry_delays) + 1
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                with self._client.stream(
                    "GET",
                    url,
                    headers={"Authorization": auth["authorizationToken"]},
                ) as resp:
                    if resp.status_code >= 400:
                        resp.read()
                        raise StorageError(
                            f"B2 download: HTTP {resp.status_code}"
                        )
                    with open(tmp_path, "wb") as fh:
                        for chunk in resp.iter_bytes(1024 * 1024):
                            fh.write(chunk)
                os.replace(tmp_path, local_path)
                logger.info("object store: restored %s", key)
                return
            except (httpx.HTTPError, StorageError) as exc:
                last = exc
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
                if attempt < attempts - 1:
                    time.sleep(self._retry_delays[attempt])
        raise StorageError(f"B2 download failed: {last}")


_store: LocalStore | B2Store | None = None
_store_lock = threading.Lock()


def get_store() -> LocalStore | B2Store:
    """Process-wide store singleton built from the current settings."""
    global _store
    with _store_lock:
        if _store is None:
            backend = (settings.STORAGE_BACKEND or "local").strip().lower()
            if backend == "b2":
                _store = B2Store(
                    settings.B2_KEY_ID,
                    settings.B2_APPLICATION_KEY,
                    settings.B2_BUCKET_NAME,
                )
            elif backend == "local":
                _store = LocalStore()
            else:
                raise StorageError(
                    f"Unknown STORAGE_BACKEND '{backend}' (use 'local' or 'b2')."
                )
        return _store


def reset_store() -> None:
    """Drop the singleton (used by tests when settings change)."""
    global _store
    with _store_lock:
        _store = None


def ensure_local(key: str) -> str | None:
    """Local path of ``key``, restoring it from the remote store if needed.

    Returns None when the file exists nowhere — callers surface that as an
    honest "Output file missing" rather than inventing data.
    """
    path = os.path.join(settings.STORAGE_DIR, key)
    if os.path.exists(path):
        return path
    try:
        store = get_store()
        if not store.remote:
            return None
        store.download_to(key, path)
    except StorageError as exc:
        logger.warning("object store: cannot restore '%s': %s", key, exc)
        return None
    return path if os.path.exists(path) else None
