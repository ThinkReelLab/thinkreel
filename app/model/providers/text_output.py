# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""文本响应的本地校验；格式错误保留响应供存档，不重新请求供应商。

Validate text responses locally; retain malformed responses for archiving without another
provider request.
"""
import json
import logging

from pydantic import ValidationError

from app.model.providers.recovery import recover


logger = logging.getLogger(__name__)


class TextOutputError(ValueError):
    def __init__(self, message, output, usage, finish_reason=None):
        super().__init__(message)
        self.output, self.usage, self.finish_reason = output, usage, finish_reason


def validate_text_output(output, schema, usage=None, finish_reason=None):
    # #region debug-point A:review-input
    if schema.__name__ == "CreativeReview" and __import__("os").environ.get("THINKREEL_REVIEW_DEBUG"):
        exec("try:\n import urllib.request, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_REVIEW_DEBUG'], data=json.dumps({'sessionId':'review-cache-block','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'A','msg':'[DEBUG] validate saved review','data':{'finish_reason':finish_reason,'size':len(output)}}).encode(), headers={'Content-Type':'application/json'}), timeout=.3).close()\nexcept Exception: pass")
    # #endregion
    usage = usage or {}
    if finish_reason == "length":
        raise TextOutputError("文本输出截断，请提高 max_tokens 或减少分集时长",
                              output, usage, finish_reason)
    content = output.strip()
    if content.startswith("```") and "\n" in content:
        content = content.split("\n", 1)[1].rsplit("```", 1)[0]
    try:
        return schema.model_validate_json(content)
    except ValidationError as error:
        # #region debug-point E:shot-plan-timing
        if schema.__name__ == "ShotPlan" and __import__("os").environ.get("THINKREEL_QUALITY_DEBUG"):
            exec("try:\n import urllib.request, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_QUALITY_DEBUG'], data=json.dumps({'sessionId':'quality-deadlock','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'E','msg':'[DEBUG] ShotPlan validation','data':{'finish_reason':finish_reason,'errors':[{'loc':e['loc'],'type':e['type'],'msg':e['msg']} for e in error.errors(include_url=False)]}}).encode(), headers={'Content-Type':'application/json'}), timeout=.3).close()\nexcept Exception: pass")
        # #endregion
        # #region debug-point B:review-errors
        if schema.__name__ == "CreativeReview" and __import__("os").environ.get("THINKREEL_REVIEW_DEBUG"):
            exec("try:\n import urllib.request, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_REVIEW_DEBUG'], data=json.dumps({'sessionId':'review-cache-block','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'B','msg':'[DEBUG] review validation errors','data':{'errors':[{'loc':e['loc'],'type':e['type'],'msg':e['msg']} for e in error.errors(include_url=False)]}}).encode(), headers={'Content-Type':'application/json'}), timeout=.3).close()\nexcept Exception: pass")
        # #endregion
        recovered = recover(content, schema)
        # #region debug-point C:local-recovery
        if schema.__name__ == "CreativeReview" and __import__("os").environ.get("THINKREEL_REVIEW_DEBUG"):
            exec("try:\n import urllib.request, os\n urllib.request.urlopen(urllib.request.Request(os.environ['THINKREEL_REVIEW_DEBUG'], data=json.dumps({'sessionId':'review-cache-block','runId':os.environ.get('THINKREEL_DEBUG_RUN','pre-fix'),'hypothesisId':'C','msg':'[DEBUG] local review recovery','data':{'recovered':recovered is not None}}).encode(), headers={'Content-Type':'application/json'}), timeout=.3).close()\nexcept Exception: pass")
        # #endregion
        if recovered is not None:
            logger.info("模型响应已本地恢复 schema=%s；未重新请求供应商", schema.__name__)
            return recovered
        errors = error.errors(include_url=False)
        locations = []
        for item in errors[:3]:
            location = ".".join(map(str, item["loc"])) or (
                "JSON" if item["type"] == "json_invalid" else "根对象约束")
            if item["type"] == "json_invalid":
                try:
                    json.loads(content)
                except json.JSONDecodeError as syntax:
                    location += f"（第 {syntax.lineno} 行，第 {syntax.colno} 列）"
            value = item.get("input")
            # 只补充短枚举值；正文、超长内容及其它校验输入不进入诊断日志。
            # Include only short enum values; exclude body text, long content and other validation inputs from
            # diagnostic logs.
            if (item["type"] == "literal_error" and isinstance(value, str)
                    and 0 < len(value) <= 64 and value.isprintable()):
                location += f"（不支持的枚举值 {value!r}）"
            locations.append(location)
        message = f"{schema.__name__} 返回结构不符合要求（{len(errors)} 处）：" + "、".join(locations)
        raise TextOutputError(message, output, usage, finish_reason) from error
