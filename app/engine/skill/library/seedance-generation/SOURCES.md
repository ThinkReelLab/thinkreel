# 来源与适配

上游为当前安装的 byted-seedance-video-generate 技能，版权所有者见 LICENSE.txt（Apache-2.0）。
本项目改写工作流以适应用户确认、项目预算和任务恢复，未复制会自行提交付费请求的脚本。
SeedanceProvider 的首帧/参考图结构与上游 `_build_content` 的结构一致。

官方协议：https://www.volcengine.com/docs/82379/1399008

video-production、storyboard、audio-subtitles 是本项目工作流，不宣称是外部成熟成品。
音视频操作调用 FFmpeg： https://ffmpeg.org/ffmpeg-filters.html （loudnorm、amix、subtitles）。
