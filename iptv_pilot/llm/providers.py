from __future__ import annotations

import json
from abc import ABC, abstractmethod

from openai import OpenAI

from iptv_pilot.settings import load_llm

SYSTEM_PROMPT = """你是电视节目摘要助手。仅根据给定转录生成简体中文 JSON，不添加转录中没有的事实。
输出必须是对象：summary_text 为 80-150 字；key_points 为 3-5 条字符串；entities 为实体字符串数组；follow_up 为跟进建议字符串。"""


class LLMProvider(ABC):
    @abstractmethod
    def summarize(self, transcript: str) -> dict:
        raise NotImplementedError

    def complete_json(self, system_prompt: str, payload: dict | str, *, temperature: float = 0.2) -> dict:
        """Send a system prompt and payload and return a parsed JSON object."""
        raise NotImplementedError


def _parse_json_object(content: str) -> dict:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    parsed = json.loads(text or "{}")
    if not isinstance(parsed, dict):
        raise ValueError("LLM response must be a JSON object")
    return parsed


def extract_usage(response) -> dict[str, int]:
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    if hasattr(usage, "model_dump"):
        raw = usage.model_dump()
    elif isinstance(usage, dict):
        raw = usage
    else:
        return {}
    prompt_tokens = int(raw.get("prompt_tokens") or 0)
    completion_tokens = int(raw.get("completion_tokens") or 0)
    total_tokens = int(raw.get("total_tokens") or (prompt_tokens + completion_tokens))
    prompt_details = raw.get("prompt_tokens_details") or {}
    completion_details = raw.get("completion_tokens_details") or {}
    cached_tokens = int(prompt_details.get("cached_tokens") or 0)
    reasoning_tokens = int(completion_details.get("reasoning_tokens") or 0)
    if reasoning_tokens == 0 and total_tokens > prompt_tokens + completion_tokens:
        reasoning_tokens = total_tokens - prompt_tokens - completion_tokens
    return {
        "calls": 1,
        "prompt_tokens": prompt_tokens,
        "cached_prompt_tokens": cached_tokens,
        "uncached_prompt_tokens": max(0, prompt_tokens - cached_tokens),
        "completion_tokens": completion_tokens,
        "reasoning_tokens": reasoning_tokens,
        "total_tokens": total_tokens,
    }


def _format_compact_grounded_payload(payload: dict) -> tuple[str, dict[str, str], set[str]]:
    segments = payload.get("segments") or []
    idx_to_id = {str(i): str(seg["id"]) for i, seg in enumerate(segments)}
    known_ids = {str(seg["id"]) for seg in segments}
    sections: list[str] = []
    if payload.get("notes"):
        sections.append(
            "【分段笔记】\n" + json.dumps(payload["notes"], ensure_ascii=False)
        )
    if payload.get("screen_texts"):
        sections.append(
            "【画面字幕参考】\n" + "\n".join(str(item) for item in payload["screen_texts"])
        )
    lines = [f"{i}|{seg['text']}" for i, seg in enumerate(segments)]
    sections.append("【转录原文（编号|原文）】\n" + "\n".join(lines))
    return "\n\n".join(sections), idx_to_id, known_ids


