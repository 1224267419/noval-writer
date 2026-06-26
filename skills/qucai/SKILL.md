---
name: qucai
description: This skill should be used when the user asks to "取材", "做选题", "找短篇小说灵感", "看热榜取材", "根据热榜出题", "生成选题卡", "从短篇小说热榜找题材", or wants to create topic folders and 选题卡 for short fiction in this workspace.
version: 0.1.0
disable-model-invocation: true
---

# 短篇小说取材

按当前工作区的短篇小说流程执行取材，并把结果直接落到文件中。

## 目标

基于短篇小说热榜、平台榜单、社会情绪和高讨论度题材，提炼适合 15000 到 30000 字短篇的选题。

输出必须尽量贴近现有目录 [选题库-2026-04-18/](../../选题库-2026-04-18/) 的组织方式：
- 新建一个选题库目录
- 在目录下创建若干按序号编号的文章文件夹
- 每个文章文件夹至少生成一份 `选题卡.md`
- 如果用户没有额外要求，不自动生成大纲和正文

## 触发后的工作流

### 1. 先确认输入

优先从 `$ARGUMENTS` 提取这些信息：
- 目标平台，例如番茄、知乎盐言、UC、女频短篇、悬疑短篇
- 目标数量，例如 5 个、10 个、20 个
- 是否限定赛道，例如悬疑、现实婚姻、年代、古言宅斗、脑洞爽文
- 是否要求当天热榜、近 7 天热榜、常驻榜单
- 是否只要选题卡，还是额外要 README 总览

如果用户没有说清楚，默认值如下：
- 平台：优先 `fanqie,newrank,xigua,yanyan`
- 数量：10 个
- 产物：选题库目录 + README.md + 每题一个子目录 + 每题一份 `选题卡.md`
- 篇幅定位：严格按短篇，目标完稿 15000 到 30000 字
- 先跑本地命令生成 snapshot：`PYTHONPATH="short_story_daily_mvp_portable" python -m short_story_daily.cli scout --date YYYY-MM-DD --sources fanqie,newrank,xigua,yanyan --output short_story_daily_mvp_portable/data/snapshots/qucai-YYYY-MM-DD.json`
- 再跑本地命令一键生成选题库目录：`PYTHONPATH="short_story_daily_mvp_portable" python -m short_story_daily.cli qucai-generate --snapshot short_story_daily_mvp_portable/data/snapshots/qucai-YYYY-MM-DD.json --date YYYY-MM-DD --count 10 --workspace-root . --output-root .`

### 2. 先跑本地抓取脚本，再补参考信号

优先使用本地 Python 运行时生成 scouting snapshot，而不是直接靠临时网页浏览。

默认执行顺序：
1. 运行 `short_story_daily_mvp_portable/short_story_daily` 的 `scout` 命令，生成 `short_story_daily_mvp_portable/data/snapshots/qucai-YYYY-MM-DD.json`
2. 优先运行 `qucai-generate` 命令，直接生成新的 `选题库-YYYY-MM-DD[/第N批]/` 目录、`README.md` 和每题一份 `选题卡.md`
3. 如果用户要求更明确的平台适配、特殊赛道混搭或更高定制度，再读取 snapshot 里的：
   - `source_status`
   - `high_frequency_signals`
   - `title_patterns`
   - `hook_patterns`
   - `overheated_areas`
   - `opportunity_gaps`
   - `topic_candidates`
   - `confidence`
4. 再结合本地静态参考资料补强判断：
   - `番茄短篇小说/番茄短故事热门题材题库-2026-04-18.md`
   - `番茄短篇小说/公众号短篇题材库-2026-04-18.md`
   - `番茄短篇小说/番茄短故事分类标题库-2026-04-18.md`
5. 仅当用户指定的平台或题材未被 snapshot 覆盖时，才回退到公开网页、搜索结果、热榜页面、平台讨论页、聚合站或相关新闻补足。

来源优先级：
- 先用本地 snapshot
- 再用公开可访问的官方榜单 / 频道页 / 主题页
- 再用官方 app/store 文案、公开作品页和 SEO 页
- 非官方聚合页只作低置信补充

不要把所有渠道的“短篇”视作同一套口径，也不要把某一篇热门文总结到足以让用户直接换皮重写。

如果脚本抓取失败，不要卡住；继续用可访问网页补足，但要在 README 里明确写低置信来源和缺失项。

### 3. 只提炼“适合短篇”的题材

筛选标准：
- 开篇 200 到 500 字内能起爆
- 标题本身具备冲突、身份、反差、秘密、清算、反转中的至少两项
- 证据链或情绪链可以在 12 到 18 章内讲完
- 不依赖庞大世界观或多支线并行
- 结尾必须有明确清算点、揭示点或关系重组点

淘汰这些方向：
- 需要超长铺垫的群像史诗
- 设定过重、解释成本很高的世界观文
- 单靠氛围、没有强事件推进的慢热题
- 主题很散、无法收束到短篇体量的题
- 明显贴着单一热门作品就能一眼看出的换皮题

### 4. 产出目录

默认在当前工作区根目录新建：
- `选题库-YYYY-MM-DD/`

如果同日期目录已存在，则保留旧目录，改为：
- `选题库-YYYY-MM-DD-第2批/`
- `选题库-YYYY-MM-DD-第3批/`

子目录命名规则：
- `01_标题`
- `02_标题`
- 标题尽量直接使用最终推荐标题
- 目录名中避免 Windows 非法字符

### 5. 生成 README.md

README 要包含：
- 本轮扫描时间范围
- 实际使用的来源
- 置信度和原因
- 本批选题的总体判断
- 高频信号
- 过热区与可切入空位
- 优先推荐开写的 3 到 5 个题
- 全部题目列表
- 一句话说明这些题为什么适合当前短篇市场

### 6. 生成 选题卡.md

默认按下面结构写，尽量贴近现有库：

```markdown
# 选题卡

- 主赛道：
- 副赛道：
- 一句话故事：
- 微创新点：
- 为什么值得写：
- 推荐标题：
- 黄金钩子：
- 开篇物件：
- 评论钩子：
- 终局清算点：

## 五段拆解

- 主分类：
- 情节：
- 角色：
- 情绪：
- 背景：
```

同时兼顾用户之前确认过的五段式偏好：主分类、情节、角色、情绪、背景。不要把卡写得臃肿，但这五项要能明确落地。


## 质量要求

- 题目之间要有明显区分，不要只换职业名或关系名
- 新生成的选题库应主动避开工作区中已有选题库的既有标题；允许同赛道近似，但作品名不能完全一致
- 同一批选题的一句话故事、情节骨架和开篇物件也要拉开差异，避免只换名词不换剧情推进
- 至少覆盖 3 个不同赛道，除非用户明确要求单一赛道
- 标题优先用口语化、可视化、强情境表达
- 每个题都要能扩成完整短篇，不要只像一个热搜标题
- 保持节奏意识，避免把明显长篇胚子误判成短篇题

## 文件写入要求

- 优先复用当前工作区现有写法和命名风格
- 直接写入文件，不只在对话里列结果
- 创建文件前先检查父目录是否存在
- 若已存在同名目录且内容非空，不覆盖，改用下一批目录名

## 交付时说明

完成后简要汇报：
- 新建了哪个选题库目录
- 一共生成了多少个题
- 最推荐先写哪 3 个
- 本轮主要用了哪些来源，置信度如何
- 还可以继续接着做大纲或正文
