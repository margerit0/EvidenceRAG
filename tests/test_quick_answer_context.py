"""Synthetic single-library context selection, without network or database access."""

import json

import pytest

from test_answering import FakeGenerator, ranked
from zhrag.answering import Answerer
from zhrag.service.app import QUERY_MAX_LENGTH, _follow_up_search
from zhrag.service.quick_answers import relevant_history

BACKUP = ("TiDB 如何做备份？", "使用合成备份工具。")
LEAVE = ("员工如何申请年假？", "填写申请表。")


@pytest.mark.parametrize(
    "query",
    [
        "员工如何申请年假？",
        "年假怎么申请呢？",
        "天气",
        "介绍 TiDB",
        "IT 部门的值班安排",
        "换个话题，介绍一下考勤制度",
        "MySQL 和 TiDB 有什么区别？",
    ],
)
def test_standalone_questions_do_not_import_old_turns(query: str) -> None:
    assert relevant_history(query, (BACKUP,)) == ()


@pytest.mark.parametrize(
    "query",
    [
        "那怎么恢复呢？",
        "这个操作有什么风险？",
        "MySQL 也可以吗？",
        "两个方案有什么区别？",
        "换个简单点的解释",
        "它每周哪天执行？",
        "第二种呢？",
    ],
)
def test_follow_ups_stop_at_the_last_topic_change(query: str) -> None:
    assert relevant_history(query, (LEAVE, BACKUP)) == (BACKUP,)
    assert relevant_history(query, ()) == ()


def test_history_budget_keeps_question_and_latest_answer_excerpt_only() -> None:
    follow_up = ("它有几种模式？", "甲" * 200)
    history = relevant_history("第二种呢？", (LEAVE, BACKUP, follow_up))
    assert history == (BACKUP, follow_up)
    search = _follow_up_search("第二种呢？", history)
    assert search.splitlines() == ["第二种呢？", BACKUP[0], follow_up[0], "甲" * 150]
    for size in (QUERY_MAX_LENGTH - 5, QUERY_MAX_LENGTH - 1, QUERY_MAX_LENGTH):
        question = "它" * size
        bounded = _follow_up_search(question, history)
        assert bounded.startswith(question) and len(bounded) <= QUERY_MAX_LENGTH


def test_follow_up_prompt_has_stable_history_prefix_and_only_current_evidence() -> None:
    generator = FakeGenerator()
    answerer = Answerer(generator)
    for query in ("怎么恢复？", "它支持哪些格式？"):
        answerer.answer(query, [ranked("本轮证据")], history=(BACKUP,))
    assert len(generator.calls) == 2
    first, second = generator.calls
    assert first[0] == second[0]
    assert (
        first[1].split('"question":"怎么恢复？"')[0]
        == second[1].split('"question":"它支持哪些格式？"')[0]
    )
    prompt = json.loads(first[1])
    assert list(prompt) == ["conversation", "question", "evidence"]
    assert prompt["evidence"][0]["text"] == "本轮证据"
