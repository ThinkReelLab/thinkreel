# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

from typing import Optional, Literal, Union

from pydantic import Field, BaseModel

from app.protocol.event import Event

# 定义子类型枚举
# Define subtype enumeration.
CodeArtifactSubType = Literal['javascript', 'css', 'html', 'typescript']
LarkOfficeArtifactSubType = Literal['doc', 'docx', 'wiki', 'sheet', 'bitable']
ImageArtifactSubType = Literal['url', 'base64']


class ArtifactStart(Event):
    """当开始传输文件时触发的事件。
    {
      "type": "ARTIFACT_START",
      "threadId": "thread_123",
      "runId": "run_456",
      "stepId": "step_789",
      "timestamp": 1703123456789,
      "parentMessageId": "msg_abc123",
      "external": {
        "file_count": 3,
        "total_size": 1024000
      }
    }

    Event emitted when file transfer starts; the example shows file count and total size in
    external.
    """

    type: Literal['ARTIFACT_START'] = Field(
        default='ARTIFACT_START',
        description="事件类型，固定为 'ARTIFACT_START'"
    )
    parentMessageId: Optional[str] = Field(
        default=None,
        description="可选的父消息ID"
    )


class Artifact(BaseModel):
    """文件对象，包含完整的文件信息

    支持的文件类型：
    - code: 代码文件 (javascript, css, html, typescript) - 使用 code 字段
    - file: 通用文件 - 使用 url 字段
    - lark-office: 飞书办公文档 (doc, docx, wiki, sheet, bitable) - 使用 url 和 lark_token 字段
    - image: 图片文件 (url, base64) - 使用 url (url) 或 content (base64) 字段
    - markdown: Markdown 文档 - 使用 content 字段

    File object containing complete file information.

    Supported types:
    - code: JavaScript, CSS, HTML or TypeScript; use code.
    - file: General file; use url.
    - lark-office: Feishu doc/docx/wiki/sheet/bitable; use url and lark_token.
    - image: URL or base64 image; use url or content respectively.
    - markdown: Markdown document; use content.
    """

    id: str = Field(description="文件唯一标识符，必填")
    name: str = Field(description="文件名，必填")
    contentType: Literal['code', 'file', 'lark-office', 'image', 'markdown'] = Field(
        description="文件内容类型，必填"
    )
    subType: Union[CodeArtifactSubType, LarkOfficeArtifactSubType, ImageArtifactSubType] = Field(
        description="文件子类型，必填"
    )
    lark_token: Optional[str] = Field(
        default=None,
        description="飞书文档访问令牌（仅当 contentType 为 'lark-office' 时）"
    )
    code: Optional[str] = Field(
        default=None,
        description="代码内容（仅当 contentType 为 'code' 时）"
    )
    url: Optional[str] = Field(
        default=None,
        description="文件URL（仅当 contentType 为 'file' 或 contentType 为 'image' 且 subType 为 'url' 时）"
    )
    content: Optional[str] = Field(
        default=None,
        description="内容（仅当 contentType 为 'markdown' 或 contentType 为 'image' 且 subType 为 'base64' 时）"
    )


class ArtifactContent(Event):
    """文件内容事件
        当传输文件内容时触发的事件
        {
          "type": "ARTIFACT_CONTENT",
          "threadId": "thread_123",
          "runId": "run_456",
          "stepId": "step_789",
          "timestamp": 1703123456790,
          "delta": {
            "id": "file_004",
            "name": "README.md",
            "contentType": "markdown",
            "subType": "markdown",
            "content": "# 项目说明

    这是一个示例项目..."
          }
        }

        字段说明：
        - type: 事件类型，固定为 'ARTIFACT_CONTENT'，必填
        - threadId: 线程ID，必填（继承自 Event）
        - runId: 运行ID，必填（继承自 Event）
        - stepId: 步骤ID，可选（继承自 Event）
        - timestamp: 事件发生的时间戳（毫秒），必填（继承自 Event）
        - parentMessageId: 可选的父消息ID，可选
        - delta: 文件对象，包含完整的文件信息，必填
        - external: 可选的扩展字段，用于存储额外的自定义数据，可选（继承自 Event）

    File content event emitted while transferring file content; see the payload example above.

    Fields:
    - type: Required, fixed to ARTIFACT_CONTENT.
    - threadId: Required thread ID inherited from Event.
    - runId: Required run ID inherited from Event.
    - stepId: Optional step ID inherited from Event.
    - timestamp: Required event time in milliseconds inherited from Event.
    - parentMessageId: Optional parent message ID.
    - delta: Required file object with complete file information.
    - external: Optional custom extension fields inherited from Event.
    """

    type: Literal['ARTIFACT_CONTENT'] = Field(
        default='ARTIFACT_CONTENT',
        description="事件类型，固定为 'ARTIFACT_CONTENT'"
    )
    parentMessageId: Optional[str] = Field(
        default=None,
        description="可选的父消息ID"
    )
    delta: Artifact = Field(
        description="文件对象，包含完整的文件信息"
    )


class ArtifactEnd(Event):
    """文件传输结束事件
    当文件传输完成时触发的事件
    {
      "type": "ARTIFACT_END",
      "threadId": "thread_123",
      "runId": "run_456",
      "stepId": "step_789",
      "timestamp": 1703123456890,
      "parentMessageId": "msg_abc123",
      "external": {
        "total_files": 3,
        "total_size": 1024000,
        "upload_duration": 5000,
        "success_count": 3
      }
    }

    字段说明：
    - type: 事件类型，固定为 'ARTIFACT_END'，必填
    - threadId: 线程ID，必填（继承自 Event）
    - runId: 运行ID，必填（继承自 Event）
    - stepId: 步骤ID，可选（继承自 Event）
    - timestamp: 事件发生的时间戳（毫秒），必填（继承自 Event）
    - parentMessageId: 可选的父消息ID，可选
    - external: 可选的扩展字段，用于存储额外的自定义数据，可选（继承自 Event）

    File transfer completion event; see the payload example above.

    Fields:
    - type: Required, fixed to ARTIFACT_END.
    - threadId: Required thread ID inherited from Event.
    - runId: Required run ID inherited from Event.
    - stepId: Optional step ID inherited from Event.
    - timestamp: Required event time in milliseconds inherited from Event.
    - parentMessageId: Optional parent message ID.
    - external: Optional custom extension fields inherited from Event.
    """

    type: Literal['ARTIFACT_END'] = Field(
        default='ARTIFACT_END',
        description="事件类型，固定为 'ARTIFACT_END'"
    )
    parentMessageId: Optional[str] = Field(
        default=None,
        description="可选的父消息ID"
    )
