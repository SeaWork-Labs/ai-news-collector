---
name: ai-news-collector
description: "每日从固定资讯源、AI HOT 精选与关键词搜索采集 AI 资讯，增量去重入库，经四维质量评分与个性化偏好加权，生成约 20 条精选早报，并支持基于用户反馈的偏好学习。"
display_name: AI 资讯早报生成器
display_name_en: AI News Morning Brief Generator
description_zh: "每日从固定资讯源、AI HOT 精选与关键词搜索采集 AI 资讯，增量去重入库，经四维质量评分与个性化偏好加权，生成约 20 条精选早报，并支持基于用户反馈的偏好学习。"
description_en: "Daily AI news collector: pulls from curated sites, AI HOT picks and keyword search, deduplicates into a local store, scores by a 4-dimension quality model, applies personalized preference weights, and emits a ~20-item morning brief with feedback-based preference learning."
version: 1.0.0
---

# AI 资讯早报生成器 (ai-news-collector)

每日从固定网址 + AI HOT + 关键词搜索采集 AI 资讯，增量存入本地数据库（Excel），经质量精选后生成 **~20 条个性化早报**，并通过用户反馈逐步学习偏好。

设计目标：不是"越多越好"，而是"每条都对用户有实质帮助"。

## 触发条件

用户提到以下任一意图时使用本技能：
- "收集今日资讯" / "跑一下资讯采集" / "生成早报" / "AI早报" / "资讯早报"
- "今天有什么AI新闻" / "看一下最近的AI动态"
- "采集资讯并生成早报"
- 对早报反馈："这条不错" / "不喜欢这类" / "多来点XX" / "少推XX"

## 技能架构

```
ai-news-collector/
├── SKILL.md                          # 本文件
├── scripts/
│   ├── news_manager.py               # 数据库 CRUD（去重、查询、统计）
│   ├── news_filter.py                # 筛选 + 偏好加权 + 早报生成
│   ├── preference_learner.py         # 偏好学习（反馈记录、权重调整）
│   ├── cross_report_dedup.py         # 跨早报内容去重
│   └── collector.py                  # 全流程调度器
├── config/
│   ├── sources.json                  # 采源配置
│   └── preferences.json              # 用户偏好模型
└── data/
    └── news_database.xlsx            # 增量资讯数据库（首次运行自动创建）
```

## 目录配置

早报落盘与"跨早报去重"依赖一个**历史早报目录**。通过环境变量 `AI_NEWS_DIR` 指定（默认取技能目录内的 `data/`）：

- 早报文件命名约定：`AI资讯早报_YYYY-MM-DD.md`（可带 `_v2`/`_v3` 后缀，全部纳入去重扫描）
- 跨早报去重会读取该目录下最近 7 天的早报文件，做内容级同事件去重

> 如需自定义落盘位置（如集中管理多日早报），在运行前设置 `AI_NEWS_DIR` 指向目标目录即可。

## 核心设计理念

#### 质量 > 数量
- 默认输出 **~20 条**精选资讯，每轮迭代可调整数量
- 所有条目必须过质量关卡：是否讲前沿方法、是否能教会什么

#### "能力→场景"而非"能力→能力"
- AI 模型类资讯的摘要必须回答："这个能力提升，对什么场景带来了什么具体影响？"
- AI 产品类资讯的摘要必须回答："这个变化对产品经理的工作方式/形式带来了什么影响？"
- 拒绝纯算力堆叠、纯融资数字、标题党式叙事

#### 可复用 > 可阅读
- 优先选择包含具体方法、流程、框架、检测清单的资讯
- 读者看完要能"带走"一个可立刻套用的工作方法

## 完整工作流程

### 第一阶段：资讯采集

#### 1A. 加载配置

```bash
python scripts/news_manager.py init   # 确保数据库存在
python scripts/news_manager.py stats  # 了解当前数据量
```

读取 `config/sources.json` 和 `config/preferences.json`。

#### 1B. 固定网址采集

对 `sources.json` 中 `type: "web"` 且 `enabled: true` 的每个源，使用 **WebFetch** 工具抓取首页内容。

> 这些网站多为 JS 渲染的 SPA。先尝试 WebFetch，如果返回内容不完整或需要 JS 渲染，则加载 `agent-browser` 技能使用浏览器自动化。

