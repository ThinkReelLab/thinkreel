# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

import asyncio
import ipaddress
import mimetypes
import math
import re
import shutil
import socket
from pathlib import Path
from urllib.parse import urlparse

import httpx

from app.domain import Cue, PostProcess, uid
from app.domain.narration import audio_source, narration_cue, needs_voice, voice_window
from app.media.ambience import fill_silence
from app.media.subtitle_layout import document as subtitle_document
from app.domain.subtitle import missing_speech_subtitles, subtitle_segments, merge_subtitle_cues


class MediaProcessor:
    def __init__(self, root, registry=None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.registry = registry

    def local_path(self, relative):
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("文件路径必须位于制作素材目录内")
        return path

    def path(self, relative):
        path = self.local_path(relative)
        return self.registry.restore(path) if self.registry and not path.exists() else path

    async def path_async(self, relative):
        return await asyncio.to_thread(self.path, relative)

    def new(self, suffix):
        # 新文件没有归档记录，分配路径不应查询 SQL 或进入云恢复锁。
        # New files have no archive record; allocating a path should not query SQL or enter a cloud
        # recovery lock.
        return self.local_path(uid() + suffix)

    def remote_url(self, artifact):
        if self.registry and artifact.get("file"):
            try:
                url = self.registry.remote_url(artifact["file"])
            except KeyError:
                path = self.path(artifact["file"])
                if path.is_file():
                    self.registry.register(path)
                    url = self.registry.remote_url(artifact["file"])
                else:
                    url = ""
            if url:
                return url
        source = artifact.get("url", "")
        return source if urlparse(source).scheme == "https" else ""

    def artifact(self, path, **extra):
        path = Path(path)
        record = self.registry.register(path) if self.registry and path.is_file() else {}
        metadata = ({"bytes": path.stat().st_size, "mime": mimetypes.guess_type(path.name)[0]}
                    if path.is_file() else {})
        return {"file": str(path.relative_to(self.root)), **metadata, **extra,
                **({"object_key": record["object_key"], "sha256": record["sha256"]} if record else {})}

    @staticmethod
    def binary():
        installed = shutil.which("ffmpeg")
        if installed:
            return installed
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()

    async def run(self, *args, capture=False):
        proc = await asyncio.create_subprocess_exec(
            self.binary(), "-hide_banner", "-nostdin", "-y", *map(str, args),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, error = await asyncio.wait_for(proc.communicate(), 600)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        if proc.returncode:
            raise ValueError("FFmpeg 处理失败：" + error.decode(errors="replace")[-1800:])
        if capture:
            return error.decode(errors="replace")

    async def probe(self, path):
        proc = await asyncio.create_subprocess_exec(
            self.binary(), "-hide_banner", "-nostdin", "-i", str(path),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, error = await asyncio.wait_for(proc.communicate(), 30)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        return error.decode(errors="replace")

    async def duration(self, path):
        match = re.search(r"Duration: (\d+):(\d+):([\d.]+)", await self.probe(path))
        if not match:
            raise ValueError("无法读取媒体时长")
        return int(match[1]) * 3600 + int(match[2]) * 60 + float(match[3])

    async def audio_levels(self, path, start, end):
        """Measure source energy over the actual speech window, excluding silent tails."""
        report = await self.run("-i", path, "-vn", "-af",
                                f"atrim=start={start}:end={end},asetpts=PTS-STARTPTS,volumedetect",
                                "-f", "null", "-", capture=True)
        mean = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", report)
        peak = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", report)
        if not mean or not peak:
            raise ValueError("无法测量声音强度，原成片保留")
        return {"mean_db": float(mean[1]), "peak_db": float(peak[1])}

    async def voice_mix(self, voice, clip, spoken, narration_start, *, background=False):
        start, end = spoken["start"], spoken["end"]
        levels = await self.audio_levels(voice, start - narration_start, end - narration_start)
        # Limit both amplification and peak level; no TTS or video regeneration.
        gain_db = min(18.0, -20.0 - levels["mean_db"], -3.0 - levels["peak_db"])
        gain = 10 ** (gain_db / 20)
        result = {"voice_gain": gain, "voice_mean_db": levels["mean_db"],
                  "voice_gain_db": round(gain_db, 2), "speech_start": start, "speech_end": end,
                  "measurement": "source_energy", "target_margin_db": 10.0}
        if background:
            original = await self.audio_levels(clip, start, end)
            background_db = min(20 * math.log10(0.35),
                                levels["mean_db"] + gain_db - original["mean_db"] - 10)
            result.update(background_gain=10 ** (background_db / 20),
                          background_mean_db=original["mean_db"],
                          background_gain_db=round(background_db, 2),
                          margin_db=round(levels["mean_db"] + gain_db
                                          - original["mean_db"] - background_db, 2))
        return result

    async def video_dimensions(self, path):
        report = await self.probe(path)
        stream = re.search(r"Stream .*Video:[^\n]+", report)
        dimensions = re.search(r", (\d+)x(\d+)(?:[ ,\[])", stream[0]) if stream else None
        if not dimensions:
            raise ValueError("无法读取视频画面尺寸")
        width, height = int(dimensions[1]), int(dimensions[2])
        sar = re.search(r"SAR (\d+):(\d+)", stream[0])
        if sar:
            width = round(width * int(sar[1]) / int(sar[2]) / 2) * 2
        rotation = re.search(r"rotation of (-?[\d.]+) degrees", report)
        if rotation and round(float(rotation[1])) % 180:
            width, height = height, width
        return width, height

    async def burn_subtitles(self, source, cues, *, bilingual=None):
        width, height = await self.video_dimensions(source)
        contents, config = subtitle_document(cues, width, height, bilingual=bilingual)
        ass, output = self.new(".ass"), self.new(".mp4")
        try:
            await asyncio.to_thread(ass.write_text, contents, encoding="utf-8")
            escaped = str(ass).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            await self.run("-i", source, "-map", "0:v:0", "-map", "0:a:0?",
                           "-vf", f"scale={width}:{height},setsar=1,ass=filename='{escaped}'",
                           "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
                           "-c:a", "copy", "-movflags", "+faststart", output)
            if await self.video_dimensions(output) != (width, height):
                raise ValueError("字幕烧录后的画面尺寸检查失败")
            if abs(await self.duration(output) - await self.duration(source)) > 0.1:
                raise ValueError("字幕烧录后的时长检查失败")
            return output, config
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        finally:
            ass.unlink(missing_ok=True)

    async def speech_span(self, path, seconds, *, mock=False):
        """单独配音的句段边界；不把静音或按字数分摊冒充逐字对齐。

        Sentence boundaries in separate narration; neither silence nor character-based allocation
        constitutes word-level alignment.
        """
        proc = await asyncio.create_subprocess_exec(
            self.binary(), "-hide_banner", "-nostdin", "-i", str(path), "-vn",
            "-af", "silencedetect=noise=-40dB:d=0.08", "-f", "null", "-",
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, error = await asyncio.wait_for(proc.communicate(), 60)
        except BaseException:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            raise
        report = error.decode(errors="replace")
        if proc.returncode:
            raise ValueError("配音时间轴分析失败：" + report[-1800:])
        events = re.findall(r"silence_(start|end): ([\d.]+)", report)
        start, end, silence = 0.0, seconds, None
        for kind, value in events:
            time = min(float(value), seconds)
            if kind == "start":
                silence = time
            elif silence is not None:
                if silence <= 0.01:
                    start = time
                if time >= seconds - 0.01:
                    end = silence
                silence = None
        if silence is not None:
            end = silence
        if end <= start + 0.01:
            if mock:
                return 0.0, seconds
            raise ValueError("配音没有检测到有效声音，请检查原音频后重新配音")
        return max(0.0, start - 0.03), min(seconds, end + 0.03)

    async def last_frame(self, filename, duration):
        source = await self.path_async(filename)
        output = self.new(".png")
        # 从成片实际会使用的末段取帧，而非供应商可能多返回的尾部。
        # Extract the final frame from the portion used in the film, not extra footage returned by the
        # provider.
        await self.run("-i", source, "-vf",
                       f"setpts=PTS-STARTPTS,fps=24,tpad=stop_mode=clone:stop_duration=0.15,"
                       f"select=eq(n\\,{duration * 24 - 1})",
                       "-frames:v", "1", output)
        if not output.is_file():
            raise ValueError("上一镜尾帧提取失败，请检查原视频时长")
        return await asyncio.to_thread(self.artifact, output)

    async def download(self, url, suffix):
        path = self.new(suffix)
        # 签名素材 URL 可能重定向；每跳都检查，拒绝内网和本机地址。
        # Signed asset URLs may redirect; validate every hop and reject private-network and local
        # addresses.
        async with httpx.AsyncClient(timeout=120, follow_redirects=False) as client:
            for _ in range(5):
                parsed = urlparse(url)
                if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.port not in {None, 443}:
                    raise ValueError("素材下载只支持公共 HTTPS URL")
                addresses = await asyncio.to_thread(socket.getaddrinfo, parsed.hostname, 443)
                if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
                    raise ValueError("拒绝下载内网素材")
                async with client.stream("GET", url) as response:
                    if response.is_redirect:
                        from urllib.parse import urljoin
                        url = urljoin(url, response.headers["location"])
                        continue
                    response.raise_for_status()
                    size = 0
                    temp = path.with_suffix(path.suffix + ".part")
                    try:
                        with temp.open("wb") as file:
                            async for chunk in response.aiter_bytes():
                                size += len(chunk)
                                if size > 500 * 1024 * 1024:
                                    raise ValueError("素材超过 500MB 上限")
                                file.write(chunk)
                        temp.replace(path)
                    finally:
                        temp.unlink(missing_ok=True)
                    return await asyncio.to_thread(self.artifact, path, url=url)
        raise ValueError("素材重定向次数过多")

    async def mock_clip(self, duration, ratio):
        # 离线测试片明确标为 mock，不伪装成模型生成的最终作品。
        # Explicitly label offline test clips as mock; do not present them as final model-generated work.
        width, height = self.dimensions(ratio, "720p")
        output = self.new(".mp4")
        await self.run("-f", "lavfi", "-i", f"testsrc2=size={width}x{height}:rate=24",
                       "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", duration,
                       "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                       "-c:a", "aac", "-shortest", output)
        return await asyncio.to_thread(self.artifact, output, mock=True)

    async def mock_voice(self, text):
        path = self.new(".wav")
        seconds = max(0.3, len(text) / 5)
        await self.run("-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", seconds, path)
        return await asyncio.to_thread(self.artifact, path, mock=True, seconds=seconds)

    @staticmethod
    def dimensions(ratio, resolution):
        short = {"480p": 480, "720p": 720, "1080p": 1080, "768P": 768, "2K": 1440}[resolution]
        long = round(short * 16 / 9 / 2) * 2
        return {"9:16": (short, long), "16:9": (long, short), "1:1": (short, short)}[ratio]

    @staticmethod
    def stamp(value):
        ms = round(value * 1000)
        return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"

    def subtitles(self, cues):
        cues = sorted(cues, key=lambda c: c.start)
        previous = 0
        for cue in cues:
            if cue.start < previous:
                raise ValueError("字幕时间区间不能重叠")
            previous = cue.end
        path = self.new(".srt")
        path.write_text("\n\n".join(
            f"{i}\n{self.stamp(c.start)} --> {self.stamp(c.end)}\n{c.text.replace(chr(13), '')}"
            for i, c in enumerate(cues, 1)
        ) + "\n", encoding="utf-8")
        if self.registry:
            self.registry.register(path)
        return path

    async def edit(self, episode, brief, subtitle_texts=None, *, fill_ambience=True):
        if not episode.shots or [s.order for s in episode.shots] != list(range(1, len(episode.shots) + 1)):
            raise ValueError("合成需要完整、按顺序排列的连续分镜")
        # 先检查全集，再编码；失败不会留下前几个镜头的临时副本。
        # Validate the entire set before encoding so failure leaves no temporary copies of earlier shots.
        prepared = []
        cues = []
        timeline = []
        intentional_silence = []
        offset = 0
        for shot in episode.shots:
            clip = await self.path_async(shot.clip["file"])
            if await self.duration(clip) + 0.15 < shot.duration:
                raise ValueError(f"镜头 {shot.order} 视频时长不足，请重新生成或调整分镜")
            audio = None
            local_cue = None
            mix = None
            source = audio_source(shot, brief)
            native = source in {"native", "native_then_voiceover"}
            if source == "native_then_voiceover" and not shot.narration.strip():
                raise ValueError(f"镜头 {shot.order} 原声接旁白模式必须填写旁白")
            if native and not re.search(r"Stream .*Audio:", await self.probe(clip)):
                raise ValueError(f"镜头 {shot.order} 原视频没有有效音轨，请检查声音方案")
            if needs_voice(shot, brief):
                if not shot.voice.get("file"):
                    raise ValueError("有旁白的镜头必须先生成语音")
                audio = await self.path_async(shot.voice["file"])
                seconds = await self.duration(audio)
                window = voice_window(shot)
                if seconds > window + 0.1:
                    raise ValueError(f"镜头 {shot.order} 配音实测 {seconds:.2f} 秒，超过镜头 {shot.duration} 秒内"
                                     f"可用的 {window:.2f} 秒；"
                                     "请缩短该镜头旁白后重新配音，或调整镜头安排；已有视频可保留")
                local_cue = narration_cue(shot.narration, window, seconds)
                start, end = await self.speech_span(audio, seconds, mock=shot.voice.get("mock", False))
                local_cue.update(start=shot.narration_start + start,
                                 end=min(shot.narration_start + end, shot.duration))
            elif native:
                audio = clip
            elif source == "voiceover" and not shot.narration.strip():
                # Empty narration must not erase an existing soundtrack. Keep it without
                # treating ambience as dialogue or inventing an ASR subtitle timeline.
                if brief.preserve_original_audio and re.search(r"Stream .*Audio:", await self.probe(clip)):
                    audio = clip
                    source = "original"
            elif source == "silence" and shot.audio_source == "inherit" and brief.preserve_original_audio:
                # "No narration" keeps real environment sound; explicit per-shot silence still mutes.
                if re.search(r"Stream .*Audio:", await self.probe(clip)):
                    audio = clip
                    source = "original"
            if source == "voiceover" and audio and audio != clip and brief.preserve_original_audio:
                if re.search(r"Stream .*Audio:", await self.probe(clip)):
                    source = "original_with_voiceover"
            if local_cue:
                mix = await self.voice_mix(audio, clip, local_cue, shot.narration_start,
                                           background=source == "original_with_voiceover")
            if brief.delivery.subtitles != "none":
                local_cues = subtitle_segments(shot, local_cue, subtitle_texts)
                if native and not shot.clip.get("subtitle_review"):
                    # 原生混合声不能用静音检测确定对白，更不能用镜头长度伪造对齐。
                    # Silence detection cannot establish dialogue in mixed native audio; shot duration cannot
                    # substitute for real alignment.
                    native_cues = [Cue.model_validate(c) for c in shot.clip.get("subtitle_cues", [])]
                    if not audio:
                        raise ValueError(f"镜头 {shot.order} 有对白但没有启用有效声音来源，请生成配音或启用原生声音")
                    if not native_cues and (shot.narration and not local_cue or
                                           shot.clip.get("transcription", {}).get("status") != "ready"):
                        raise ValueError(f"镜头 {shot.order} 原生对白缺少已校准字幕时间轴；"
                                         "请提供 clip.subtitle_cues，或选择后期配音后重新合成")
                    if any(c.end > shot.duration for c in native_cues):
                        raise ValueError(f"镜头 {shot.order} 原生字幕超出镜头时间")
                    if any(a.end > b.start for a, b in zip(native_cues, native_cues[1:], strict=False)):
                        raise ValueError(f"镜头 {shot.order} 原生字幕时间轴重叠或顺序错误")
                    if local_cue and any(c.end > shot.narration_start for c in native_cues):
                        raise ValueError(f"镜头 {shot.order} 原声对白与后期旁白重叠，请调整旁白开始时间")
                    if brief.delivery.subtitles != "zh":
                        raise ValueError("原生对白翻译字幕需要逐句校准时间轴，请先使用中文字幕或后期配音")
                    local_cues = merge_subtitle_cues([*native_cues, *local_cues])
                elif not native and shot.narration and not local_cue:
                    raise ValueError(f"镜头 {shot.order} 有台词但没有启用有效声音来源，请检查声音方案")
                cues.extend(Cue(start=offset + cue.start, end=offset + cue.end, text=cue.text)
                            for cue in local_cues)
            if shot.audio_source == "silence":
                intentional_silence.append((offset, offset + shot.duration))
            timeline.append({"shot_id": shot.id, "start": offset, "end": offset + shot.duration,
                             "audio_source": source if audio else "silence",
                             "voice_start": offset + shot.narration_start if local_cue else None,
                             "speech_start": offset + local_cue["start"] if local_cue else None,
                             "speech_end": offset + local_cue["end"] if local_cue else None,
                             **({"voice_mix": mix} if mix else {})})
            prepared.append((shot, clip, audio, source, mix))
            offset += shot.duration
        # 同一时间轴验证发生在 FFmpeg 编码之前。
        # Validate the shared timeline before FFmpeg encoding.
        previous = 0
        for cue in sorted(cues, key=lambda c: c.start):
            if cue.start < previous:
                raise ValueError("字幕时间区间不能重叠")
            previous = cue.end
        if brief.delivery.subtitles != "none":
            gaps = missing_speech_subtitles(timeline, cues)
            if gaps:
                raise ValueError(f"台词字幕覆盖不完整：{gaps}；原成片保留")
        normalized = []
        width, height = self.dimensions(brief.ratio, brief.resolution)
        listing = self.new(".txt")
        output = self.new(".mp4")
        try:
            for shot, clip, audio, source, mix in prepared:
                # PCM 中间音轨避免每段 AAC 编码延迟；总音轨仅在最后编码一次。
                # PCM intermediate tracks avoid per-segment AAC delay; encode the complete track only once at the
                # end.
                out = self.new(".mkv")
                normalized.append(out)
                args = ["-i", clip]
                if audio == clip:
                    args += ["-map", "0:v:0", "-map", "0:a:0"]
                elif audio:
                    args += ["-i", audio, "-map", "0:v:0", "-map", "1:a:0"]
                else:
                    args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                             "-map", "0:v:0", "-map", "1:a:0"]
                filters = (f"setpts=PTS-STARTPTS,scale={width}:{height}:force_original_aspect_ratio=decrease,"
                           f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps=24,setsar=1,"
                           f"tpad=stop_mode=clone:stop_duration=0.15,trim=end_frame={shot.duration * 24}")
                audio_filters = "aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                if mix:
                    audio_filters += f"volume={mix['voice_gain']},"
                if audio and audio != clip:
                    audio_filters += f"adelay={round(shot.narration_start * 1000)}:all=1,"
                audio_filters += (
                    f"apad=whole_len={shot.duration * 48000},atrim=end_sample={shot.duration * 48000},"
                    f"afade=t=in:d=0.005,afade=t=out:st={shot.duration - 0.005}:d=0.005")
                if source == "native_then_voiceover":
                    # 在旁白开始处结束原声音轨；每个时刻仅保留一种人声。
                    # End native audio when narration starts; retain only one vocal source at any instant.
                    args = ["-i", clip, "-i", audio, "-map", "0:v:0"]
                    graph = (f"[0:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                             f"asetpts=PTS-STARTPTS,atrim=end={shot.narration_start},"
                             f"apad=whole_len={shot.duration * 48000}[native];"
                             f"[1:a:0]{audio_filters}[voice];"
                             "[native][voice]amix=inputs=2:normalize=0:duration=longest[mixed]")
                    args += ["-filter_complex", graph, "-map", "[mixed]"]
                    af = []
                elif source == "original_with_voiceover":
                    # Keep the raw clip's music/ambience throughout the shot. Only lower it
                    # during narration, then restore full level; never mix a previous final export.
                    start = shot.narration_start
                    end = min(shot.duration, start + await self.duration(audio))
                    original_filters = (
                        "aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS,"
                        f"apad=whole_len={shot.duration * 48000},atrim=end_sample={shot.duration * 48000},"
                        f"volume={mix['background_gain']}:enable='between(t,{start},{end})'")
                    args = ["-i", clip, "-i", audio, "-map", "0:v:0",
                            "-filter_complex",
                            f"[0:a:0]{original_filters}[original];[1:a:0]{audio_filters}[voice];"
                            "[original][voice]amix=inputs=2:normalize=0:duration=longest[mixed]",
                            "-map", "[mixed]"]
                    af = []
                else:
                    af = ["-af", audio_filters]
                await self.run(*args, "-vf", filters, *af, "-t", shot.duration,
                               "-c:v", "libx264", "-preset", "fast", "-pix_fmt", "yuv420p",
                               "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", out)
            listing.write_text("\n".join(f"file '{p.name}'\nduration {s.duration}"
                                         for p, (s, _, _, _, _) in zip(normalized, prepared, strict=True)))
            final_audio_filters = "aresample=async=1:first_pts=0"
            # Loudness normalization has no meaningful target for generated silence;
            # some FFmpeg versions produce non-finite samples for short silent films.
            if any(audio for _, _, audio, _, _ in prepared):
                final_audio_filters += ",loudnorm=I=-16:TP=-1.5:LRA=11"
            await self.run("-f", "concat", "-safe", "1", "-i", listing,
                           "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy",
                           "-af", final_audio_filters,
                           "-c:a", "aac", "-ar", "48000", "-ac", "2", "-t", offset,
                           "-movflags", "+faststart", output)
            ambience = {}
            if fill_ambience and brief.delivery.ambient_audio:
                output, ambience = await fill_silence(self, output, offset, intentional_silence)
            if abs(await self.duration(output) - offset) > 0.1:
                raise ValueError("导出时长检查失败")
        except BaseException:
            output.unlink(missing_ok=True)
            raise
        finally:
            listing.unlink(missing_ok=True)
            for file in normalized:
                file.unlink(missing_ok=True)
        srt = await asyncio.to_thread(self.subtitles, cues) if cues else None
        subtitle_layout = None
        if srt:
            try:
                burned, subtitle_layout = await self.burn_subtitles(
                    output, cues, bilingual=brief.delivery.subtitles == "bilingual")
            except BaseException:
                output.unlink(missing_ok=True)
                raise
            output.unlink(missing_ok=True)
            output = burned
        return {**await asyncio.to_thread(self.artifact, output),
                **({"subtitles": srt.name} if srt else {}), "seconds": offset,
                "subtitle_cues": [c.model_dump() for c in cues],
                "delivery_checks": {"subtitle_coverage": (
                    "disabled" if brief.delivery.subtitles == "none" else
                    "review" if any(s.clip.get("subtitle_review") for s in episode.shots) else "passed"),
                                    "audio_mix": ("measured_sources" if any(e.get("voice_mix") for e in timeline)
                                                  else "source_preserved"),
                                    "visual_review": "pending"},
                **({"subtitle_layout": subtitle_layout} if subtitle_layout else {}),
                **({"ambient_repair": ambience} if ambience else {}),
                "delivery": brief.delivery.model_dump(), "subtitles_burned": bool(srt),
                "subtitle_alignment": "measured_audio_and_provided_cues" if any(
                    source == "native_then_voiceover" for _, _, _, source, _ in prepared)
                    else "provided_cues" if all(source == "native" for _, _, _, source, _ in prepared)
                    else "measured_audio",
                "subtitle_granularity": "utterance", "timeline": timeline,
                "audio_source": timeline[0]["audio_source"]
                if len({entry["audio_source"] for entry in timeline}) == 1 else "mixed"}

    async def prepare_soundtrack(self, request, seconds):
        if any(t.end > seconds + 0.01 for t in request.tracks) or any(
                c.end > seconds + 0.01 for c in request.cues):
            raise ValueError("音轨或字幕超出视频时长")
        paths = []
        for index, track in enumerate(request.tracks, 1):
            path = await self.path_async(track.file)
            if "Audio:" not in await self.probe(path):
                raise ValueError(f"音轨 {index} 不是有效音频")
            if track.offset >= await self.duration(path):
                raise ValueError(f"音轨 {index} 素材开始位置超出音频时长")
            paths.append(path)
        return paths

    async def edit_soundtrack(self, base, request, *, track_paths=None):
        """Mix authored tracks on an absolute timeline, then burn paired captions."""
        source = await self.path_async(base["file"])
        seconds = await self.duration(source)
        paths = track_paths if track_paths is not None else await self.prepare_soundtrack(request, seconds)
        args = ["-i", source]
        filters = [f"[0:a:0]aresample=48000,asetpts=PTS-STARTPTS,volume={request.source_volume}[base]"]
        labels = ["[base]"]
        for index, (track, path) in enumerate(zip(request.tracks, paths, strict=True), 1):
            if track.loop:
                args += ["-stream_loop", "-1"]
            args += ["-i", path]
            window = track.end - track.start
            fade = min(track.fade, window / 2)
            chain = (f"[{index}:a:0]aresample=48000,aformat=channel_layouts=stereo,"
                     f"atrim=start={track.offset},asetpts=PTS-STARTPTS,"
                     f"apad,atrim=duration={window},volume={track.volume}")
            if fade:
                chain += f",afade=t=in:d={fade},afade=t=out:st={window - fade}:d={fade}"
            label = f"[track{index}]"
            filters.append(chain + f",adelay={round(track.start * 1000)}:all=1{label}")
            labels.append(label)
        filters.append("".join(labels) + f"amix=inputs={len(labels)}:duration=first:normalize=0,"
                       "alimiter=limit=0.95:level=false:latency=true[mix]")
        output = self.new(".mp4")
        try:
            await self.run(*args, "-filter_complex", ";".join(filters), "-map", "0:v:0",
                           "-map", "[mix]", "-c:v", "copy", "-c:a", "aac", "-ar", "48000",
                           "-t", seconds, "-movflags", "+faststart", output)
            cues = request.cues if request.subtitles == "custom" else []
            srt = await asyncio.to_thread(self.subtitles, cues) if cues else None
            layout = None
            if cues:
                burned, layout = await self.burn_subtitles(output, cues, bilingual=request.bilingual)
                output.unlink(missing_ok=True)
                output = burned
            if abs(await self.duration(output) - seconds) > 0.1:
                raise ValueError("编辑后的视频时长检查失败")
            return {**await asyncio.to_thread(self.artifact, output),
                    "seconds": seconds, "subtitles_burned": bool(cues),
                    "subtitle_cues": [c.model_dump() for c in cues],
                    **({"subtitles": srt.name, "subtitle_layout": layout} if srt else {}),
                    "audio_source": "postproduction", "base_file": base["file"]}
        except BaseException:
            output.unlink(missing_ok=True)
            raise

    async def process(self, request: PostProcess):
        source = await self.path_async(request.input_file)
        if not source.is_file():
            raise ValueError("输入媒体不存在")
        if request.operation == "subtitles":
            if not request.cues:
                raise ValueError("请提供字幕时间轴")
            if max(c.end for c in request.cues) > await self.duration(source) + 0.1:
                raise ValueError("字幕超出视频时长")
            srt = await asyncio.to_thread(self.subtitles, request.cues)
            if not request.burn:
                return await asyncio.to_thread(self.artifact, srt)
            output, subtitle_layout = await self.burn_subtitles(source, request.cues)
            return await asyncio.to_thread(self.artifact, output, subtitles=srt.name,
                                           subtitles_burned=True, subtitle_layout=subtitle_layout)
        if request.operation == "extract_audio":
            output = self.new(".wav")
            await self.run("-i", source, "-vn", "-ar", "48000", output)
        elif request.operation == "normalize_audio":
            output = self.new(".wav")
            await self.run("-i", source, "-vn", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11", output)
        else:
            if not request.audio_file:
                raise ValueError("混音需要 audio_file")
            audio = await self.path_async(request.audio_file)
            output = self.new(".mp4")
            await self.run("-i", source, "-stream_loop", "-1", "-i", audio,
                           "-filter_complex",
                           f"[1:a]volume={request.volume}[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0[a]",
                           "-map", "0:v:0", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", output)
        return await asyncio.to_thread(self.artifact, output)
