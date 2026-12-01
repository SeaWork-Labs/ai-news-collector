"""
跨早报内容去重（v1.2 新增）

读取最近 N 天的已发送早报文件（AI资讯早报_YYYY-MM-DD*.md），
对候选资讯列表做"核心实体+主题词"指纹匹配，剔除同事件重复条目。

设计原则：
- 同一新闻事件多平台错峰报道，仅 URL 去重无法识别
- 仅对"同事件"去重，不阻断"同主题不同视角"（如 Dify 2026 引擎 vs Dify 选型指南）
- 保留"重大新进展"作为新事件（如 K3 发布 vs K3 价格争议 → 视为新事件）
- 阈值 0.4-0.6 的"半重复"降权 50%，让高质量新条目优先
- 默认扫描最近 7 天，阈值默认 0.6
"""

from __future__ import annotations
import os
import re
import glob
import json
from datetime import datetime, timedelta
from typing import List, Dict, Tuple, Optional

# 停用词（标题/摘要分词时过滤）
STOP_WORDS = set(
    "的 了 是 在 和 与 及 或 为 把 被 让 给 用 上 下 里 中 对 向 从 这 那 啊 吗 呢 吧 "
    "也 都 还 但 而 但 和 之 其 之 于 以 因 由 于 一 个 一 一些 任何 每 各 本 此 "
    "我们 他们 你 我 你 您 他 她 它 大家 各位 该 本 某 一些 这 那 这些 那些 "
    "今天 昨天 明天 之前 之后 现在 未来 过去 近期 长期 短期 "
    "一个 一些 一直 已经 仍然 仍然 还是 再次 重新 全新 "
    "推出 发布 上线 升级 更新 亮相 见面 公开 "
    "新 旧 大 小 多 少 高 低 强 弱 早 晚 远 近 快 慢 真 假 "
    "如何 怎么 什么 哪些 为何 是否 "
    "通过 进行 实现 完成 达到 取得 带来 推出 提供 包含 涉及 覆盖 支持 适配 兼容"
    .split()
)

# 核心实体类型：模型/产品/工具/公司/事件
ENTITY_PATTERNS = [
    # 模型名（带版本号）
    r"GPT[-\s]?\d+(?:\.\d+)?",
    r"Claude\s+(?:Sonnet|Opus|Haiku|Fable)\s*\d*",
    r"Gemini\s*\d+(?:\.\d+)?",
    r"Kimi\s*K?\d+(?:\.\d+)?",
    r"GLM[-\s]?\d+(?:\.\d+)?",
    r"Nemotron\s*\d+(?:\s+Embed)?",
    r"Wan[-\s]?Streamer",
    r"LongCat",
    r"Doubao[-\s]?\d*",
    r"Minimax\s*\d*",
    r"DeepSeek",
    r"Qwen",
    # 产品/工具名
    r"Qoder(?:Work|Work)?",
    r"Qoder\s+\d+\.\d+\.\d+",
    r"WorkBuddy",
    r"Codex",
    r"扣子(?:\s*\d+\.\d+)?",
    r"Coze(?:\s*\d+\.\d+)?",
    r"Dify",
    r"Dify\s*\d+\.\d+(?:\.\d+)?",  # Dify 版本号专匹配
    r"OpenClaw",
    r"TRAE(?:\s+Work)?",
    r"SOLO",
    # 公司/平台
    r"Anthropic", r"OpenAI", r"NVIDIA", r"阿里(?:云|巴巴)?", r"腾讯", r"字节(?:跳动)?",
    r"月之暗面", r"美团", r"华为", r"智谱", r"百川", r"商汤", r"阶跃(?:星辰)?",
    r"Minimax", r"通义(?:实验室)?",
    # === v1.4 新增：Agent 工具主题词（用于"同主题不同文章"识别）===
    r"Cursor", r"Claude\s+Code", r"Cline", r"Aider", r"Devin",
    r"v0(?:\.dev)?", r"Bolt\.new", r"Lovable", r"Replit\s+Agent",
    r"Manus", r"AutoGPT", r"AgentGPT", r"GPT-4o\s+Agent",
    r"Operator", r"AutoGen", r"CrewAI", r"MetaGPT",
    r"LangChain", r"LangGraph", r"LlamaIndex",
    r"RAG", r"Tool\s*Use", r"Function\s*Calling",
    r"多\s*Agent", r"Multi[\s\-]?Agent",
    # === v1.4 新增：WorkBuddy Skill 名称（主题级去重）===
    r"Product\s*Manager\s*Toolkit",
    r"Competitive\s*Analysis",
    r"Feedback\s*Analyzer",
    r"Sentiment\s*Monitor",
    r"Excel\s*Master",
    r"PPT\s*Generator",
    r"Content\s*Creator",
    r"File\s*Organizer",
    r"Market\s*Research\s*Assistant",
    r"Sales\s*Analytics",
    r"SkillHub", r"Skills?\s*推荐", r"必装\s*Skill",
    r"find[\-\s]?skills", r"agent[\-\s]?browser",
    r"agent[\-\s]?memory", r"self[\-\s]?improving[\-\s]?agent",
    r"weread[\-\s]?skills", r"ima[\-\s]?skills",
]

