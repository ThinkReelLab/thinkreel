# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""按 JSON Schema 恢复明确的格式边界；不生成字段、正文或业务值。"""
import json

from pydantic import ValidationError


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复 JSON 字段")
        result[key] = value
    return result


def _syntax(content):
    """保留字符串内容，移除尾逗号，并仅补齐完整容器之后的闭合符号。"""
    stack, quoted, escaped, chars = [], False, False, []
    for index, char in enumerate(content):
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
            elif ord(char) < 32:
                # JSON 字符串中的实际换行等控制字符转换为等价转义。
                chars.append(json.dumps(char)[1:-1])
                continue
        elif char == '"':
            quoted = True
        elif char in "{[":
            stack.append("}" if char == "{" else "]")
        elif char in "}]":
            if not stack or stack.pop() != char:
                raise ValueError("括号不匹配")
        elif char == ",":
            following = index + 1
            while following < len(content) and content[following].isspace():
                following += 1
            if following < len(content) and content[following] in "}]":
                previous = next((part.rstrip() for part in reversed(chars) if part.strip()), "")
                if not previous or previous[-1] in "[{,:":
                    raise ValueError("尾逗号之前缺少值")
                continue
        chars.append(char)
    if quoted:
        raise ValueError("字符串不完整")
    repaired = "".join(chars)
    if stack:
        if not repaired.rstrip().endswith(("}", "]")):
            raise ValueError("末尾值不完整")
        repaired += "".join(reversed(stack))
    return repaired


class Boundaries:
    """通过声明的父子字段识别误嵌套的同级列表元素，拒绝歧义。"""

    def __init__(self, schema):
        self.root = schema.model_json_schema()
        self.definitions = self.root.get("$defs", {})

    def resolve(self, spec):
        if "$ref" in spec:
            spec = self.definitions[spec["$ref"].rsplit("/", 1)[-1]]
        variants = spec.get("anyOf")
        if variants:
            concrete = [variant for variant in variants if variant.get("type") != "null"]
            if len(concrete) == 1:
                return self.resolve(concrete[0])
        return spec

    def shape(self, value, spec):
        spec = self.resolve(spec)
        return (isinstance(value, dict) and spec.get("type") == "object"
                and bool(spec.get("properties"))
                and set(value) <= set(spec["properties"])
                and set(spec.get("required", [])) <= set(value))

    def array(self, values, spec, depth):
        if depth > 64:
            raise ValueError("嵌套过深")
        result = []
        for value in values:
            normalized, siblings = self.object(value, spec, depth + 1)
            result.append(normalized)
            if siblings:
                result.extend(self.array(siblings, spec, depth + 1))
        return result

    def object(self, value, spec, depth=0):
        if depth > 64:
            raise ValueError("嵌套过深")
        spec = self.resolve(spec)
        if not isinstance(value, dict) or spec.get("type") != "object":
            return value, []
        normalized, siblings = dict(value), []
        for key, field in spec.get("properties", {}).items():
            if key not in value:
                continue
            field = self.resolve(field)
            current = value[key]
            if field.get("type") == "array" and isinstance(current, list):
                item = self.resolve(field.get("items", {}))
                if item.get("type") != "object" or not item.get("properties"):
                    continue
                children, spilled = [], []
                for child in current:
                    parent_shape, child_shape = self.shape(child, spec), self.shape(child, item)
                    if parent_shape and not child_shape:
                        spilled.append(child)
                    else:
                        if spilled:
                            raise ValueError("同级元素后仍有子元素，边界不明确")
                        children.append(child)
                if spilled:
                    if siblings:
                        raise ValueError("多个子列表发生溢出，顺序不明确")
                    siblings = spilled
                normalized[key] = self.array(children, item, depth + 1)
            elif field.get("type") == "object":
                normalized[key], spilled = self.object(current, field, depth + 1)
                if spilled:
                    raise ValueError("非列表对象不能容纳同级元素")
        return normalized, siblings

    def restore(self, value):
        result, siblings = self.object(value, self.root)
        if siblings:
            raise ValueError("根对象不存在同级元素")
        return result


def recover(content, schema):
    """严格解析失败后的单次本地恢复；最终仍使用原 Schema 校验。"""
    try:
        value = json.loads(_syntax(content), object_pairs_hook=unique_object)
        try:
            return schema.model_validate(value)
        except ValidationError:
            value = Boundaries(schema).restore(value)
            try:
                return schema.model_validate(value)
            except ValidationError:
                from app.domain.entities import ScriptOptions
                from app.domain.visual import CastReview, VisualReview
                if schema is ScriptOptions:
                    return ScriptOptions.recover_scope(value)
                if schema in (VisualReview, CastReview):
                    return schema.recover_feature_annotations(value)
                raise
    except (ValueError, RecursionError, KeyError):
        return None
