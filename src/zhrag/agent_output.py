"""Fixed validation feedback for bounded ordinary-investigation regeneration."""

from enum import StrEnum

from zhrag.answering import AnswerValidationReason

OUTPUT_CORRECTION_CONTRACT = "ordinary-output-correction-v1"
MAX_OUTPUT_RETRIES = 2
OUTPUT_VALIDATION_PROMPT = """
如果输入含 output_validation，上次输出未通过校验且未被执行或发布。
按其中固定的 reason 和 guidance 纠正，结合现有问题、证据及剩余预算重新选择一个合法动作。
只输出完整的 JSON 动作，不解释错误，不返回先前正文，不增加工具或放宽引用规则。
"""


class ActionValidationReason(StrEnum):
    REPLY_TYPE = "reply_type"
    REPLY_SIZE = "reply_size"
    INVALID_UNICODE = "invalid_unicode"
    JSON_SYNTAX = "json_syntax"
    JSON_DUPLICATE_KEY = "json_duplicate_key"
    JSON_NONFINITE = "json_nonfinite"
    JSON_DEPTH = "json_depth"
    ACTION_OBJECT = "action_object"
    ACTION_SCHEMA = "action_schema"
    ACTION_TEXT = "action_text"
    ACTION_INTENT = "action_intent"
    CANDIDATE_IDS = "candidate_ids"
    PREVIEW = "clarification_preview"
    EVIDENCE_ID = "evidence_id"
    ANSWER_WRAPPER = "answer_wrapper"


class ActionValidationError(ValueError):
    def __init__(self, reason: ActionValidationReason):
        self.reason = reason
        super().__init__("invalid_action")


type ValidationReason = ActionValidationReason | AnswerValidationReason

OUTPUT_GUIDANCE = {
    "answer_wrapper": (
        "答案动作必须含 answer 对象，将 answerable 和 blocks 放入 answer 内，不能放在顶层。"
    ),
    "action_schema": "仅使用规定的动作及字段，删除额外字段，补齐该动作的必需字段。",
    "action_intent": "首次动作必须包含 intent，值只能为 missing_topic、open 或 proceed。",
    "action_text": "query 或 question 必须是非空字符串，并遵守动作规定的长度上限。",
    "action_object": "只输出一个 JSON 对象，不输出数组、字符串或 null。",
    "evidence_id": "evidence_id 必须为现有候选的正整数编号，不能为字符串、浮点数或布尔值。",
    "candidate_ids": "候选编号必须为不重复的正整数数组，遵守数量上限并仅使用现有候选。",
    "clarification_preview": (
        "概览须为一至三项，每项仅含 label、summary、candidate_ids，并遵守长度和编号规则。"
    ),
    "json_syntax": "只输出合法 JSON，不加 Markdown 围栏、解释文字或其他正文。",
    "json_duplicate_key": "每个 JSON 对象内的字段名必须唯一，不重复任何键。",
    "json_nonfinite": "仅使用合法且有限的 JSON 数值，不使用 NaN 或 Infinity。",
    "answer_object": "answer 必须是 JSON 对象，不是 JSON 字符串。",
    "answer_missing_field": "answer 必须包含 answerable 布尔值和 blocks 数组。",
    "answer_extra_field": "answer 内只允许 answerable 和 blocks，删除其他字段。",
    "answerable_type": "answerable 必须是 JSON 布尔值 true 或 false。",
    "blocks_type": "blocks 必须是 JSON 数组。",
    "block_missing_field": "每个答案段落必须含非空 text 字符串和 citations 整数数组。",
    "block_extra_field": "答案段落只允许 text 和 citations 两个字段。",
    "citation_unread": "只能引用 evidence 中已读的整数编号；需要其他证据时先读取相应候选。",
    "no_read_evidence": "没有已读证据时不能回答，先读取相关候选，不能引用候选摘要。",
    "citation_type": "citations 的每个编号必须为整数，不能为字符串、浮点数或布尔值。",
    "citation_duplicate": "同一段落的 citations 中不得出现重复编号。",
    "inline_citation": "引用编号仅写在 citations 数组中，text 中不得写内联引用标记。",
}


def validation_guidance(reason: ValidationReason) -> str:
    return OUTPUT_GUIDANCE.get(
        reason.value,
        "重新输出符合动作和答案合同的完整 JSON，遵守类型、长度、段落数量及已读引用要求。",
    )
