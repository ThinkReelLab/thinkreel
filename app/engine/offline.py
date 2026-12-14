# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""离线工具调用模型，仅用于演示/验证真实 DeepAgents 图，不模拟语言智能。

Offline tool-calling model for demonstrating/verifying the real DeepAgents graph, not simulating
language intelligence.
"""
import json
import re
from uuid import uuid4

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult


class OfflineModel(BaseChatModel):
    @property
    def _llm_type(self):
        return "thinkreel-offline-tool-model"

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        contexts = [m for m in messages if isinstance(m, SystemMessage) and "<production_context>" in str(m.content)]
        context = json.loads(str(contexts[-1].content).split("<production_context>")[1]) if contexts else {}
        english = context.get("language") == "en"
        def localized(zh, en):
            return en if english else zh
        def call(name, args):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content="",
                tool_calls=[dict(id=uuid4().hex, name=name, args=args, type="tool_call")]))])
        def answer(text):
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])
        last = messages[-1]
        if isinstance(last, ToolMessage):
            if last.name == "internet_search":
                result = json.loads(last.content)
                return answer(result["notice"])
            if last.name == "create_project":
                result = json.loads(last.content)
                if result["status"] != "created":
                    return answer(result["notice"])
                return call("submit_production", {"stage": "script", "episode_numbers": []})
            if last.name == "read_file":
                return answer(localized("我是 ThinkReel 短视频制作 Agent，已读取制作技能。可以开始整理原文、生成剧本，或继续当前项目。",
                                        "I have read the production skill. Share a story, generate scripts or continue your project."))
            if last.name == "task":
                return answer(localized("编剧子代理已完成分析：\n", "The screenwriter completed its analysis:\n") + str(last.content))
            if last.name == "recall_memory":
                return answer(localized("已保存的创作偏好：\n", "Saved creative preferences:\n") + str(last.content))
            if last.name == "remember_preference":
                return answer(localized("已记住这条创作偏好，后续会话可复用。",
                                        "Saved this creative preference for future conversations."))
            if last.name == "submit_production":
                result = json.loads(last.content)
                stage = {"script": "剧本", "auto": "自动制作", "storyboard": "分镜", "references": "参考素材",
                         "prompts": "视频提示词", "video": "视频", "voice": "配音", "edit": "剪辑"}.get(result["stage"], "制作")
                if english:
                    return answer(f"Submitted the {result['stage']} job. Results appear in the production workspace.\n"
                                  "Script selection, reference assets and storyboards await your approval.")
                return answer("已提交" + stage + "任务。后台处理完成后，结果会显示在下方。\n"
                              "剧本、关键参考素材与分镜会等待你的确认。")
            if last.name == "inspect_project":
                result = json.loads(last.content)
                return answer("Review current progress and the next approval step in the production workspace." if english
                              else "当前进度：" + (result.get("next") or ["", "请发送原文开始制作"])[1])
            if last.name in {"edit_episode_output", "edit_production", "revise_script"}:
                if last.status == "error":
                    return answer(localized("修改未提交，请核对目标与原文。", "The edit was not submitted. Check the target and original text."))
                result = json.loads(last.content)
                return answer(result.get("notice") or localized("修改任务已提交，请在制作工作台查看结果。",
                                                                  "Edit submitted. Check the production workspace for the result."))
            return answer(localized("已处理，请查看下方制作结果。", "Done. Review the production results below."))
        human = next((str(m.content) for m in reversed(messages) if isinstance(m, HumanMessage)), "")
        if human.startswith("[SPECIALIST]"):
            return answer(localized("建议先保留原文冲突与角色动机，再按开场钩子、转折、收束组织分集；为每个角色确定外观锚点。",
                                    "Preserve the conflict and character motivations. Plan hooks, turning points and endings, with visual anchors for each character."))
        lower = human.lower()
        if human.startswith("记住") or lower.startswith("remember"):
            return call("remember_preference", {"content": human[8:].lstrip(": ") if lower.startswith("remember") else human[2:].lstrip("：: ")})
        if "偏好" in human or "记忆" in human or "preference" in lower or "memory" in lower:
            return call("recall_memory", {"query": human})
        if "子代理" in human or "编剧分析" in human or "screenwriter" in lower:
            return call("task", {"subagent_type": "screenwriter", "description": "[SPECIALIST]" + human})
        if "技能" in human or "skill" in human.lower():
            skill = context.get("skill") or "video-production"
            return call("read_file", {"file_path": f"/skills/dir_0/{skill}/SKILL.md"})
        if "联网" in human or "搜索" in human or "search" in lower:
            return call("internet_search", {"query": human[:500]})
        project_id = context.get("project_id")
        if project_id:
            # The demo recognizes explicit, scoped edits before generic stage keywords.
            # Unrecognized edit requests must never accidentally start full production.
            targets = context.get("production_targets", {}).get("episodes", [])
            ep = re.search(r"第\s*(\d+)\s*集|\bepisode\s+(\d+)", lower)
            number = int(next(v for v in ep.groups() if v)) if ep else targets[0]["number"] if len(targets) == 1 else None
            shot = re.search(r"第\s*(\d+)\s*(?:个)?镜|\bshot\s+(\d+)", lower)
            order = int(next(v for v in shot.groups() if v)) if shot else None
            edit = re.search(r"改成|改为|修改|改写|重写|换成|调成|改用|\b(?:change|rewrite|revise|replace)\b", lower)
            if edit:
                if re.search(r"建议|是否|先别|不要执行|怎么|如何|how (?:to|can)|advice", lower):
                    return call("inspect_project", {})
                quoted = re.findall(r'[“「"]([^”」"]+)[”」"]', human)
                if number and re.search(r"字幕|caption|subtitle", lower) and len(quoted) == 2:
                    return call("edit_episode_output", dict(operation="replace_caption", episode_number=number,
                                shot_order=order, old_text=quoted[0], new_text=quoted[1]))
                if number and order and re.search(r"分镜|机位|运镜|storyboard|camera", lower):
                    return call("edit_production", dict(operation="storyboard", episode_number=number,
                                shot_orders=[order], feedback=human))
                if re.search(r"剧本|script", lower):
                    return call("revise_script", {"feedback": human, "episode_numbers": [number] if number else []})
                return answer(localized("离线模式未定位到这项修改，未提交制作。自由描述请使用真实对话模型。",
                                        "The offline model could not resolve this edit. Nothing was submitted. Use a live model for free-form edits."))
            if "提取音频" in human and context.get("attachments"):
                return call("postprocess_media", {"operation": "extract_audio",
                    "input_file": context["attachments"][0]["filename"]})
            for word, stage in [("继续", "auto"), ("分镜", "storyboard"), ("提示词", "prompts"),
                                ("配音", "voice"), ("剪辑", "edit"), ("视频", "video"),
                                ("素材", "references"), ("剧本", "script"), ("continue", "auto"),
                                ("storyboard", "storyboard"), ("prompt", "prompts"), ("narration", "voice"),
                                ("voiceover", "voice"), ("edit", "edit"), ("video", "video"),
                                ("reference", "references"), ("script", "script")]:
                if word in lower:
                    episode_numbers = [int(value) for match in re.findall(r"第\s*(\d+)\s*集|episode\s+(\d+)", lower)
                                       for value in match if value]
                    return call("submit_production", {"stage": stage, "episode_numbers": episode_numbers})
            return call("inspect_project", {})
        if any(w in lower for w in ["制作", "生成", "创建", "剧本", "短视频", "create", "generate", "produce", "script", "short film"]):
            return call("create_project", {"title": human[:40], "source": human,
                "requirements": human, "episodes": 1, "episode_seconds": 20, "budget_cny": 100,
                "style": "Realistic cinema" if english else "写实电影"})
        if english:
            return answer("I can organize stories, generate scripts, plan characters and storyboards, and produce episodic videos. "
                          "Share your story and creative requirements.\n\nThis is an offline workflow model. Configure credentials and live mode for free-form conversation.")
        return answer("我可以协助整理长文、生成剧本、规划角色与分镜，并按集制作视频。请发送原文和创作要求。\n\n当前为离线演示模型；自由对话请配置密钥后切换到真实模式。")