从每个源的首页提取最近 24 小时内的文章，每篇文章提取：`title` / `url` / `published_at` / `summary` / `source_name`。

#### 1B-2. 关键词搜索采集

对 `sources.json` 中 `type: "keyword_search"` 且 `enabled: true` 的每个源，使用 **WebSearch** 工具执行搜索。

- 对每个源的 `search_queries` 数组，逐个执行 WebSearch
- 每个搜索词取 Top N 条结果（按 `results_per_query` 配置）
- 从搜索结果中提取：`title`、`url`、`snippet`（作为初版摘要）、`source_name`

**去重与合并**：关键词搜索可能返回与固定网址采集相同内容，通过 URL 去重；同一文章被多个搜索词命中时只保留一次。

#### 1C. AI HOT 采集

使用 curl 调用 AI HOT 公开精选 API（必须带 User-Agent）：

```bash
UA="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
SINCE=$(date -u -d '24 hours ago' +%Y-%m-%dT%H:%M:%SZ)
curl -sH "User-Agent: $UA" "https://aihot.virxact.com/api/public/items?mode=selected&since=$SINCE&take=50"
```

解析返回的 JSON，提取 items 数组，转换为统一格式。

> AI HOT 为第三方公开精选源，无需鉴权即可调用；若不可用，仅使用固定网址源并在早报中注明。

### 第二阶段：数据存储

#### 2A. 标准化入库

将两个来源的原始数据合并，调用 collector.py 入库，或直接在 Python 中调用 `merge_items()` 和 `add_news_items()` 函数。

#### 2B. AI 智能增强

入库前，对每条资讯做增强：

**1. 资讯类型分类**（阅读标题和摘要判断）：
- **AI技术**：大模型/算法/框架/能力突破。摘要必须回答"能力跃迁→场景影响"
- **AI产品与应用**：产品发布/应用案例/工具/工作方式变革。摘要必须回答"变革→对工作方式的影响"
- **行业动态**：融资/政策/公司动态。排除纯融资/纯算力/人事八卦
- **产品经理**：方法论/案例分析/工具推荐
- **工作流工具**：Dify/扣子Coze 等低代码 AI 工作流平台的搭建教程、节点编排、多Agent 协作。摘要必须回答"技巧→效率提升"
- **Agent工具**：覆盖所有 AI Agent 工具（SeaWork / Qoder / TRAE Work / Cursor / Claude Code / SeaWork / Devin / AutoGen / CrewAI 等）的新版本功能、使用技巧、对比、提效。摘要必须回答"新功能/技巧→对 PM 工作/Agent 开发的影响"
- **toG企业服务**：政务/智慧城市/企业服务平台
- **科技综合**
- **AI工具**：近期新颖的 AI 工具 / 开源工具类资讯。不限 toB/toC/toG，只看"新不新"和"对工作有没有潜在帮助"。摘要必须回答"亮点→适用场景"

**2. 生成高质量摘要（硬性要求）**：

- **AI技术类**：
  ```
  能力跃迁：[具体的模型能力提升，含关键数据]
  场景影响：[这个能力提升对哪些具体场景带来什么实质影响]
  ```
- **AI产品与应用类**：
  ```
  变革点：[产品/工具/方法的变化，含关键事实]
  对产品经理的影响：[工作方式/流程/技能/模板的具体变化]
  ```
- **产品经理类**：摘要必须包含"可复用"元素（流程、模板、检测清单、决策框架）
- **工作流工具类**：
  ```
  技巧/功能：[Dify/扣子的具体新功能或搭建技巧，含关键操作步骤或配置要点]
  效率提升：[对搭建效率、自动化程度、团队协作的具体提升，优先含量化数据]
  ```
- **AI 工具类**：
  ```
  亮点：[工具的核心能力/独特之处，含关键特性/技术栈/差异化]
  适用场景：[这个工具能直接用在哪些工作场景/对日常工作有什么潜在帮助]
  ```
- **Agent工具类**：
  ```
  新功能/技巧：[工具的具体新版本功能或使用技巧，含关键操作说明]
  对PM的影响：[该功能如何改变产品经理的工作流程，含具体节省的时间或提效数据]
  ```
