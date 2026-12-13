/*!
 * SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
 * Copyright (c) 2026 ThinkReel
 */

export function parseSrt(text) {
  const stamp = value => {
    const match = /^(\d{2,}):([0-5]\d):([0-5]\d)[,.](\d{3})$/.exec(value);
    if (!match) throw new Error("字幕时间格式应为 00:00:01,000");
    return Number(match[1]) * 3600 + Number(match[2]) * 60 + Number(match[3]) + Number(match[4]) / 1000;
  };
  const blocks = text.replace(/^\uFEFF/, "").replace(/\r/g, "").trim().split(/\n\s*\n/);
  if (!text.trim()) return [];
  return blocks.map(block => {
    const lines = block.split("\n");
    if (/^\d+$/.test(lines[0])) lines.shift();
    const match = /^(\S+)\s+-->\s+(\S+)$/.exec(lines.shift() || "");
    if (!match || !lines.join("\n").trim()) throw new Error("SRT 字幕格式不完整，请检查时间轴和正文");
    return { start: stamp(match[1]), end: stamp(match[2]), text: lines.join("\n").trim() };
  });
}

export function validateEdit(settings, seconds) {
  const cues = settings.subtitles === "none" ? [] : settings.cues;
  if (cues.length > 2000) return { message: "字幕数量不能超过 2000 条" };
  let end = 0;
  for (const [index, cue] of cues.entries()) {
    const issue = (field, message, ...args) => ({ field, message, index, values: [index + 1, ...args] });
    if (!Number.isFinite(cue.start) || cue.start < 0)
      return issue("start", "第 {0} 条字幕：请输入不小于 0 的开始秒数。");
    if (!Number.isFinite(cue.end) || cue.end <= cue.start)
      return issue("end", "第 {0} 条字幕：结束秒数必须大于开始秒数。");
    if (cue.end > seconds)
      return issue("end", "第 {0} 条字幕：结束秒数不能超过本集时长（{1} 秒）。", seconds);
    if (cue.start < end)
      return issue("start", "第 {0} 条字幕：开始秒数不能早于上一条字幕的结束秒数（{1} 秒）。", end);
    if (!cue.text.trim())
      return issue("text", "第 {0} 条字幕：请填写正文，或删除这条字幕。");
    if (cue.text.length > 2000)
      return issue("text", "第 {0} 条字幕：正文不能超过 2000 个字符。");
    const [firstLine, ...otherLines] = cue.text.split("\n");
    if (settings.bilingual && (!/[\u3400-\u9fff]/.test(firstLine) || !/[A-Za-z]/.test(otherLines.join("\n"))))
      return issue("text", "第 {0} 条字幕：双语字幕请第一行填写中文，第二行填写英文。");
    end = cue.end;
  }
  for (const track of settings.tracks) {
    if (![track.start, track.end, track.offset, track.volume, track.fade].every(Number.isFinite) ||
        track.start < 0 || track.end <= track.start || track.end > seconds || track.offset < 0 ||
        track.volume < 0 || track.volume > 2 || track.fade < 0 || track.fade > 10)
      return { message: "请检查音轨的音量、播放时段、素材开始位置和淡入淡出时间" };
  }
  return null;
}
