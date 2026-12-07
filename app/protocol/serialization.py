# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import uuid
import json
from collections.abc import Callable, AsyncGenerator

from app.protocol.event import StepStatus
from app.protocol.custom import Custom
from app.protocol.lifecycle import RunStarted, RunFinished, StepStarted, StepFinished
from app.protocol.text import TextStart, TextContent, TextEnd
from app.utils.date_utils import get_current_timestamp_ms

def generate_run_started_event(title: str, session_id, message_id, reasoning: bool = True):
    return RunStarted(
        title=title,
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        external={"reasoning": reasoning},
    ).model_dump_json()

def generate_run_finished_event(session_id, message_id, total_tokens: int = 0):
    return RunFinished(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        total_token=total_tokens,
        external={"reasoning": True}
    ).model_dump_json()

def generate_step_started_event(session_id, message_id, step_id: str, title: str, description: str):
    return StepStarted(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        stepId=step_id, title=title,
        description=description
    ).model_dump_json()

def generate_step_finished_event(session_id, message_id, step_id: str, step_status = StepStatus.Success):
    return StepFinished(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        stepId=step_id,
        description="",
        stepStatus=step_status
    ).model_dump_json()

def generate_text_start_event(session_id, message_id, name = ""):
    return TextStart(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(), name=name
    ).model_dump_json()

def generate_text_end_event(session_id, message_id, name = ""):
    return TextEnd(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(), name=name
    ).model_dump_json()

def generate_text_event(content, message_id, message_name, session_id, references: list | None = None):
    external = {"references": references} if references else None

    text_start_event = TextStart(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        name=message_name,
        external=external
    ).model_dump_json()
    text_content_event = TextContent(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        name=message_name,
        delta=content
    ).model_dump_json()
    text_end_event = TextEnd(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        name=message_name
    ).model_dump_json()
    yield text_start_event
    yield text_content_event
    yield text_end_event

def generate_custom_event(event_type, content, message_id, message_name, session_id,
                          streaming_mode=False, step_id="", external: dict = None, event_id: str = None):
    form_event = Custom(
        threadId=session_id,
        runId=message_id,
        messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        # 流式更新的时候，需要stepId
        # Streaming updates require stepId.
        stepId=step_id,
        id=event_id or f"custom_{uuid.uuid4()}",
        name=message_name,
        delta={
            # 表格是否流式的，流式表格可以更新
            # Whether the table supports streaming; streaming tables can be updated.
            "streaming_mode": streaming_mode,
            "type": event_type,
            "content": content
        },
        external = external
    ).model_dump_json()
    yield form_event

def generate_custom_answer(event_type, content, message_id, message_name, session_id, total_tokens: int = 0):
    yield RunStarted(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        external={"reasoning": False}
    ).model_dump_json()

    for event in generate_custom_event(event_type, content, message_id, message_name, session_id):
        yield event

    yield RunFinished(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        total_token=total_tokens
    ).model_dump_json()

def generate_text_answer(content, message_id, message_name, session_id, total_tokens: int = 0):
    yield RunStarted(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        external={"reasoning": False}
    ).model_dump_json()

    for event in generate_text_event(content, message_id, message_name, session_id):
        yield event

    yield RunFinished(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        total_token=total_tokens
    ).model_dump_json()


async def generate_text_event_from_producer(producer: Callable[[], AsyncGenerator[str, None]], message_id, message_name, session_id, references: list | None = None):
    external = {"references": references} if references else None
    yield TextStart(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        name=message_name,
        external=external
    ).model_dump_json()

    async for chunk in producer():
        yield TextContent(
            threadId=session_id, runId=message_id, messageId=message_id,
            timestamp=get_current_timestamp_ms(),
            name=message_name,
            delta=chunk
        ).model_dump_json()

    yield TextEnd(
        threadId=session_id, runId=message_id, messageId=message_id,
        timestamp=get_current_timestamp_ms(),
        name=message_name
    ).model_dump_json()

async def generate_text_answer_from_producer(producer: Callable[[], AsyncGenerator[str, None]], message_id, message_name, session_id, run_as_task: bool = False, total_tokens: int = 0):
    yield RunStarted(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        external={"reasoning": run_as_task}
    ).model_dump_json()

    async for event in generate_text_event_from_producer(producer, message_id, message_name, session_id):
        yield event

    yield RunFinished(
        threadId=session_id, runId=message_id, timestamp=get_current_timestamp_ms(),
        total_token=total_tokens
    ).model_dump_json()


def merge_text_events(events: list[str]) -> list[str]:
    result: list[str] = []
    accumulated_deltas: list[str] = []
    accumulated_event: dict | None = None

    for raw_event in events:
        parsed = json.loads(raw_event)

        if parsed.get("type") == "TEXT_MESSAGE_CONTENT":
            if accumulated_event is not None and accumulated_event.get("name") == parsed.get("name"):
                accumulated_deltas.append(parsed.get("delta", ""))
            else:
                if accumulated_event is not None:
                    accumulated_event["delta"] = "".join(accumulated_deltas)
                    result.append(json.dumps(accumulated_event, ensure_ascii=False))
                accumulated_event = parsed
                accumulated_deltas = [parsed.get("delta", "")]
        else:
            if accumulated_event is not None:
                accumulated_event["delta"] = "".join(accumulated_deltas)
                result.append(json.dumps(accumulated_event, ensure_ascii=False))
                accumulated_event = None
                accumulated_deltas = []
            result.append(raw_event)

    if accumulated_event is not None:
        accumulated_event["delta"] = "".join(accumulated_deltas)
        result.append(json.dumps(accumulated_event, ensure_ascii=False))

    return result