class OpenAICompatibleProvider(LLMProvider):
    def __init__(self, api_key: str, base_url: str | None, model: str, *, reasoning_effort: str | None = None, timeout: float = 90):
        if not api_key:
            raise RuntimeError("LLM API key is empty")
        effort = (reasoning_effort or "").strip().lower() or None
        if effort not in {None, "none", "minimal", "low", "medium", "high", "xhigh", "max"}:
            raise ValueError("LLM_REASONING_EFFORT must be empty, none, minimal, low, medium, high, xhigh or max")
        self.reasoning_effort = effort
        self.last_usage: dict[str, int] | None = None
        self.client = OpenAI(
            api_key=api_key,
            base_url=base_url or None,
            timeout=float(timeout),
            max_retries=2,
        )
        self.model = model

    def complete_json(self, system_prompt: str, payload: dict | str, *, temperature: float = 0.2) -> dict:
        self.last_usage = None
        content = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
        response = self.client.chat.completions.create(
            model=self.model,
            temperature=temperature,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": content},
            ],
            **({"reasoning_effort": self.reasoning_effort} if self.reasoning_effort else {}),
        )
        self.last_usage = extract_usage(response) or None
        return _parse_json_object(response.choices[0].message.content or "{}")

    def summarize(self, transcript: str) -> dict:
        return self._summarize(transcript, SYSTEM_PROMPT)

    def summarize_grounded(self, payload: dict) -> dict:
        prompt = (
            SYSTEM_PROMPT
            + "\n输入中的转录文本每行格式为「编号|原文」（编号为非负整数），并可能附带分段笔记。"
            + "增加 evidence 数组：每项包含 point_index（要点从0起）、segment_id（必须是对应行的整数编号或编号字符串）、quote（该行原文的连续摘录，逐字一致）。"
            + "每条要点应有1-3条证据。只能引用输入中存在的编号，不能把笔记当原文，不能编造证据。没有依据的内容不要写入要点。"
        )
        if payload.get("screen_texts"):
            prompt += (
                "\n输入中的【画面字幕参考】（screen_texts）来自同时间窗口的画面字幕、标题或嘉宾名牌。"
                "当转录（segments）出现明显语音同音/近音错字（如人名、地名、机构、公司、型号或专业术语）且 screen_texts 中有读音相近、语义吻合的标准写法时，"
                "必须在 summary_text、key_points 和 entities 中统一采用 screen_texts 的规范写法；"
                "若 screen_texts 本身存在残缺或识别错字（不如转写通顺准确），则忽略该错字并保留正确写法。"
                "严禁引入 segments 中没有提及的新事实、新事件、广告或无关滚动新闻；"
                "evidence.segment_id 和 quote 仍必须严格逐字引用 segments 原文（保留原文错字，不要改写 quote）。"
            )
            if payload.get("notes"):
                prompt += "\n归并多段笔记时，保留笔记中已依据 screen_texts 校对后的规范专名写法，勿因原文 quote 中的语音错字回退为错别字；但 evidence.quote 仍须逐字取自输入 segments 原文。"
        user_content, idx_to_id, known_ids = _format_compact_grounded_payload(payload)
        result = self._summarize(user_content, prompt)
        mapped_evidence = []
        for item in result.get("evidence") or []:
            if not isinstance(item, dict):
                continue
            raw_sid = item.get("segment_id")
            key = str(raw_sid).strip() if raw_sid is not None else ""
            if key in idx_to_id:
                mapped_evidence.append({**item, "segment_id": idx_to_id[key]})
            elif key in known_ids:
                mapped_evidence.append({**item, "segment_id": key})
            else:
                mapped_evidence.append(item)
        if "evidence" in result:
            result["evidence"] = mapped_evidence
        return result

    def _summarize(self, transcript: str, prompt: str) -> dict:
        result = self.complete_json(prompt, transcript, temperature=0.2)
        if "follow_up" in result:
            follow_up = result["follow_up"]
            if follow_up is None:
                result["follow_up"] = ""
            elif isinstance(follow_up, list) and all(isinstance(item, str) for item in follow_up):
                result["follow_up"] = "\n".join(follow_up)
        validate_summary(result)
        return result


class MockProvider(LLMProvider):
    def complete_json(self, system_prompt: str, payload: dict | str, *, temperature: float = 0.2) -> dict:
        del system_prompt, payload, temperature
        return {"mock": True}

    def summarize_grounded(self, payload: dict) -> dict:
        source = payload["segments"][0] if payload["segments"] else {"id": "", "text": ""}
        result = self.summarize(source["text"])
        result["evidence"] = [{"point_index": 0, "segment_id": source["id"], "quote": source["text"][:120]}]
        return result

    def summarize(self, transcript: str) -> dict:
        preview = transcript.strip().replace("\n", " ")[:120]
        return {
            "summary_text": f"冒烟测试摘要：{preview}",
            "key_points": ["LLM_PROVIDER=mock，仅用于验证处理链路"],
            "entities": [],
            "follow_up": "配置真实 LLM Provider 后重新生成摘要。",
        }


def validate_summary(value: dict) -> None:
    required = {"summary_text", "key_points", "entities", "follow_up"}
    missing = required.difference(value)
    if missing:
        raise ValueError(f"LLM result missing fields: {sorted(missing)}")
    if not isinstance(value["key_points"], list) or not isinstance(value["entities"], list):
        raise ValueError("key_points and entities must be arrays")
    if not isinstance(value["summary_text"], str) or not value["summary_text"].strip():
        raise ValueError("summary_text must be a non-empty string")
    if not isinstance(value["follow_up"], str):
        raise ValueError("follow_up must be a string")


def create_provider(database=None) -> LLMProvider:
    from iptv_pilot.settings.catalog import apply_outbound_proxy

    apply_outbound_proxy(database)
    config = load_llm(database)
    provider = config["provider"]
    model = config["model"]
    effort = config["reasoning_effort"] or None
    timeout = config["timeout_seconds"]
    if provider == "mock":
        return MockProvider()
    if provider == "ark":
        return OpenAICompatibleProvider(
            config["ark_api_key"], config["ark_base_url"], model,
            reasoning_effort=effort, timeout=timeout,
        )
    if provider == "openai":
        return OpenAICompatibleProvider(
            config["openai_api_key"], config["openai_base_url"] or None, model,
            reasoning_effort=effort, timeout=timeout,
        )
    if provider == "custom":
        return OpenAICompatibleProvider(
            config["api_key"], config["base_url"] or None, model,
            reasoning_effort=effort, timeout=timeout,
        )
    raise RuntimeError(f"unsupported LLM_PROVIDER={provider}")
