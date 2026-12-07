# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Optional, Literal

from pydantic import Field

from app.protocol.event import Event, StepStatus


class RunStarted(Event):
    """运行开始事件类，继承自 Event
    {
      "type": "RUN_STARTED",
      "timestamp": 1703123456789,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "external": {
        "source": "user_input",
        "priority": "high"
      }
    }

    Run-start event extending Event; external can carry source and priority.
    """
    type: Literal['RUN_STARTED'] = Field(default='RUN_STARTED',
                                         description="事件类型，固定为 'RUN_STARTED'")
    title: Optional[str] = Field(default="", description="开始事件的说明")


class RunFinished(Event):
    """运行完成事件类，继承自 Event
    {
      "type": "RUN_FINISHED",
      "timestamp": 1703123457890,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "external": {
        "duration": 1101,
        "status": "success",
        "output_tokens": 150
      }
    }

    Run-completion event extending Event; external can carry duration, status and output token
    count.
    """
    type: Literal['RUN_FINISHED'] = Field(default='RUN_FINISHED',
                                          description="事件类型，固定为 'RUN_FINISHED'")
    total_token: int = Field(default=0, description="本轮对话消耗的总Token")


class RunError(Event):
    """运行错误事件类，继承自 Event
    {
      "type": "RUN_ERROR",
      "timestamp": 1703123458000,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "message": "Tool execution failed: API rate limit exceeded",
      "error": 429,
      "external": {
        "tool_name": "web_search",
        "retry_count": 3,
        "error_category": "rate_limit"
      }
    }

    Run-error event extending Event; message describes the failure, error carries its code and
    external provides tool/retry/category details.
    """
    type: Literal['RUN_ERROR'] = Field(default='RUN_ERROR',
                                       description="事件类型，固定为 'RUN_ERROR'")
    message: str = Field(description="错误消息描述")
    error: Optional[int] = Field(default=None, description="可选的错误代码")


class StepStarted(Event):
    """步骤开始事件类，继承自 Event
    {
      "type": "STEP_STARTED",
      "timestamp": 1703123456789,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "stepId": "step_ghi789",
      "title": "数据预处理",
      "description": "对输入数据进行清洗和格式化处理",
      "external": {
        "input_size": 1000,
        "processing_method": "normalization"
      }
    }

    Step-start event extending Event; title and description explain the step, with optional
    input size and processing method in external.
    """
    type: Literal['STEP_STARTED'] = Field(default='STEP_STARTED',
                                          description="事件类型，固定为 'STEP_STARTED'")
    title: str = Field(description="步骤的标题")
    description: str = Field(description="步骤的描述信息")


class StepFinished(Event):
    """步骤完成事件类，继承自 Event
    {
      "type": "STEP_FINISHED",
      "timestamp": 1703123457890,
      "threadId": "thread_abc123",
      "runId": "run_def456",
      "stepId": "step_ghi789",
      "stepStatus": "Success",
      "external": {
        "execution_time": 1500,
        "result_summary": "Data processing completed successfully"
      }
    }

    Step-completion event extending Event; stepStatus reports the outcome, with execution time
    and result summary in external.
    """
    type: Literal['STEP_FINISHED'] = Field(default='STEP_FINISHED',
                                           description="事件类型，固定为 'STEP_FINISHED'")
    stepStatus: StepStatus = Field(description="步骤执行状态，可选值为 Processing、Success、Error")
    description: str = Field(description="步骤的描述信息")
