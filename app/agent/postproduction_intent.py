"""Conservative routing guard for edits to existing narration and subtitles."""
import re


def is_audio_edit(messages):
    """Short continuations inherit the most recent substantive user request."""
    for message in reversed(messages):
        if message.get("role") != "user":
            continue
        content = message.get("content") or {}
        text = content.get("user_input", "") if isinstance(content, dict) else str(content)
        text = text.strip()
        if not text or re.fullmatch(r"(继续|确认|好的|好|可以|开始|先试|再来一版|重做一版|按你说的做|continue|ok)[。.!！\s]*", text, re.I):
            continue
        # An explicitly requested script edit can legitimately mention dialogue,
        # captions or narration as constraints. It is not an audio-only edit.
        if re.search(r"(?:重写|改写|修订|改编|修改|优化)(?:这[份个]|当前|原有|第[\d一二三四五六七八九十]+集的?)?剧本"
                     r"|(?:rewrite|revise|edit) (?:the |this )?script\b", text, re.I) and not re.search(
                r"(?:不要|不用|别|不必|无需|不想)(?:再)?(?:重写|改写|修订|改编|修改|优化)剧本"
                r"|(?:don't|do not|never) (?:rewrite|revise|edit)", text, re.I):
            return False
        audio = re.search(r"旁白|配音|重配|重录|字幕|声音|音色|声线|男声|女声|语速|音调|低沉|沙哑|narration|voiceover|subtitles?|voice|pitch|raspy", text, re.I)
        preserve = re.search(r"保留.*?(画面|视频|镜头)|existing (video|footage)|keep.*?(visuals|footage)", text, re.I)
        new_topic = re.search(r"新建.*?项目|换.*?题材|另一.*?题材|重新制作|new (project|topic|video)", text, re.I)
        if re.search(r"为什么|为何|不要|别.*?新建|why", text, re.I):
            new_topic = None
        return bool(audio and (preserve or not new_topic))
    return False
