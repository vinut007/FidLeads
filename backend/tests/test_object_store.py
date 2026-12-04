"""Object store: local round-trip + B2 behaviour against a mock API."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest

from app.core import object_store
from app.core.config import settings
from app.core.object_store import (
    B2Store,
    StorageError,
    ensure_local,
    get_store,
)


class FakeB2:
    """Minimal in-memory implementation of the B2 endpoints we call."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.upload_requests: list[httpx.Request] = []
        self.fail_uploads = 0  # serve N 500s before accepting

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("b2_authorize_account"):
            return httpx.Response(
                200,
                json={
                    "authorizationToken": "acct-token",
                    "apiUrl": "https://api.b2.test",
                    "downloadUrl": "https://dl.b2.test",
                    "accountId": "acc-1",
                },
            )
        if path.endswith("b2_list_buckets"):
            assert request.headers["authorization"] == "acct-token"
            return httpx.Response(
                200,
                json={"buckets": [{"bucketId": "bkt-1", "bucketName": "fidleads"}]},
            )
        if path.endswith("b2_get_upload_url"):
            # Real B2 response shape (token key differs from old docs).
            return httpx.Response(
                200,
                json={
                    "uploadUrl": "https://pod.b2.test/upload",
                    "authorizationToken": "up-token",
                },
            )
        if path.endswith("/upload"):
            self.upload_requests.append(request)
            if self.fail_uploads > 0:
                self.fail_uploads -= 1
                return httpx.Response(500, text="pod unavailable")
            assert request.headers["authorization"] == "up-token"
            # A checksum must always accompany the bytes.
            assert request.headers["x-bz-content-sha1"]
            key = unquote(request.headers["x-bz-file-name"])
            self.files[key] = request.read()
            return httpx.Response(200, json={"fileId": "f-1", "fileName": key})
        if path.startswith("/file/"):
            # /file/<bucket>/<fileName...> on the download host.
            rest = path[len("/file/"):]
            bucket, _, name = rest.partition("/")
            if bucket != "fidleads":
                return httpx.Response(404, text="wrong bucket")
            if name not in self.files:
                return httpx.Response(404, text="not found")
            return httpx.Response(200, content=self.files[name])
        raise AssertionError(f"unexpected request: {request.url}")


@pytest.fixture()
def fake_b2(monkeypatch, tmp_path) -> FakeB2:
    fake = FakeB2()
    client = httpx.Client(transport=httpx.MockTransport(fake.handler))
    store = B2Store(
        "key-id", "app-key", "fidleads", client=client, retry_delays=(0,)
    )
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    monkeypatch.setattr(object_store, "_store", store)
    yield fake
    object_store.reset_store()


def test_local_store_roundtrip(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "STORAGE_DIR", str(tmp_path))
    object_store.reset_store()

    out_dir = tmp_path / "outputs"
    out_dir.mkdir()
    target = out_dir / "job-1.csv"
    target.write_text("a,b\n1,2\n", encoding="utf-8")

    assert get_store().remote is False
    restored = ensure_local("outputs/job-1.csv")
    assert restored is not None and Path(restored) == target
    # A local backend never invents a missing file.
    assert ensure_local("outputs/job-1.csv.missing") is None


def test_b2_upload_then_restore_after_disk_wipe(fake_b2, tmp_path):
    src = tmp_path / "src.csv"
    src.write_text("Primary Title\njava Developer\n", encoding="utf-8")

    store = get_store()
    assert store.remote is True
    store.upload(str(src), "outputs/job-1.csv")
    assert fake_b2.files["outputs/job-1.csv"] == src.read_bytes()

    # Simulate Render wiping the ephemeral filesystem: no local copy left.
    local = tmp_path / "outputs" / "job-1.csv"
    assert not local.exists()
    restored = ensure_local("outputs/job-1.csv")
    assert restored is not None
    assert Path(restored).read_bytes() == src.read_bytes()


def test_b2_retries_transient_upload_failure(fake_b2, tmp_path):
    fake_b2.fail_uploads = 1
    src = tmp_path / "x.csv"
    src.write_bytes(b"row\n")

    get_store().upload(str(src), "outputs/x.csv")

    assert len(fake_b2.upload_requests) == 2  # one 500, then success
    assert fake_b2.files["outputs/x.csv"] == b"row\n"


def test_b2_upload_streams_large_output(fake_b2, tmp_path):
    """Outputs above 8 MB must stream from disk, not load into RAM.

    A 1M-row CSV can be hundreds of MB; ``fh.read()`` + one bytes body was
    another way to OOM the 512 MB instance.
    """
    src = tmp_path / "big.csv"
    payload = b"a,b\n" + b"1,2\n" * (2 * 1024 * 1024)  # ~10 MB
    src.write_bytes(payload)
    assert len(payload) > 8 * 1024 * 1024

    get_store().upload(str(src), "outputs/big.csv")

    assert fake_b2.files["outputs/big.csv"] == payload
    request = fake_b2.upload_requests[-1]
    assert request.headers["content-length"] == str(len(payload))
    assert request.headers["x-bz-content-sha1"]


def test_b2_missing_file_fails_honestly(fake_b2, tmp_path):
    with pytest.raises(StorageError):
        get_store().download_to("outputs/nope.csv", str(tmp_path / "nope.csv"))
    # The API layer turns this into an honest "Output file missing" 404.
    assert ensure_local("outputs/nope.csv") is None


def test_b2_requires_configuration():
    with pytest.raises(StorageError):
        B2Store("", "", "")
    with pytest.raises(StorageError):
        B2Store("id", "key", "")


def test_unknown_backend_rejected(monkeypatch):
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "s3")
    object_store.reset_store()
    with pytest.raises(StorageError):
        get_store()