# v1.4 新增：主题级去重词表（命中即视为"同主题"）
# 用于识别"PM Skill 推荐"这类每次换文章但主题重复的资讯
TOPIC_PATTERNS = [
    r"必装\s*Skill",
    r"Skill\s*推荐",
    r"Skill\s*评测",
    r"Skill\s*测评",
    r"Skills?\s*合集",
    r"Skills?\s*实战",
    r"Product\s*Manager\s*Toolkit",
    r"按岗位.*Skill",
    r"Dify\s+1\.\d+",  # Dify 版本主题（如 1.14 / 1.16）
    r"扣子\s+3\.\d+",  # 扣子 3.0 主题
    r"Coze\s+3\.\d+",
    r"WorkBuddy.*技巧",  # WorkBuddy 提效技巧主题
    r"WorkBuddy.*Skill",
    r"WorkBuddy.*提效",
    r"AI\s*办公.*对比",
    r"国产\s*Work\s*Agent",
    r"AI\s*Agent\s*工具\s*对比",
    r"AI\s*Agent\s*横评",
]

# 工具/平台版本时间线（用于判定"内容是否过时"）
# 当文章讲某工具的 X.Y 版本，但当前最新版本已到 X.Z (Z>Y) 时，视为"内容过时"提示
KNOWN_VERSION_TIMELINE = {
    "Dify": "1.16",        # 当前最新（2026-08）
    "扣子": "3.0",
    "Coze": "3.0",
    "WorkBuddy": "2.x",    # 假设
    "Qoder": "0.x",
    "TRAE Work": "1.x",
}


def extract_topic_tags(text: str) -> List[str]:
    """从文本中提取主题标签（同主题去重用）"""
    tags = []
    for pattern in TOPIC_PATTERNS:
        matches = re.findall(pattern, text, re.IGNORECASE)
        for m in matches:
            norm = re.sub(r"\s+", " ", str(m)).strip()
            if norm and norm not in tags:
                tags.append(norm)
    return tags


def extract_entities(text: str) -> List[str]:
    """从文本中提取核心实体（模型/产品/工具/公司/事件名）"""
    entities = []
    for pattern in ENTITY_PATTERNS:
        matches = re.findall(pattern, text, re.IGNORECASE)
        for m in matches:
            norm = re.sub(r"\s+", " ", m).strip()
            if norm and norm not in entities:
                entities.append(norm)
    return entities


def tokenize(text: str) -> List[str]:
    """分词：英文按词、中文按 1-2 字滑动，去停用词"""
    text = text.lower()
    # 保留中文连续片段 + 英文单词
    tokens = []
    # 英文单词
    for word in re.findall(r"[a-z0-9][a-z0-9._-]+", text):
        if word and word not in STOP_WORDS and len(word) > 1:
            tokens.append(word)
    # 中文 2-gram（去掉停用词）
    cn_text = re.sub(r"[^\u4e00-\u9fa5]+", " ", text)
    cn_chars = [c for c in cn_text.split() if c]
    cn_str = "".join(cn_chars)
    for i in range(len(cn_str) - 1):
        gram = cn_str[i : i + 2]
        if gram not in STOP_WORDS:
            tokens.append(gram)
    # 单字高频词（仅保留有信息量的）
    for ch in cn_str:
        if ch not in STOP_WORDS and len(ch) == 1 and "\u4e00" <= ch <= "\u9fff":
            tokens.append(ch)
    return tokens


def jaccard_similarity(a: List[str], b: List[str]) -> float:
    """Jaccard 相似度：交集 / 并集"""
    set_a, set_b = set(a), set(b)
    if not set_a or not set_b:
        return 0.0
    return len(set_a & set_b) / len(set_a | set_b)


