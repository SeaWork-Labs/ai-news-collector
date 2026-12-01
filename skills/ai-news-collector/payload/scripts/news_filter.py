#!/usr/bin/env python3
"""
资讯筛选与早报生成模块
负责：
1. 初筛 - 按预设主题筛选（AI/PM/toG/企业服务）
2. 偏好加权 - 80%偏好 + 20%新领域
3. 生成早报 Markdown
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from preference_learner import load_preferences, get_effective_weights, get_excluded_keywords

SKILL_DIR = Path(__file__).resolve().parent.parent
CONFIG_DIR = SKILL_DIR / "config"

# 初筛关键词配置
FILTER_KEYWORDS = {
    "AI技术": [
        "大模型", "LLM", "GPT", "Claude", "Gemini", "DeepSeek", "Qwen", "文心",
        "开源模型", "多模态", "RAG", "Agent", "fine-tune", "预训练", "推理",
        "transformer", "diffusion", "embedding", "向量", "机器学习", "深度学习",
        "自然语言处理", "计算机视觉", "语音识别", "强化学习"
    ],
    "AI产品与应用": [
        "AI产品", "AI应用", "AI工具", "AI助手", "Copilot", "AI coding",
        "智能体", "workflow", "AI工作流", "AIGC", "AI生成", "AI搜索",
        "AI客服", "AI营销", "AI设计", "AI编程", "AI写作", "AI视频"
    ],
    "产品经理": [
        "产品经理", "产品设计", "用户体验", "UX", "需求分析", "产品策略",
        "产品规划", "B端产品", "SaaS", "产品方法论", "用户研究",
        "敏捷开发", "产品迭代", "原型设计", "PRD"
    ],
    "toG企业服务": [
        "政务", "toG", "政府", "智慧城市", "数字政府", "政务云", "政务服务平台",
        "企业服务", "产业互联网", "数字化政务", "一网通办", "政务信息化",
        "电子政务", "公共数据", "数据要素", "公共资源"
    ],
    "AI工具": [
        # v1.5 新增——AI 工具/开源工具/新颖工具识别词
        "新工具", "新发布", "开源工具", "AI 工具", "新 AI", "GitHub trending",
        "开源项目", "Chrome 扩展", "VSCode 插件", "桌面应用", "page-agent",
        "新框架", "AI 框架", "AI 开源", "新 SDK", "新库", "Hugging Face", "Spaces",
        "agent 框架", "AI 工具推荐", "AI 工具评测", "AI 工具横评",
        "GitHub", "开源", "trending", "demo", "试用", "新版本",
        # 2026-08-28 增补：Apache 孵化项目/营销操作系统/出海 GEO 工具
        "Apache", "Maka", "Marketing OS", "GEO", "Agentic 营销", "FOSHO",
        "Juhe", "聚合增长", "Prompt as Code"
    ]
}


def classify_news_item(title: str, summary: str = "") -> list:
    """
    对单条资讯进行初筛分类
    返回匹配到的主题列表
    """
    text = f"{title} {summary}".lower()
    matched = []

    for topic, keywords in FILTER_KEYWORDS.items():
        for kw in keywords:
            if kw.lower() in text:
                if topic not in matched:
                    matched.append(topic)
                break  # 匹配到一个关键词即可加入该主题

    return matched


def _parse_pub_date(pub_date: str):
    """解析发布日期字符串为 datetime（无时区信息按 UTC 处理）"""
    if not pub_date:
        return None
    try:
        # 兼容 ISO 8601 (with/without Z)
        s = pub_date.replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _calc_freshness(pub_date: str, now: datetime = None) -> dict:
    """
    计算资讯新鲜度系数（基于 preferences.freshness 配置）

    返回 dict:
      - age_days: 距离 now 的天数（None = 无法解析）
      - factor: 1.0（最佳窗口）/ 0.85（grace）/ 0.6（decay）/ 0.0（超龄）
      - bucket: optimal / grace / decay / stale / unknown
      - drop: True 表示应被剔除
    """
    if now is None:
        now = datetime.now(timezone.utc)

    prefs = load_preferences()
    cfg = prefs.get("freshness", {})
    max_age = cfg.get("max_age_days", 30)
    opt = cfg.get("optimal_window_days", 7)
    grace = cfg.get("grace_window_days", 14)
    decay = cfg.get("decay_window_days", 30)
    older_action = cfg.get("older_action", "drop")

    dt = _parse_pub_date(pub_date)
    if dt is None:
        return {"age_days": None, "factor": 0.7, "bucket": "unknown", "drop": False}

    age = (now - dt).total_seconds() / 86400.0
    age_days = round(age, 1)

    if age < 0:
        # 发布时间在未来（数据源时区差异），按 optimal 处理
        return {"age_days": age_days, "factor": 1.0, "bucket": "optimal", "drop": False}

    if age <= opt:
        return {"age_days": age_days, "factor": 1.0, "bucket": "optimal", "drop": False}
    if age <= grace:
        return {"age_days": age_days, "factor": 0.85, "bucket": "grace", "drop": False}
    if age <= decay:
        return {"age_days": age_days, "factor": 0.6, "bucket": "decay", "drop": False}
    # > decay
    drop = (older_action == "drop")
    return {"age_days": age_days, "factor": 0.0, "bucket": "stale", "drop": drop}


def apply_preference_weights(items: list) -> list:
    """
    应用偏好权重，实现 70%偏好 + 30%探索的分发
    
    返回排序后的条目列表，每个条目附加 _score 和 _reason 字段
    """
    prefs = load_preferences()
    weights = get_effective_weights()
    excluded_kws = get_excluded_keywords()
    ratio = prefs["distribution_ratio"]

    scored_items = []
    dropped_stale = 0
    freshness_summary = {"optimal": 0, "grace": 0, "decay": 0, "stale": 0, "unknown": 0}

    for item in items:
        title = (item.get("资讯标题") or "").lower()
        itype = (item.get("资讯类型") or "").lower()
        summary = (item.get("摘要") or "").lower()
        text = f"{title} {itype} {summary}"

        # 排除检查
        if any(kw.lower() in text for kw in excluded_kws):
            continue

        # 新鲜度检查（v1.6 新增）— 超过 max_age_days 直接剔除
        pub_date = item.get("发布日期", "")
        freshness = _calc_freshness(pub_date)
        freshness_summary[freshness["bucket"]] = freshness_summary.get(freshness["bucket"], 0) + 1
        if freshness["drop"]:
            dropped_stale += 1
            item["_dropped_reason"] = f"超龄（{freshness['age_days']}天 > {prefs.get('freshness', {}).get('max_age_days', 30)}天）"
            continue
        freshness_factor = freshness["factor"]

        # 计算偏好得分
        preference_score = 0.0
        matched_topic = None

        for topic_name, topic_info in prefs["preferred_topics"].items():
            topic_score = 0
            for kw in topic_info.get("keywords", []):
                if kw.lower() in text:
                    topic_score += 1
            if topic_score > 0:
                weighted = topic_score * weights.get(topic_name, 0.5)
                if weighted > preference_score:
                    preference_score = weighted
                    matched_topic = topic_name

        # 探索得分（没有命中任何偏好主题的给探索分）
        exploration_score = 0.0 if preference_score > 0 else 0.5

        # 新鲜度系数应用到总分
        raw_score = preference_score + exploration_score
        item["_score"] = round(raw_score * freshness_factor, 3)
        item["_matched_topic"] = matched_topic or "探索"
        item["_freshness"] = freshness
        scored_items.append(item)

    # 排序
    scored_items.sort(key=lambda x: x["_score"], reverse=True)

    # 把本次过滤摘要挂在第一个条目上，方便 build_morning_report 展示
    if scored_items:
        scored_items[0]["_freshness_summary"] = {
            "dropped_stale": dropped_stale,
            "buckets": freshness_summary,
        }

    return scored_items


# 内部key -> 显示标签映射
TOPIC_LABEL_MAP = {
    "ai_models": "AI技术",
    "ai_products": "AI产品与应用",
    "pm_related": "产品经理",
    "tog_platform": "toG企业服务",
    "ai_tools": "AI工具",  # v1.5 新增
    "workflow_tools": "工作流工具",
    "pm_agent_tools": "Agent工具",
    "探索": "探索",
    "其他": "其他"
}


def _get_display_topic(internal_topic: str) -> str:
    """将内部主题key转换为显示用标签"""
    return TOPIC_LABEL_MAP.get(internal_topic, internal_topic)


def build_morning_report(items: list, title: str = None) -> str:
    """
    生成早报 Markdown
    
    Args:
        items: 经过评分排序的条目列表
        title: 早报标题（可选）
    
    Returns:
        Markdown 格式的早报
    """
    if not title:
        today = datetime.now().strftime("%Y年%m月%d日")
        title = f"📰 AI 资讯早报 · {today}"
    
    lines = [f"# {title}", ""]
    lines.append(f"> 本次共采集 {len(items)} 条相关资讯\n")
    
    # 按主题分组（key 统一为显示标签）
    grouped = {}
    for item in items:
        topic = item.get("_matched_topic", "其他")
        display_topic = _get_display_topic(topic)
        if display_topic not in grouped:
            grouped[display_topic] = []
        grouped[display_topic].append(item)

    # 编号贯穿全文
    counter = [0]

    # 优先展示偏好主题（按配置顺序）
    # v1.6 改动：空板块直接跳过，不展示该板块标题
    prefs = load_preferences()
    preferred_order = list(prefs["preferred_topics"].keys())

    ordered_topics = []
    seen = set()
    for topic_key in preferred_order:
        label = TOPIC_LABEL_MAP.get(topic_key, topic_key)
        if label in grouped and grouped[label] and label not in seen:
            ordered_topics.append(label)
            seen.add(label)

    # 剩余主题（包括"探索"），保持 grouped 不动
    for key in grouped.keys():
        if key not in seen and grouped[key]:
            ordered_topics.append(key)

    for topic in ordered_topics:
        topic_items = grouped.get(topic, [])
        if not topic_items:
            continue

        # 主题图标
        icons = {
            "AI技术": "🤖", "AI产品与应用": "🚀", "产品经理": "📋",
            "toG企业服务": "🏛️", "AI工具": "🛠️",  # v1.5 新增
            "工作流工具": "🔧", "Agent工具": "🤖",  # v1.1 新增
            "探索": "🔍"
        }
        icon = icons.get(topic, "📌")

        lines.append(f"## {icon} {topic}")
        lines.append("")

        for item in topic_items:
            counter[0] += 1
            title_text = item.get("资讯标题", "无标题")
            source = item.get("资讯来源", "未知来源")
            summary = item.get("摘要", "")
            url = item.get("原文地址", "")
            pub_date = item.get("发布日期", "")

            # 格式化时间
            time_str = ""
            if pub_date:
                try:
                    dt = datetime.fromisoformat(pub_date.replace("Z", "+00:00"))
                    time_str = dt.strftime("%m/%d %H:%M")
                except:
                    time_str = pub_date[:16] if len(pub_date) >= 16 else pub_date

            # v1.6 新增：新鲜度标记
            freshness = item.get("_freshness", {})
            age = freshness.get("age_days")
            bucket = freshness.get("bucket", "unknown")
            age_tag = ""
            if age is not None and bucket != "optimal":
                age_tag = f"  |  ⏰ {age}天前"
                if bucket == "stale":
                    age_tag += "⚠️"
                elif bucket == "decay":
                    age_tag += " (超 2 周)"
                elif bucket == "grace":
                    age_tag += " (近 2 周)"

            lines.append(f"**{counter[0]}. {title_text}**")
            # 日期始终显示
            if time_str:
                lines.append(f"   📅 发布日期: {time_str}{age_tag}  |  📍 {source}")
            else:
                lines.append(f"   📍 {source}")

            if summary:
                # 摘要保留完整内容（200字以内），让用户了解实质信息
                short_summary = summary[:200] + "..." if len(summary) > 200 else summary
                lines.append(f"   > {short_summary}")

            if url:
                lines.append(f"   🔗 {url}")

            lines.append("")

    # 统计信息
    lines.append("---")
    lines.append(f"📊 **统计**: 本次早报共 {counter[0]} 条，覆盖 {len(ordered_topics)} 个主题")

    # v1.6 新增：新鲜度摘要
    fs = items[0].get("_freshness_summary") if items else None
    if fs:
        b = fs.get("buckets", {})
        lines.append(
            f"⏰ **新鲜度**: 最佳窗口 {b.get('optimal', 0)} 条 / "
            f"近 2 周 {b.get('grace', 0)} 条 / "
            f"2-4 周 {b.get('decay', 0)} 条 / "
            f"超龄剔除 {fs.get('dropped_stale', 0)} 条"
        )

    lines.append(f"📅 **生成时间**: {datetime.now().strftime('%Y-%m-%d %H:%M')}")

    return "\n".join(lines)


def get_score_distribution(items: list) -> dict:
    """获取得分分布统计"""
    preference_count = sum(1 for i in items if i.get("_matched_topic") != "探索")
    exploration_count = sum(1 for i in items if i.get("_matched_topic") == "探索")
    total = len(items)
    
    return {
        "total": total,
        "preference_items": preference_count,
        "exploration_items": exploration_count,
        "preference_pct": round(preference_count / total * 100, 1) if total > 0 else 0,
        "exploration_pct": round(exploration_count / total * 100, 1) if total > 0 else 0
    }


# CLI
if __name__ == "__main__":
    import sys
    
    if len(sys.argv) < 2:
        print("Usage: news_filter.py <command> [args]")
        sys.exit(1)
    
    cmd = sys.argv[1]
    
    if cmd == "classify":
        title = sys.argv[2] if len(sys.argv) > 2 else ""
        summary = sys.argv[3] if len(sys.argv) > 3 else ""
        result = classify_news_item(title, summary)
        print(json.dumps(result, ensure_ascii=False))
    
    elif cmd == "report":
        # 从 stdin 读取 JSON 条目列表
        items = json.loads(sys.stdin.read())
        scored = apply_preference_weights(items)
        report = build_morning_report(scored)
        print(report)
    
    elif cmd == "score":
        items = json.loads(sys.stdin.read())
        scored = apply_preference_weights(items)
        print(json.dumps([{
            "title": i.get("资讯标题"),
            "source": i.get("资讯来源"),
            "_score": i.get("_score"),
            "_matched_topic": i.get("_matched_topic")
        } for i in scored], ensure_ascii=False, indent=2))
