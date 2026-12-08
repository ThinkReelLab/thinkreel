# 第三方材料与许可边界

根目录 `LICENSE` 是 ThinkReel 自有代码公开版本的 AGPL-3.0-only 许可证；
`LICENSE.commercial.md` 是须另行约定的商业授权选项。两者均不覆盖第三方已经授予的权利。
本清单记录当前源码中的已知上游声明；它不是依赖树的完整许可审计。

`app/engine/` 的原创 Python 源码按 ThinkReel 的 AGPL-3.0-only 或商业授权选项许可，
不属于下表中的第三方材料。

| 材料 | 已有权利声明及许可 | 随附材料 |
| --- | --- | --- |
| `app/engine/skill/library/seedance-generation/` | 基于 byted-seedance-video-generate 的工作流适配；Apache-2.0 | 该目录的 `SOURCES.md`、`LICENSE.txt` |
| React、React DOM、Scheduler 及前端构建产物中的依赖代码 | 依各自许可证；React 系列为 MIT，构建产物保留已有许可注释 | 安装后的对应包 LICENSE 及下述前端声明 |
| Python 与前端其他外部依赖 | 依各包许可证，不能由本项目许可证替代 | `pyproject.toml`、锁文件及安装后的包元数据和许可文本 |
| `docs/demo/` 的解说音轨 | 由 macOS 已安装的 Tingting 语音合成输出；不包含语音模型或系统软件，相关使用条件不由 AGPL 或商业 EULA 替代 | [演示来源说明](docs/demo/README.md) |

Apache-2.0 完整许可随源码保存在
[`app/engine/skill/library/seedance-generation/LICENSE.txt`](app/engine/skill/library/seedance-generation/LICENSE.txt)。
保留所有现有文件头和来源声明；修改上游文件时还须依原许可标明修改，若上游提供 NOTICE，
分发时须依其要求一并保留。商业交付标识只添加到没有这些上游声明的自有文件副本。

前端已捆绑的 React、React DOM 与 Scheduler 使用以下 MIT 许可声明：

Copyright (c) Meta Platforms, Inc. and affiliates.

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in
all copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN
THE SOFTWARE.

交付源码不捆绑 `.venv` 或 `node_modules`。安装外部依赖会取得各自独立的包和许可；
如果另行分发环境、容器或更多依赖，必须根据实际分发内容补齐其完整许可及 NOTICE。
不能只附本文件就认为已满足所有第三方许可条件。