def text_similarity(a: str, b: str) -> float:
    """基于分词的 Jaccard 相似度"""
    return jaccard_similarity(tokenize(a), tokenize(b))


def summary_overlap(a: str, b: str, head_len: int = 80) -> float:
    """摘要前 N 字的字面重合度"""
    a_head = a[:head_len]
    b_head = b[:head_len]
    if not a_head or not b_head:
        return 0.0
    # 简单字符级最长公共子串 / 总长
    lcs = _lcs_length(a_head, b_head)
    return lcs / max(len(a_head), len(b_head))
    """计算两个字符串的最长公共子串长度（截断到 200 字符避免 O(n²) 爆炸）"""
    a = a[:200]
    b = b[:200]
    n, m = len(a), len(b)
    if n == 0 or m == 0:
        return 0
    dp = [0] * (m + 1)
    max_len = 0
    for i in range(1, n + 1):
        prev = 0
        for j in range(1, m + 1):
            cur = dp[j]
            if a[i - 1] == b[j - 1]:
                dp[j] = prev + 1
                if dp[j] > max_len:
                    max_len = dp[j]
            else:
                dp[j] = 0
            prev = cur
    return max_len


class CrossReportDedup:
    """
    跨早报内容去重器

    用法：
        dedup = CrossReportDedup(history_dir=os.environ.get('AI_NEWS_DIR', 'data'), lookback_days=7)
        candidates = [...]  # 当前候选资讯列表，每条需含 title/summary/url/source_name
        deduped, removed = dedup.deduplicate(candidates)
    """

    def __init__(self, history_dir: str, lookback_days: int = 7, similarity_threshold: float = 0.6):
        self.history_dir = history_dir
        self.lookback_days = lookback_days
        self.similarity_threshold = similarity_threshold
        self.history_items: List[Dict] = []  # 已发送早报条目（含 date/title/summary/entities）
        self._load_history()

    def _load_history(self) -> None:
        """扫描最近 N 天的早报文件，解析条目"""
        pattern = os.path.join(self.history_dir, "AI资讯早报_*.md")
        all_files = glob.glob(pattern)
        if not all_files:
            return

        # 按文件名日期排序，取最近 N 天
        dated_files = []
        for fp in all_files:
            m = re.search(r"(\d{4}-\d{2}-\d{2})", os.path.basename(fp))
            if m:
                try:
                    d = datetime.strptime(m.group(1), "%Y-%m-%d").date()
                    dated_files.append((d, fp))
                except ValueError:
                    continue
        dated_files.sort(key=lambda x: x[0], reverse=True)

        cutoff = datetime.now().date() - timedelta(days=self.lookback_days)
        recent = [(d, fp) for d, fp in dated_files if d >= cutoff]

        # 解析每份早报的条目
        for d, fp in recent:
            try:
                items = parse_report_file(fp, report_date=d.isoformat())
                self.history_items.extend(items)
            except Exception:
                continue

    def deduplicate(self, candidates: List[Dict]) -> Tuple[List[Dict], List[Dict]]:
        """
        对候选列表做跨早报去重

        Args:
            candidates: 候选资讯列表，每条需含 title/summary

        Returns:
            (保留的条目列表, 被剔除的条目列表+剔除原因)
        """
        if not self.history_items:
            return candidates, []

        kept, removed = [], []
        for item in candidates:
            title = item.get("title", "")
            summary = item.get("summary", "")
            is_dup, dup_with = self._is_duplicate(title, summary)
            if is_dup:
                removed.append({**item, "_dup_reason": dup_with})
                continue
            # v1.4 新增：主题级去重（针对 PM Skill / WorkBuddy 技巧 等"同主题不同文章"）
            is_topic_dup, topic_dup_with = self._is_topic_duplicate(title, summary)
            if is_topic_dup:
                # 主题级重复 → 降权 60%（保留但标记）
                item["_topic_dup"] = True
                item["_topic_reason"] = topic_dup_with
                item["_weight_penalty"] = 0.4
            # v1.4 新增：内容过时检测（针对 Dify/扣子 等版本号主题）
            stale_check = self._is_stale_content(title, summary)
            if stale_check["is_stale"]:
                item["_is_stale"] = True
                item["_stale_reason"] = stale_check["reason"]
                # 内容过时不直接剔除，但大幅降权
                item["_weight_penalty"] = item.get("_weight_penalty", 1.0) * 0.3
            # 检查是否"半重复"，若是则降权 50%
            is_half, half_with = self._is_half_duplicate(title, summary)
            if is_half:
                item["_half_dup"] = True
                item["_half_reason"] = half_with
                # 降权（在调用方根据 _half_dup 标记处理）
            kept.append(item)
        return kept, removed

    def _is_topic_duplicate(self, title: str, summary: str) -> Tuple[bool, Optional[str]]:
        """v1.4 新增：主题级去重
        针对"PM Skill 推荐 / WorkBuddy 提效技巧"等每次换文章但主题重复的资讯。
        候选与历史条目若命中同一主题标签且距离 ≤ 3 天，视为同主题 → 降权 60%。
        """
        cand_topics = set(extract_topic_tags(title + " " + summary))
        if not cand_topics:
            return False, None

        from datetime import date
        try:
            today = date.today()
        except Exception:
            return False, None

        for hist in self.history_items:
            h_title = hist.get("title", "")
            h_summary = hist.get("summary", "")
            h_date_str = hist.get("report_date", "")
            try:
                h_date = datetime.strptime(h_date_str, "%Y-%m-%d").date()
            except Exception:
                continue
            # 仅对近 3 天的主题重复做降权（更早的不算）
            if (today - h_date).days > 3:
                continue
            h_topics = set(extract_topic_tags(h_title + " " + h_summary))
            # 主题标签交集 ≥ 1 即视为同主题
            common = cand_topics & h_topics
            if common:
                reason = (
                    f"⚠️ 与 {h_date_str} 早报《{h_title}》同主题 "
                    f"（主题标签：{','.join(list(common)[:3])}），已降权 60%"
                )
                return True, reason
        return False, None

    def _is_stale_content(self, title: str, summary: str) -> Dict:
        """v1.4 新增：内容过时检测
        当文章讲某工具的 X.Y 版本，但当前最新版本已到 X.Z (Z>Y) 时，标记为"内容过时"。
        例如：Dify 1.14 文章，但 Dify 最新版是 1.16 → 标记为过时。
        """
        text = title + " " + summary
        for tool, latest_version in KNOWN_VERSION_TIMELINE.items():
            # 提取文章中提到的版本号
            # 例：Dify 1.14.1 / Dify 1.8.0
            pattern = rf"{tool}\s*(\d+\.\d+)"
            m = re.search(pattern, text)
            if m:
                article_version = m.group(1)
                # 简单比较：若文章版本 < 最新版本（按数字）
                try:
                    article_v = float(article_version)
                    latest_v = float(latest_version)
                    if article_v < latest_v:  # 文章版本低于最新版本
                        return {
                            "is_stale": True,
                            "reason": (
                                f"⚠️ 内容涉及 {tool} {article_version}，"
                                f"但当前最新版本为 {tool} {latest_version}，"
                                f"内容可能已过时"
                            ),
                        }
                except ValueError:
                    pass
        return {"is_stale": False, "reason": None}

    def _is_duplicate(self, title: str, summary: str) -> Tuple[bool, Optional[str]]:
        """判定是否与已发送早报重复（阈值 0.6）

        强信号（任一命中即判重复，无需累计）：
        - 核心实体完全匹配（如"Kimi K3"双方都出现）→ 视为同事件
        - 标题中出现同一个高价值产品/模型名（Kimi K3 / QoderWork 0.3.15 / 扣子 3.0 等）

        弱信号（累计计算）：
        - 标题 Jaccard、摘要重合度
        """
        cand_entities = set(extract_entities(title + " " + summary))

        for hist in self.history_items:
            h_title = hist.get("title", "")
            h_summary = hist.get("summary", "")
            h_date = hist.get("report_date", "")
            h_entities = set(hist.get("entities", []))

            # === 强信号 1：核心实体有强匹配（如 "Kimi K3" 完全一致）===
            # 双方核心实体的交集如果包含 1+ 个高价值实体（模型/产品/工具名），直接判重
            HIGH_VALUE_ENTITIES = cand_entities & h_entities
            # 过滤出"高价值实体"：必须包含数字版本号或"X.Y.Z"格式（产品/模型有具体版本才视为同事件）
            high_value_match = [
                e for e in HIGH_VALUE_ENTITIES
                if re.search(r"\d", e)  # 含数字（版本号）
                or e in {"扣子 3.0", "扣子", "Coze", "Dify", "WorkBuddy", "QoderWork"}
            ]
            if high_value_match:
                # 二次校验：仅当历史条目的标题核心也是该实体（不是横评类条目碰巧包含实体名）才判重
                # 判断方法：历史标题中至少 1/2 的"显著 token"（英文专有名词+数字版本）都来自该实体
                h_significant_tokens = self._extract_significant_tokens(h_title)
                cand_significant_tokens = self._extract_significant_tokens(title)
                # 如果历史标题的"显著 token"主要在讲另一个主体（如"TRAE SOLO MTC vs WorkBuddy vs QoderWork"），则不判重
                overlap_ratio = (
                    len(h_significant_tokens & cand_significant_tokens)
                    / max(len(h_significant_tokens | cand_significant_tokens), 1)
                    if (h_significant_tokens or cand_significant_tokens)
                    else 0
                )
                # 若历史标题包含 ≥ 3 个专有名词（横评特征），且候选只有 1 个核心实体，降低信号强度
                is_horizontal_review = len(h_significant_tokens) >= 3
                if is_horizontal_review and len(cand_significant_tokens) <= 1:
                    # 横评类条目碰巧包含候选实体，不判强信号；
                    # 但继续走弱信号累计（不要直接 return False）
                    pass
                elif is_horizontal_review:
                    # 横评类 vs 单产品/单技能：进一步检查标题相似度，若 < 0.3 说明是不同视角
                    title_sim_horiz = self._title_similarity(title, h_title)
                    if title_sim_horiz < 0.3:
                        # 横评条目+候选标题相似度低 → 不同视角，不判强信号
                        pass
                    else:
                        reason = (
                            f"⚠️ 与 {h_date} 早报《{h_title}》同事件 "
                            f"（强信号：核心实体完全匹配：{','.join(high_value_match)}）"
                        )
                        return True, reason
                    # 强信号横评豁免后，不再走弱信号（避免横评条目污染单产品候选）
                    continue
                else:
                    # 单产品 vs 单产品：进一步校验实体重合度 + 标题相似度
                    # 若只有 1 个核心实体重合（out of 双方 1+ 个）且标题相似度 < 0.3，说明是同主题不同视角
                    # 注：high_value_match 是交集；当交集只有 1 个时做二次校验
                    if len(high_value_match) == 1:
                        title_sim_2 = self._title_similarity(title, h_title)
                        if title_sim_2 < 0.3:
                            # 只有一个共同核心实体 + 标题不相似 → 视为同主题不同视角，不判强信号
                            pass
                        else:
                            reason = (
                                f"⚠️ 与 {h_date} 早报《{h_title}》同事件 "
                                f"（强信号：核心实体完全匹配：{','.join(high_value_match)}）"
                            )
                            return True, reason
                    else:
                        # 多个核心实体完全重合 → 强信号判重
                        reason = (
                            f"⚠️ 与 {h_date} 早报《{h_title}》同事件 "
                            f"（强信号：核心实体完全匹配：{','.join(high_value_match)}）"
                        )
                        return True, reason
                    continue
                # 强信号横评豁免后，不再走弱信号（避免横评条目污染单产品候选）
                continue

            # === 弱信号累计（仅在没有强信号时使用）===
            score = 0.0
            reasons = []

            # 维度 1：实体重合度
            if cand_entities and h_entities:
                entity_overlap = len(cand_entities & h_entities) / max(
                    len(cand_entities | h_entities), 1
                )
                if entity_overlap >= 0.4:
                    score += 0.4 * entity_overlap
                    reasons.append(
                        f"实体重合:{entity_overlap:.2f}"
                    )

            # 维度 2：标题 Jaccard（中文按 2-gram 和 3-gram 组合，英文按词）
            title_sim = self._title_similarity(title, h_title)
            if title_sim >= 0.3:
                score += 0.4 * title_sim
                reasons.append(f"标题相似:{title_sim:.2f}")

            # 维度 3：摘要前 80 字重合度
            sum_overlap = summary_overlap(summary, h_summary)
            if sum_overlap >= 0.4:
                score += 0.3 * sum_overlap
                reasons.append(f"摘要重合:{sum_overlap:.2f}")

            if score >= self.similarity_threshold:
                reason = (
                    f"⚠️ 与 {h_date} 早报《{h_title}》同事件 "
                    f"（{' / '.join(reasons)}，综合分 {score:.2f}）"
                )
                return True, reason
        return False, None

    def _title_similarity(self, a: str, b: str) -> float:
        """标题相似度：对中文按 2-gram+3-gram，对英文按词，取 Jaccard 最大值"""
        sims = [
            jaccard_similarity(tokenize(a), tokenize(b)),
            jaccard_similarity(self._chinese_ngrams(a, 3), self._chinese_ngrams(b, 3)),
            jaccard_similarity(self._chinese_ngrams(a, 2), self._chinese_ngrams(b, 2)),
        ]
        return max(sims)

    @staticmethod
    def _chinese_ngrams(text: str, n: int) -> List[str]:
        """提取中文 n-gram（仅含中文字符）"""
        cn = re.sub(r"[^\u4e00-\u9fa5]+", "", text)
        if len(cn) < n:
            return [cn] if cn else []
        return [cn[i : i + n] for i in range(len(cn) - n + 1)]

    @staticmethod
    def _extract_significant_tokens(text: str) -> set:
        """提取"显著 token"：英文专有名词（含大写、数字、连字符）+ 中文 2-gram 专有词
        用于识别"横评类标题"（多个专有名词并列）vs"单产品标题"
        """
        tokens = set()
        # 英文/数字专有名词
        for m in re.finditer(r"[A-Z][A-Za-z0-9._-]+", text):
            tokens.add(m.group(0))
        for m in re.finditer(r"[A-Z]+\d+", text):
            tokens.add(m.group(0))
        return tokens

    def _is_half_duplicate(self, title: str, summary: str) -> Tuple[bool, Optional[str]]:
        """判定是否"半重复"（0.4-0.6 之间）→ 降权 50%"""
        cand_entities = set(extract_entities(title + " " + summary))
        cand_tokens = tokenize(title + " " + summary)

        for hist in self.history_items:
            h_title = hist.get("title", "")
            h_summary = hist.get("summary", "")
            h_date = hist.get("report_date", "")
            h_entities = set(hist.get("entities", []))

            score = 0.0
            reasons = []

            if cand_entities and h_entities:
                entity_overlap = len(cand_entities & h_entities) / max(
                    len(cand_entities | h_entities), 1
                )
                if entity_overlap >= 0.3:
                    score += 0.3 * entity_overlap
                    reasons.append(f"实体:{','.join(cand_entities & h_entities)}")

            title_sim = jaccard_similarity(tokenize(title), tokenize(h_title))
            if title_sim >= 0.3:
                score += 0.2 * title_sim
                reasons.append(f"标题:{title_sim:.2f}")

            if 0.4 <= score < self.similarity_threshold:
                reason = f"⚠️ 与 {h_date}《{h_title}》同主题不同视角（分 {score:.2f}），已降权"
                return True, reason
        return False, None


