"""Persist web-created libraries within their configured managed deployment."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from zhrag.identity import AuditEvent, Principal, require_session
from zhrag.library_imports import ImportErrorResponse

if TYPE_CHECKING:
    from zhrag.postgres import Postgres
    from zhrag.service.access import LibraryRuntime


class LibraryCatalog(Mapping[str, "LibraryRuntime"]):
    def __init__(
        self,
        database: Postgres,
        initial: Sequence[str],
        service_key: str,
        load: Callable[[str], LibraryRuntime],
    ):
        self.database, self.service_key, self.load = database, service_key, load
        self.initial = tuple(dict.fromkeys(initial))

    def __iter__(self) -> Iterator[str]:
        with self.database.transaction() as db:
            created = [
                row["library_id"]
                for row in db.execute(
                    "SELECT library_id FROM web_libraries WHERE service_key=%s ORDER BY library_id",
                    (self.service_key,),
                )
            ]
        return iter(dict.fromkeys((*self.initial, *created)))

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def __contains__(self, key: object) -> bool:
        if not isinstance(key, str):
            return False
        if key in self.initial:
            return True
        with self.database.transaction() as db:
            return (
                db.execute(
                    "SELECT 1 FROM web_libraries WHERE service_key=%s AND library_id=%s",
                    (self.service_key, key),
                ).fetchone()
                is not None
            )

    def __getitem__(self, key: str) -> LibraryRuntime:
        if key not in self:
            raise KeyError(key)
        return self.load(key)

    def create(self, actor: Principal, name: str, request_id: str) -> dict[str, Any]:
        name = name.strip()
        if (
            not 1 <= len(name) <= 100
            or any(ord(char) < 32 or ord(char) == 127 for char in name)
            or not re.fullmatch(r"[0-9a-f]{32}", request_id)
        ):
            raise ImportErrorResponse("invalid_library")
        library_id = "library-" + request_id
        with self.database.transaction() as db:
            require_session(db, actor, admin=True)
            inserted = db.execute(
                "INSERT INTO libraries (id,name,all_users) VALUES (%s,%s,false) "
                "ON CONFLICT DO NOTHING RETURNING id",
                (library_id, name),
            ).fetchone()
            if inserted is None:
                existing = db.execute(
                    "SELECT l.name,w.service_key,w.created_by,w.request_id "
                    "FROM libraries l JOIN web_libraries w ON w.library_id=l.id WHERE l.id=%s",
                    (library_id,),
                ).fetchone()
                if existing != {
                    "name": name,
                    "service_key": self.service_key,
                    "created_by": actor.id,
                    "request_id": request_id,
                }:
                    raise ImportErrorResponse("library_creation_conflict", 409)
                return {"id": library_id, "name": name}
            db.execute(
                "INSERT INTO web_libraries (library_id,service_key,created_by,request_id) "
                "VALUES (%s,%s,%s,%s)",
                (library_id, self.service_key, actor.id, request_id),
            )
            db.execute("INSERT INTO library_members VALUES (%s,%s)", (actor.id, library_id))
            AuditEvent(
                "library.create", "library", request_id, library_id, actor.id, library_id=library_id
            ).write(db)
        return {"id": library_id, "name": name}