- **行业动态类**：摘要必须包含"对产品经理/企业的具体影响或预警"，而非单纯事实陈述

**摘要通用标准**：
- 80-200 字，拒绝标题党式一句话摘要
- 优先包含具体数字（百分比、时间、金额、条数）
- 优先包含可操作结论（"可以立刻做 X"）

**3. 识别发布机构**：从来源或内容中提取发布机构名称。

**排除规则**（直接不入库）：
- AI 编程/Coding 工具类（Copilot/Codex/Cursor/AI IDE 等开发工具）
- 纯代码技术实现、编程语言特性（除非涉及产品方法论）

#### 2C. 入库去重

Excel 数据库列结构：`收集日期 | 发布日期 | 资讯标题 | 资讯类型 | 摘要 | 资讯来源 | 发布机构 | 原文地址 | 来源类型 | AIHOT分类`

去重逻辑：以 **原文地址 (URL)** 为唯一键，已存在则跳过。

#### 2D. 跨早报内容去重

**问题背景**：同一新闻事件常被多个平台错峰报道。仅靠 URL 去重无法识别，必须做内容级去重。

**实现位置**：`scripts/cross_report_dedup.py`，在第二阶段入库去重后、第三阶段初筛过滤前执行。

**去重步骤**：
1. **扫描已发送早报**：用 glob 找 `$AI_NEWS_DIR/AI资讯早报_YYYY-MM-DD*.md`，按修改时间倒序取最近 7 天的文件。
2. **从已发送早报中提取条目指纹**：提取标题、摘要、来源、链接，分词后提取**核心实体**（公司名/产品名/模型名/工具名）和**主题词**。
3. **相似度比对**（任一命中即视为重复）：
   - 核心实体相同（如"Kimi K3""扣子 3.0"完全一致）→ 强信号
   - 标题 Jaccard 相似度 ≥ 0.5
   - 摘要前 80 字重合度 ≥ 0.6
   - 三维度累计 ≥ 0.6 → 视为同事件重复
4. **保留判断**：重复条目不入选今日早报；同一事件若有重大新进展（如"K3 发布"→"K3 价格争议"）视为新事件可重新入选。
5. **降权处理（灰色地带）**：相似度 0.4-0.6 之间的条目降权 50%，让高质量新条目优先。

**调用方式**：

```python
from cross_report_dedup import CrossReportDedup
import os

history_dir = os.environ.get("AI_NEWS_DIR", "data")
dedup = CrossReportDedup(history_dir=history_dir, lookback_days=7, similarity_threshold=0.6)
candidates = [...]  # 当前候选资讯列表
deduped = dedup.deduplicate(candidates)  # 返回 (保留, 剔除)
```

### 第三阶段：初筛过滤

保留符合以下任一主题的：
- **AI 相关**（AI技术、AI产品与应用、行业动态、AI 工具中的AI部分）
- **产品经理相关**（产品设计、方法论、案例）
- **toG 企业服务平台建设相关**（政务、智慧城市、企业服务）

Agent 需做更智能的判断：有些文章标题不含关键词但内容高度相关，应能识别并标记。

### 第四阶段：质量精选

#### 4A. 质量评分（四维加权，满分 1.0）

| 维度 | 权重 | 判断标准 |
|------|------|---------|
| 前沿性（frontier） | 40% | 是否讲前沿信息/新方法/能力跃迁？是否有新数据或独家观点？ |
| 方法论（method） | 30% | 是否表达了新的思维或工作方法？是否有可复用的框架/流程/模板？ |
| 可教学性（teachable） | 20% | 看完能否真正学到什么？是否有具体数字、操作步骤、对比数据？ |
| 来源权威（authority） | 10% | 来源是否可靠？作者是否专业？ |

#### 4B. 直接过滤规则（以下类型直接排除）

| 过滤类型 | 特征 | 示例 |
|---------|------|------|
| 标题党 | 含"震惊""爆炸""颠覆""炸裂"等无信息量的夸张词 | "AI 即将颠覆全部行业" |
| 纯算力堆叠 | 仅报道算力参数、数据中心投资、GPU 数量 | "N 公司发布万亿参数模型" |
| 速览合集 | 多条新闻的简短摘要拼凑，每条信息密度极低 | "XX 早报""XX 速览" |
| 纯融资新闻 | 仅报道融资金额，无产品/技术里程碑 | "X 公司融资 5 亿美元" |
| 人事八卦 | 离职/入职/诉讼/撕逼，除非影响技术路线 | "X 公司 Y 高管离职" |
| 浅显共识 | 所有人都在说的、没有新增信息量的内容 | "AI 正在改变世界" |

