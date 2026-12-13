# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""Compose a paced montage from independently prepared images and archived endpoints."""
import asyncio
import re


FPS = 30


def montage_frames(seconds, count, *, rapid=False):
    total = round(seconds * FPS)
    if not 3 <= count <= 12:
        raise ValueError("请填写 3–12 个蒙太奇阶段")
    intro = min(30, round(total * .12))
    end = min(round(total * .70), intro + count * (29 if rapid else 32))
    weights = [1.22 - .44 * i / (count - 1) for i in range(count)] if rapid else [1] * count
    cuts = [intro + round((end - intro) * sum(weights[:i]) / sum(weights)) for i in range(count + 1)]
    beats = [b - a for a, b in zip(cuts, cuts[1:])]
    if min(beats) < 7:
        raise ValueError("镜头太短，无法清楚呈现所有蒙太奇阶段")
    return [intro, *beats, total - end]


async def render_montage(media, original, images, seconds, ratio, resolution, *,
                         motion="alternate", endpoints=None, rapid=False):
    frames = montage_frames(seconds, len(images), rapid=rapid or endpoints is not None)
    source = await media.path_async(original) if original else None
    if source and await media.duration(source) + .06 < seconds:
        raise ValueError("原片时长不足，无法保留完整镜尾和声音")
    if not source and not endpoints:
        raise ValueError("蒙太奇缺少起幅和收幅")
    width, height = media.dimensions(ratio, resolution)
    total = sum(frames)
    ending = total - frames[-1]
    terminal_cut = ending + min(round(frames[-1] * .46), 66)
    zoom_w, zoom_h = round(width * .94 / 2) * 2, round(height * .94 / 2) * 2
    normalize = (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                 f"crop={width}:{height},setsar=1")
    args = ["-i", source] if source else []
    filters = []
    if endpoints:
        timeline = list(zip([endpoints[0], *images, endpoints[1]], frames, strict=True))
    else:
        timeline = list(zip(images, frames[1:-1], strict=True))
        filters.extend([f"[0:v]fps={FPS},{normalize},split=3[head][terminal][tail]",
                        f"[head]trim=end_frame={frames[0]},setpts=PTS-STARTPTS[h]",
                        f"[terminal]trim=start_frame={ending}:end_frame={terminal_cut},setpts=PTS-STARTPTS,"
                        f"crop={zoom_w}:{zoom_h},scale={width}:{height},setsar=1[r]",
                        f"[tail]trim=start_frame={terminal_cut}:end_frame={total},setpts=PTS-STARTPTS[t]"])
    slots = [] if endpoints else ["[h]"]
    for index, (image, length) in enumerate(timeline):
        input_index = index + bool(source)
        args.extend(("-i", await media.path_async(image)))
        impulse = f"(1-pow(1-on/{length},3))"
        push, pull = f"1.02+0.11*{impulse}", f"1.13-0.11*{impulse}"
        move, bias = {
            "locked": ("1", "0.5"), "push": (push, "0.5"), "pull": (pull, "0.5"),
            "drift": ("1.12", f"(0.22+0.56*{impulse})"),
            "alternate": (push, "0.33") if index % 2 == bool(endpoints) else (pull, "0.67"),
        }[motion]
        if endpoints and index == len(timeline) - 1:
            move, bias = f"1+0.12*on/{length}", "0.5"
        filters.append(
            f"[{input_index}:v]{normalize},zoompan=z='{move}':x='(iw-iw/zoom)*{bias}':"
            f"y='(ih-ih/zoom)*0.5':d={length}:s={width}x{height}:fps={FPS},setsar=1[m{index}]")
        slots.append(f"[m{index}]")
    if not endpoints:
        slots.extend(("[r]", "[t]"))
    filters.append("".join(slots) + f"concat=n={len(slots)}:v=1:a=0[v]")
    output = media.new(".mp4")
    try:
        has_audio = bool(source and re.search(r"Stream .*Audio:", await media.probe(source)))
        await media.run(*args, "-filter_complex_threads", 1, "-filter_complex", ";".join(filters),
                        "-map", "[v]", *(("-map", "0:a:0?") if source else ()), "-t", str(seconds),
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "fast",
                        "-c:a", "copy", "-movflags", "+faststart", output)
        if abs(await media.duration(output) - seconds) > .08:
            raise ValueError("蒙太奇合成时长与原镜头不一致")
        return await asyncio.to_thread(media.artifact, output, has_audio=has_audio, seconds=seconds,
                                       montage={"fps": FPS, "frames": frames, "motion": motion})
    except BaseException:
        output.unlink(missing_ok=True)
        raise