def parse_report_file(filepath: str, report_date: str) -> List[Dict]:
    """
    解析早报 Markdown 文件，提取所有条目

    早报条目格式：
    **1. 标题**  `⭐0.91`
       📅 07/17 07:53  |  📍 来源
       > 摘要...
       🔗 https://...
    """
    items = []
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            content = f.read()
    except Exception:
        return items

    # 按编号切分条目：**N. 标题**
    entry_pattern = re.compile(
        r"\*\*\d+\.\s*(.+?)\*\*.*?(?=\*\*\d+\.|$)", re.DOTALL
    )
    summary_pattern = re.compile(r"^>\s*(.+?)$", re.MULTILINE)
    link_pattern = re.compile(r"🔗\s*(\S+)")

    for m in entry_pattern.finditer(content):
        body = m.group(0)
        title = m.group(1).strip()
        # 去掉质量分 `⭐0.91`
        title = re.sub(r"`⭐[\d.]+`", "", title).strip()
        # 提取摘要（> 之后到下一个换行/区块）
        sm = summary_pattern.search(body)
        summary = sm.group(1).strip() if sm else ""
        # 提取链接
        lm = link_pattern.search(body)
        url = lm.group(1) if lm else ""

        entities = extract_entities(title + " " + summary)

        items.append(
            {
                "report_date": report_date,
                "title": title,
                "summary": summary,
                "url": url,
                "entities": entities,
            }
        )
    return items


# CLI 入口
if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法: python cross_report_dedup.py <history_dir>")
        sys.exit(1)

    history_dir = sys.argv[1]
    dedup = CrossReportDedup(history_dir, lookback_days=7)
    print(f"已加载 {len(dedup.history_items)} 条历史早报条目")
    # 打印每条历史条目的核心实体
    for item in dedup.history_items[:20]:
        print(f"  - [{item['report_date']}] {item['title'][:50]} | 实体: {item['entities'][:5]}")