**例外**：纯融资新闻如包含"产品/技术里程碑意义"可保留。

#### 4C. 精选输出

- 对通过过滤的条目按 **质量分降序** 排列
- 取 Top N（按 `preferences.json` 中 `display_target` 配置的数量，默认 20）
- 在最终早报中每条标注 `⭐质量分`

#### 4D. 分配比例

精选后按偏好分配：
- **80%** 来自命中偏好关键词的条目
- **20%** 来自未命中偏好但质量分高的探索内容

### 第五阶段：偏好加权 - 早报生成

#### 5A. 偏好模型

`config/preferences.json` 定义多个偏好维度（可按需增删任意维度，例如企业金融服务、特定行业等），每个维度含 `weight` / `keywords` / `abstract_template`。内置维度示例：

| 维度 | 默认权重 | 覆盖内容 |
|------|---------|---------|
| ai_models | 0.75 | 大模型能力跃迁对场景的实质影响 |
| ai_products | 0.95 | AI产品落地 + 对产品经理工作方式/形式的变革（最高优先级） |
| pm_related | 0.92 | 产品经理方法论 + AI时代产品工作流变革 |
| workflow_tools | 0.95 | Dify/扣子Coze 工作流搭建技巧、节点编排、多Agent协作 |
| pm_agent_tools | 0.95 | 面向 PM 的 AI Agent 工具 + Skill 推荐 |
| ai_tools | 0.88 | 近期新颖的 AI 工具/开源工具类资讯 |
| tog_platform | 0.72 | toG政务、企业服务平台 |
| 探索 | — | 未命中偏好的高质量内容（占 20%） |

**维度权重调整示例**（在 preferences.json 中修改）：
- 想提高 toB/toG 占比：调高 `ai_products` 中各 `scenario_weights`（toB/toG 高于 toC）
- 想新增"企业金融服务"维度：在 `preferred_topics` 中增加该维度及 `keywords`，weight 设为合适值

#### 5B. 生成早报

调用 `build_morning_report()` 生成 Markdown 早报，格式如下：

```markdown
# 📰 AI 资讯早报（精选版）· 2026年07月14日

> 精选 **20 条**高质量资讯 · 按质量分排序
> 评分维度：前沿性 40% + 方法论 30% + 可教学性 20% + 来源权威 10%

## 🤖 AI技术（6 条）

**1. 标题**  `⭐0.91`
   📅 07/13 15:00  |  📍 来源
   > 能力跃迁：[具体能力提升+关键数据]。场景影响：[对什么场景带来什么实质影响]。
   🔗 https://...

## 🚀 AI产品与应用（8 条）

**7. 标题**  `⭐0.87`
   📅 07/13 21:00  |  📍 来源
   > 变革点：[产品/方法的具体变化]。对产品经理的影响：[工作方式/流程/技能的具体变化]。
   🔗 https://...

## 📋 产品经理（4 条）

**15. 标题**  `⭐0.89`
   📅 07/13 15:00  |  📍 来源
   > [完整摘要，必须包含可复用方法/流程/模板]
   🔗 https://...

## 🔧 工作流工具（N 条）
## 🤖 Agent工具（N 条）
## 🛠️ AI 工具（N 条）
## 🏛️ toG企业服务（N 条）
## 🔍 探索（N 条）

---

💡 **本次排除的资讯**：PixVerse 融资（纯融资）、Meta 数据中心（纯算力）等
📊 **统计**: 精选 20 条 · 覆盖 N 个主题
⏰ **新鲜度**: 最佳窗口 X 条 / 近 2 周 Y 条 / 2-4 周 Z 条 / 超龄剔除 W 条
📅 **生成时间**: 2026-07-14 08:30
```

