"""Verify that an incomplete backup or missing destination fails before any import."""

from pathlib import Path

import pytest

from zhrag.deployment_backup import restore_backup
from zhrag.io_utils import sha256_file, write_json, write_text
from zhrag.milvus_connections import MilvusConnections


def test_recovery_rejects_corrupt_collection_before_connecting(tmp_path: Path) -> None:
    archive = tmp_path / "postgres.pgbackup"
    collection = tmp_path / "collection-000000.jsonl"
    write_text(archive, "synthetic archive")
    write_text(collection, "synthetic collection")
    write_json(
        tmp_path / "backup.json",
        {
            "schema": "zhrag-managed-storage-backup-v1",
            "postgres_sha256": sha256_file(archive),
            "releases": [
                {
                    "library": "test",
                    "version": "v1",
                    "release": {
                        "uri": "milvus://test",
                        "collection": "test_v1",
                        "snapshot": "synthetic",
                        "manifest": "{}",
                        "vocabulary": "{}",
                    },
                    "sha256": sha256_file(collection),
                }
            ],
        },
    )
    with pytest.raises(ValueError, match="missing from the deployment configuration"):
        restore_backup(tmp_path, "", MilvusConnections.read(None))
    write_text(collection, "truncated")
    with pytest.raises(ValueError, match="Milvus backup checksum mismatch"):
        restore_backup(tmp_path, "", MilvusConnections.read(None))


def test_named_milvus_uses_deployment_token_and_never_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mapping = tmp_path / "connections.json"
    write_json(
        mapping,
        {"milvus://test": {"uri": "http://127.0.0.1:19530", "token_env": "SYNTHETIC_TEST_TOKEN"}},
    )
    connection = MilvusConnections.read(mapping).resolve("milvus://test")
    monkeypatch.delenv("SYNTHETIC_TEST_TOKEN", raising=False)
    with pytest.raises(ValueError, match="credential is missing"):
        connection.config("test_v1", 4096)
    monkeypatch.setenv("SYNTHETIC_TEST_TOKEN", "synthetic:disposable")
    config = connection.config("test_v1", 4096)
    assert (config.uri, config.collection_name, config.token) == (
        "http://127.0.0.1:19530",
        "test_v1",
        "synthetic:disposable",
    )
