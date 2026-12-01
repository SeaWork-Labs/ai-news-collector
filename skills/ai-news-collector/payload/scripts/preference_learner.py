#!/usr/bin/env python3
"""
偏好学习模块 - 根据用户反馈逐步调整偏好模型
"""

import json
import os
from datetime import datetime
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
PREFERENCES_PATH = SKILL_DIR / "config" / "preferences.json"


def load_preferences() -> dict:
    """加载偏好配置"""
    if not PREFERENCES_PATH.exists():
        raise FileNotFoundError(f"偏好配置文件不存在: {PREFERENCES_PATH}")
    with open(PREFERENCES_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def save_preferences(prefs: dict):
    """保存偏好配置"""
    prefs["last_updated"] = datetime.now().strftime("%Y-%m-%d %H:%M")
    with open(PREFERENCES_PATH, "w", encoding="utf-8") as f:
        json.dump(prefs, f, ensure_ascii=False, indent=2)


def record_feedback(action: str, item_title: str, item_source: str, item_type: str = "", note: str = ""):
    """
    记录用户反馈
    
    Args:
        action: "like" | "dislike" | "interesting" | "not_relevant"
        item_title: 资讯标题
        item_source: 资讯来源
        item_type: 资讯类型
        note: 用户备注
    """
    prefs = load_preferences()
    
    feedback = {
        "timestamp": datetime.now().isoformat(),
        "action": action,
        "title": item_title,
        "source": item_source,
        "type": item_type,
        "note": note
    }
    
    prefs["feedback_history"].append(feedback)
    
    # 根据反馈调整偏好权重
    _adjust_weights_from_feedback(prefs, action, item_type, item_title, note)
    
    save_preferences(prefs)
    return prefs


def _adjust_weights_from_feedback(prefs: dict, action: str, item_type: str, title: str, note: str):
    """
    根据单条反馈微调偏好权重
    规则：
    - like/interesting → 对应主题权重 +0.02（上限1.0）
    - dislike/not_relevant → 对应主题权重 -0.05（下限0.1）
    - 用户备注中包含关键词则加入 preferred_topics 的 keywords
    """
    preference_adjustment = 0.02 if action in ("like", "interesting") else -0.05
    
    # 尝试匹配到已有的偏好主题
    matched_topic = _match_topic(prefs, item_type, title)
    
    if matched_topic:
        old_weight = prefs["preferred_topics"][matched_topic]["weight"]
        new_weight = max(0.1, min(1.0, old_weight + preference_adjustment))
        prefs["preferred_topics"][matched_topic]["weight"] = round(new_weight, 2)
        
        # 如果用户备注中有新关键词，添加进去
        if note and note.strip():
            _extract_keywords_from_note(prefs["preferred_topics"][matched_topic], note)
    
    # 如果 dislike 且没匹配到，加入排除列表
    if action in ("dislike", "not_relevant") and not matched_topic:
        _add_excluded_keywords(prefs, title)


def _match_topic(prefs: dict, item_type: str, title: str) -> str:
    """尝试匹配到已有偏好主题"""
    best_match = None
    best_score = 0
    
    for topic_name, topic_info in prefs["preferred_topics"].items():
        score = 0
        # 类型匹配
        if item_type and item_type in topic_info.get("description", ""):
            score += 3
        # 关键词匹配
        for kw in topic_info.get("keywords", []):
            if kw.lower() in title.lower():
                score += 1
        if score > best_score:
            best_score = score
            best_match = topic_name
    
    return best_match if best_score >= 1 else None


def _extract_keywords_from_note(topic_info: dict, note: str):
    """从用户备注中提取关键词"""
    # 简单分词，提取2-6字的中文短语
    import re
    words = re.findall(r'[\u4e00-\u9fff]{2,6}', note)
    for w in words:
        if w not in topic_info.get("keywords", []):
            topic_info["keywords"].append(w)


def _add_excluded_keywords(prefs: dict, title: str):
    """将不喜欢的标题中的特征词加入排除列表"""
    import re
    words = re.findall(r'[\u4e00-\u9fff]{2,4}', title)
    for w in words:
        if len(w) >= 2 and w not in prefs["excluded_topics"]["keywords"]:
            prefs["excluded_topics"]["keywords"].append(w)


def get_effective_weights() -> dict:
    """
    获取当前的偏好权重（用于早报内容分配）
    返回: {topic_name: weight, ...}
    """
    prefs = load_preferences()
    weights = {}
    for name, info in prefs["preferred_topics"].items():
        weights[name] = info["weight"]
    return weights


def get_excluded_keywords() -> list:
    """获取排除关键词列表"""
    prefs = load_preferences()
    return prefs["excluded_topics"].get("keywords", [])


def update_statistics(runs: int = None, collected: int = None, filtered: int = None):
    """更新运行统计"""
    prefs = load_preferences()
    if runs is not None:
        prefs["statistics"]["total_runs"] += runs
    if collected is not None:
        prefs["statistics"]["total_items_collected"] += collected
    if filtered is not None:
        prefs["statistics"]["total_items_filtered"] += filtered
    save_preferences(prefs)


# CLI
if __name__ == "__main__":
    import sys
    if len(sys.argv) < 2:
        print("Usage: preference_learner.py <command> [args]")
        sys.exit(1)
    
    cmd = sys.argv[1]
    
    if cmd == "weights":
        w = get_effective_weights()
        print(json.dumps(w, ensure_ascii=False, indent=2))
    
    elif cmd == "feedback":
        action = sys.argv[2] if len(sys.argv) > 2 else "like"
        title = sys.argv[3] if len(sys.argv) > 3 else ""
        source = sys.argv[4] if len(sys.argv) > 4 else ""
        item_type = sys.argv[5] if len(sys.argv) > 5 else ""
        note = sys.argv[6] if len(sys.argv) > 6 else ""
        result = record_feedback(action, title, source, item_type, note)
        print(json.dumps({"status": "ok", "feedback_count": len(result["feedback_history"])}, ensure_ascii=False))
    
    elif cmd == "excluded":
        print(json.dumps(get_excluded_keywords(), ensure_ascii=False))
    
    elif cmd == "stats":
        prefs = load_preferences()
        print(json.dumps(prefs["statistics"], ensure_ascii=False, indent=2))
