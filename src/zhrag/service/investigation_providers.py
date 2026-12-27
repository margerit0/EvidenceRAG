"""Use SiliconFlow clients with the published index and investigation prompts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace

from zhrag.agent import DocumentAgent
from zhrag.investigation_executor import GenerationProvider
from zhrag.investigation_store import fingerprint
from zhrag.providers.answering import ChatAnswerGenerator
from zhrag.providers.chat import ChatConfig
from zhrag.providers.embedding import EmbeddingClient, resolve_embeddings_url
from zhrag.providers.rerank import RerankClient
from zhrag.retrieval.adapters import DenseQueryAdapter, RerankAdapter
from zhrag.retrieval.online import OnlineRetriever
from zhrag.service.investigation_scope import LibraryRetriever

SILICONFLOW_BASE_URL = "https://api.siliconflow.cn/v1"
SILICONFLOW_RERANK_MODEL = "Qwen/Qwen3-Reranker-8B"
SILICONFLOW_DEEPSEEK_MODEL = "deepseek-ai/DeepSeek-V4.1-Flash"


def siliconflow_generation_provider(api_key: str) -> GenerationProvider:
    config = ChatConfig(api_key, SILICONFLOW_BASE_URL, SILICONFLOW_DEEPSEEK_MODEL)

    def select(agent: DocumentAgent) -> DocumentAgent:
        generator = agent.generator
        if not isinstance(generator, ChatAnswerGenerator):
            raise TypeError("SiliconFlow requires a chat generator")
        # Use the provider's default thinking configuration for this chat model.
        return replace(agent, generator=replace(generator, config=config, reasoning_effort=None))

    return GenerationProvider("硅基流动", "DeepSeek V4.1 Flash 1214", select)


def siliconflow_provider(api_key: str) -> Callable[[DocumentAgent], DocumentAgent]:
    def configure(retriever: OnlineRetriever) -> OnlineRetriever:
        dense = retriever.dense_encoder
        if not isinstance(dense, DenseQueryAdapter) or not isinstance(
            dense.client, EmbeddingClient
        ):
            raise ValueError("SiliconFlow requires a live embedding client")
        embedding_config = replace(
            dense.client.config, url=resolve_embeddings_url(SILICONFLOW_BASE_URL), key=api_key
        )
        embedding = replace(dense, client=replace(dense.client, config=embedding_config))

        reranker = retriever.reranker
        rerank_endpoint = None
        if retriever.settings.rerank_enabled:
            if not isinstance(reranker, RerankAdapter):
                raise ValueError("SiliconFlow requires a live rerank client")
            config = replace(
                reranker.client.config,
                api_key=api_key,
                base_url=SILICONFLOW_BASE_URL,
                model=SILICONFLOW_RERANK_MODEL,
            )
            rerank_endpoint = config.endpoint
            http = replace(reranker.client.http, url=rerank_endpoint, key=api_key)
            reranker = replace(reranker, client=RerankClient(config, http))

        return replace(
            retriever,
            dense_encoder=embedding,
            reranker=reranker,
            configuration_fingerprint=fingerprint(
                {
                    "base": retriever.configuration_fingerprint,
                    "provider": "siliconflow",
                    "embedding_url": embedding_config.url,
                    "rerank_url": rerank_endpoint,
                    "rerank_model": SILICONFLOW_RERANK_MODEL if rerank_endpoint else None,
                }
            ),
        )

    def select(agent: DocumentAgent) -> DocumentAgent:
        retriever = agent.retriever
        if isinstance(retriever, LibraryRetriever):
            selected = LibraryRetriever(retriever.libraries, configure=configure)
            identities = {
                key: item.configuration_fingerprint for key, item in selected.retrievers.items()
            }
            return replace(
                agent,
                retriever=selected,
                retrieval_identity=fingerprint([agent.retrieval_identity, identities]),
            )
        if not isinstance(retriever, OnlineRetriever):
            raise ValueError("SiliconFlow requires an online retriever")
        configured = configure(retriever)
        return replace(
            agent,
            retriever=configured,
            retrieval_identity=fingerprint(
                [agent.retrieval_identity, configured.configuration_fingerprint]
            ),
        )

    return select
