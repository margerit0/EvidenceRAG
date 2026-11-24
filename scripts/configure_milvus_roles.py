"""Provision separate Milvus identities for retrieval and index publication."""

from __future__ import annotations

import argparse
import os
import sys

from serve import _direct_loopback

from zhrag.store.milvus import _load_pymilvus

_READER = "zhrag_index_reader"
_WRITER = "zhrag_index_writer"

_READER_PRIVILEGES = (
    "DescribeCollection",
    "GetStatistics",
    "GetLoadState",
    "GetLoadingProgress",
    "DescribeAlias",
    "IndexDetail",
    "Load",
    "Query",
    "Search",
)
_WRITER_PRIVILEGES = (
    "CreateCollection",
    "CreateIndex",
    "Upsert",
    "Flush",
    "GetFlushState",
    "CreateAlias",
)


def _identity(value: str) -> tuple[str, str]:
    user, separator, password = value.partition(":")
    if not separator or not user or not password:
        raise ValueError("credentials must use username:password")
    return user, password


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uri", required=True)
    parser.add_argument("--database", default="default")
    args = parser.parse_args()
    _direct_loopback()
    try:
        admin = os.environ["ZHRAG_MILVUS_ADMIN_TOKEN"]
        reader = _identity(os.environ["ZHRAG_MILVUS_READER_TOKEN"])
        writer = _identity(os.environ["ZHRAG_MILVUS_WRITER_TOKEN"])
        admin_name, admin_password = _identity(admin)
        if len({reader[0], writer[0], admin_name}) != 3:
            raise ValueError("Milvus identities must be distinct")
        pymilvus = _load_pymilvus()
        client = pymilvus.MilvusClient(uri=args.uri, token=admin, db_name=args.database, timeout=5)
        try:
            users = set(client.list_users())
            roles = set(client.list_roles())
            for (username, password), role, privileges in (
                (reader, _READER, _READER_PRIVILEGES),
                (writer, _WRITER, (*_READER_PRIVILEGES, *_WRITER_PRIVILEGES)),
            ):
                if username not in users:
                    client.create_user(username, password)
                if role not in roles:
                    client.create_role(role)
                for privilege in privileges:
                    client.grant_privilege_v2(role, privilege, "*", db_name=args.database)
                client.grant_role(username, role)
            if replacement := os.environ.get("ZHRAG_MILVUS_NEW_ADMIN_PASSWORD"):
                client.update_password(admin_name, admin_password, replacement)
        finally:
            client.close()
    except Exception as exc:
        print(f"Milvus role setup failed ({type(exc).__name__})", file=sys.stderr)
        return 1
    print("Milvus reader and writer roles configured")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