**展示要求**：
- 每条必须标注质量分 `⭐0.XX`
- 各类型摘要必须按对应结构模板书写
- 发布日期强制显示 `📅 MM/DD HH:MM`
- 摘要 80-200 字
- 底部列出被排除的资讯及排除原因
- **新鲜度**：超过 `freshness.max_age_days`（默认 30 天）的资讯直接剔除；7-14 天轻度降权、14-30 天重度降权；每条标注 `⏰ X 天前`

### 第六阶段：用户反馈 - 偏好学习

早报发出后，**主动询问用户反馈**：

> 以上是今日早报。你觉得哪些内容对你有价值？哪些想少看或不看？

当用户给出反馈时：
1. **立即应用**：修改 `preferences.json`，调整权重、关键词、过滤规则
2. **立即重跑**：用新偏好重新生成早报，让用户看到变化
3. 如果反馈涉及文章结构，直接更新本 SKILL.md 的摘要模板

**反馈类型及响应**：

| 反馈类型 | 操作 |
|---------|------|
| 喜欢某条 | 对应主题权重 +0.02，主题关键词扩充 |
| 不喜欢/排除某条 | 对应主题权重 -0.05，关键词加入排除列表 |
| 改变呈现方式 | 更新摘要模板，立即重写所有摘要并重跑 |
| 改变数量/质量 | 更新 `display_target` 和过滤规则，立即应用 |

**每次运行前检查** `preferences.json` 的 `feedback_history`，了解用户最新偏好和最近一次反馈。

## 与 AIHOT 技能的协作

本技能与 AIHOT 技能是**互补关系**：
- **AIHOT 技能**：当用户只想知道"今天AI圈发生了什么"，快速拉取精选并展示
- **本技能**：当用户需要完整的"采集→存储→精选→早报→学习"工作流

## 常见操作指引

### 新增采源

编辑 `config/sources.json`，在 `sources` 数组中添加新条目。支持三种类型：

| 类型 | 说明 | 必需字段 |
|------|------|---------|
| `web` | 固定网址抓取 | `url`, `name` |
| `api` | API 数据源 | `url`, `api_params` |
| `keyword_search` | 关键词搜索 | `search_queries`, `results_per_query`, `preference_dimension` |

### 查看偏好状态

```bash
python scripts/preference_learner.py weights
python scripts/preference_learner.py stats
```

### 查看数据库统计

```bash
python scripts/news_manager.py stats
```

### 仅重新生成早报（不采集）

```bash
python scripts/collector.py --report-only --aihot /tmp/items.json
```

### 调试跨早报去重

```bash
# 查看已加载的历史早报条目数 + 部分实体
python scripts/cross_report_dedup.py "$AI_NEWS_DIR"

# 在 Python 中对候选列表做去重
python -c "
from cross_report_dedup import CrossReportDedup
import os
dedup = CrossReportDedup(os.environ.get('AI_NEWS_DIR','data'), lookback_days=7)
candidates = [{'title': '...', 'summary': '...'}, ...]
kept, removed = dedup.deduplicate(candidates)
print(f'剔除 {len(removed)} 条重复')
"
```

## 错误处理

- **网页抓取失败**：跳过该源，在输出中注明，继续采集其他源
- **AIHOT API 不可用**：仅使用固定网址源，生成早报时注明
- **Excel 写入失败**：检查文件是否被占用，重试一次
- **偏好文件损坏**：使用默认偏好（权重全 0.5）

## 输出规范

1. **采集阶段**：简要报告各源采集情况（几条新/几条重复），注明跳过/失败的源，分别统计 web/api/keyword_search 三类源的产量
2. **早报阶段**：~20 条精选、清晰分组（AI技术 / AI产品与应用 / 产品经理 / 工作流工具 / AI工具 / Agent工具 / toG企业服务 / 行业动态 / 探索）、编号贯穿、每条含质量分+完整摘要+发布日期+链接
3. **所有条目均需符合对应类型的摘要模板**（能力→场景 / 变革→影响 / 技巧→效率 / 新功能→对PM影响 / 亮点→适用场景）
4. **自动过滤**：AI 编程/Coding 类 + 标题党 + 纯算力 + 速览合集 + 纯融资 + 人事八卦
5. **结尾**：列出被排除的资讯 + 主动询问偏好反馈
6. **不暴露内部细节**：不显示 API 调用细节、文件路径、中间 JSON
