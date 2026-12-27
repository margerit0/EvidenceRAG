"""Compose an investigation over immutable, authorized library runtimes."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import replace

from zhrag.access_control import check_access
from zhrag.identity import Principal
from zhrag.investigation_executor import InvestigationProfile
from zhrag.investigation_store import RunConflict, fingerprint, json_text
from zhrag.retrieval.online import OnlineRetrievalResult, OnlineRetriever, RankedPassage
from zhrag.service.access import LibraryRuntime, SharedService

PREFIX = "all-libraries:"


def select_all(shared: SharedService, actor: Principal) -> dict[str, LibraryRuntime]:
    libraries = {}
    for item in shared.identity.visible_libraries(actor):
        if item["id"] not in shared.libraries:
            continue
        runtime = shared.select(actor, item["id"], allow_unpublished=True)
        if runtime.version is not None or shared.current_runtime is None:
            libraries[item["id"]] = runtime
    if not libraries:
        raise RunConflict("no_published_libraries", 409)
    return libraries


class LibraryRetriever:
    def __init__(
        self,
        libraries: Mapping[str, LibraryRuntime],
        *,
        configure: Callable[[OnlineRetriever], OnlineRetriever] | None = None,
    ):
        self.libraries = dict(sorted(libraries.items()))
        self.retrievers = {
            key: configure(item.retriever) if configure else item.retriever
            for key, item in self.libraries.items()
        }

    def retrieve(self, query: str) -> OnlineRetrievalResult:
        results = []
        candidates: list[tuple[str, RankedPassage]] = []
        profiles = {
            (item.settings.rerank_enabled, item.settings.rerank_profile)
            for item in self.retrievers.values()
        }
        compare_scores = len(profiles) == 1 and next(iter(profiles))[0]
        for library_id, runtime in self.libraries.items():
            check_access()
            result = self.retrievers[library_id].retrieve(query)
            results.append(result)
            for row in result.passages:
                passage = row.passage
                candidates.append(
                    (
                        library_id,
                        replace(
                            row,
                            passage=replace(
                                passage,
                                doc_id=f"{library_id}:{passage.doc_id}",
                                metadata={
                                    **passage.metadata,
                                    "investigation_library_id": library_id,
                                    "investigation_library_release": runtime.version,
                                    "investigation_doc_id": passage.doc_id,
                                },
                            ),
                        ),
                    )
                )
        candidates.sort(
            key=lambda item: (
                -item[1].rerank_score if compare_scores else 0,
                item[1].rank,
                item[0],
                item[1].passage.doc_id,
            )
        )
        # Keep each library's best candidate so one library cannot hide all others.
        limit = max(len(self.libraries), next(iter(self.retrievers.values())).settings.output_limit)
        best: dict[str, RankedPassage] = {}
        for library_id, row in candidates:
            best.setdefault(library_id, row)
        extra = limit - len(best)
        selected = []
        for library_id, row in candidates:
            if row is best[library_id]:
                selected.append(row)
            elif extra:
                selected.append(row)
                extra -= 1
        check_access()
        return replace(
            results[0],
            passages=tuple(replace(row, rank=index + 1) for index, row in enumerate(selected)),
        )


def all_library_profile(libraries: Mapping[str, LibraryRuntime]) -> InvestigationProfile:
    libraries = dict(sorted(libraries.items()))
    scopes = {key: (item.snapshot, item.version) for key, item in libraries.items()}
    snapshot = PREFIX + json_text(scopes)
    retriever = LibraryRetriever(libraries)
    first = next(iter(libraries.values()))
    models = {
        model: replace(agent, retriever=retriever, retrieval_identity=fingerprint(snapshot))
        for model, agent in first.models.items()
        if all(model in item.models for item in libraries.values())
    }
    return InvestigationProfile(snapshot, models, libraries=scopes)


def historical_profile(
    shared: SharedService, library_id: str, version: str | None, snapshot: str
) -> InvestigationProfile:
    def runtime(key: str, release: str | None, identity: str) -> LibraryRuntime:
        if shared.historical_runtime:
            return shared.historical_runtime(key, release, identity)
        return shared.libraries[key]

    if snapshot.startswith(PREFIX):
        scopes = json.loads(snapshot.removeprefix(PREFIX))
        return all_library_profile(
            {key: runtime(key, value[1], value[0]) for key, value in scopes.items()}
        )
    selected = runtime(library_id, version, snapshot)
    return InvestigationProfile(selected.snapshot, selected.models, selected.version)
