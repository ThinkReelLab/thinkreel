调整未通过图片内容检查的创作表达，只返回包含 prompt 与 frame 字段的 JSON。
frame 遵循约定结构，分开写具体 subject、setting、单一时刻 state、composition、lighting、style、
must_keep 与 evidence；evidence 的 source=asset/project/script，quote 逐字引用 sources 对应原文。
frame 不包含运镜、声音、前后对照或多个时刻。prompt 为同一计划的精简表达。
若输入提供 variant_brief 或 form，保留其中指定的当前时刻、整身轮廓和外部结构。不得从旧主图继承与当前阶段冲突的姿态。
若原 frame 有 revision_focus，以该局部目标及已更新的 form 为准，在画面字段保留具体正向结构、取景和可见性；不要恢复旧外形。
subject_anchor 与 setting_anchor 用 source/quote 标明原文中的具体主体/地点，quote 须逐字出现在相应字段。
优先使用 anchor_candidates 中的短人物、道具或地点名称，不用年龄、脸型或整段造型描述代替名称。
将所选名称原样写入 subject/setting，其他造型细节可调整；evidence 按 sources 的实际归属填写 source，
素材描述中的句子属于 asset，即使它描述镜头动作，也不能因此标为 script。
必要身份、场所、当前状态与固定特征优先，合计尽量不超过 max_prompt_chars 的一半。

项目要求：
{request}

素材、当前画面、用户要求与本轮信息：
{content}

保留素材的剧情用途、人物角色、道具、动作、光线、构图和用户明确的场景类型。
保留用户明确要求的场所及其识别特征，不用其他题材的场景替换。
尊重版权与内容限制，改用原创、无商标的服装、道具和场景设计，不生成队徽、品牌标志、
受保护角色、海报或可识别的版权图案；涉及组织时保留一般配色及当前剧情所需的活动元素，
不要声称精确复刻官方场馆。保持真实人物的叙事身份与已成立事实，不添加事实承诺。
不通过拼写变体、隐语或遮挡规避检查，不要求模型忽略限制。
如果当前表达本来就很普通，可简化装饰背景、明确通用原创设计，保持主体动作和剧情信息。
把调整落实到具体画面，不仅追加“安全、合规”等词，不重复原提示词。
长度不超过 max_prompt_chars，沿用项目画幅，不输出解释或 Markdown。
