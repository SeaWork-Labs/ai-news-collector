#!/usr/bin/env python3
"""
资讯采集调度器 - 串联采集、存储、筛选、早报生成的全流程
作为 CLI 工具调用，也可作为模块引用
"""

import sys
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

# 将 scripts 目录加入 path
SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from news_manager import init_database, add_news_items, get_existing_urls, get_stats
from news_filter import classify_news_item, apply_preference_weights, build_morning_report, get_score_distribution
from preference_learner import load_preferences, update_statistics


def merge_items(source_items: list, source_name: str, source_type: str = "固定网址", aihot_category: str = "") -> list:
    """
    将原始采集数据标准化为数据库条目格式
    
    Args:
        source_items: 原始条目列表，每个包含 title, url, published_at, summary 等
        source_name: 来源名称
        source_type: "固定网址" | "AIHOT" | "其他"
        aihot_category: AIHOT 原始分类（仅 AIHOT 来源）
    """
    today = datetime.now().strftime("%Y-%m-%d")
    standardized = []
    
    for item in source_items:
        title = item.get("title", "") or item.get("资讯标题", "")
        url = item.get("url", "") or item.get("原文地址", "")
        summary = item.get("summary", "") or item.get("摘要", "")
        published_at = item.get("publishedAt", "") or item.get("published_at", "") or item.get("发布日期", "")
        publisher = item.get("source", "") or item.get("publisher", "") or item.get("发布机构", "") or source_name
        
        # 使用 AI 分类（这里通过关键词做简单分类，实际由 Agent 执行时更智能）
        matched_topics = classify_news_item(title, summary)
        news_type = ", ".join(matched_topics) if matched_topics else "其他"
        
        standardized.append({
            "收集日期": today,
            "发布日期": published_at,
            "资讯标题": title,
            "资讯类型": news_type,
            "摘要": summary,
            "资讯来源": source_name,
            "发布机构": publisher,
            "原文地址": url,
            "来源类型": source_type,
            "AIHOT分类": aihot_category
        })
    
    return standardized


def run_collection(aihot_items: list = None, web_items: dict = None) -> dict:
    """
    执行一次完整的资讯收集流程
    
    Args:
        aihot_items: AIHOT API 返回的条目列表
        web_items: 固定网址采集的条目，按来源分组 {source_name: [items]}
    
    Returns:
        包含新增数量、筛选结果、早报内容的完整结果
    """
    # 1. 初始化数据库
    init_database()
    
    # 2. 标准化并合并所有来源的条目
    all_standardized = []
    
    if aihot_items:
        aihot_std = merge_items(aihot_items, "AI HOT", "AIHOT")
        all_standardized.extend(aihot_std)
    
    if web_items:
        for source_name, items in web_items.items():
            web_std = merge_items(items, source_name, "固定网址")
            all_standardized.extend(web_std)
    
    # 3. 存入 Excel（自动去重）
    result = add_news_items(all_standardized)
    
    # 4. 初筛
    filtered = []
    for item in all_standardized:
        topics = classify_news_item(item["资讯标题"], item["摘要"])
        if topics:
            filtered.append(item)
    
    # 5. 偏好加权
    scored = apply_preference_weights(filtered)
    
    # 6. 生成早报
    report = build_morning_report(scored)
    
    # 7. 更新统计
    update_statistics(runs=1, collected=result["added"], filtered=len(filtered))
    
    return {
        "added_count": result["added"],
        "skipped_count": result["skipped"],
        "total_collected": result["added"] + result["skipped"],
        "filtered_count": len(filtered),
        "report_item_count": len(scored),
        "score_distribution": get_score_distribution(scored),
        "morning_report": report,
        "scored_items": scored
    }


# CLI
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="资讯采集调度器")
    parser.add_argument("--aihot", type=str, help="AIHOT JSON 文件路径")
    parser.add_argument("--web", type=str, help="固定网址采集 JSON 文件路径")
    parser.add_argument("--report-only", action="store_true", help="仅生成早报（不存储）")
    
    args = parser.parse_args()
    
    aihot_items = []
    web_items = {}
    
    if args.aihot:
        with open(args.aihot, "r", encoding="utf-8") as f:
            aihot_items = json.load(f)
    
    if args.web:
        with open(args.web, "r", encoding="utf-8") as f:
            web_items = json.load(f)
    
    if not aihot_items and not web_items:
        print("[ERROR] 请提供 --aihot 或 --web 参数", file=sys.stderr)
        sys.exit(1)
    
    result = run_collection(aihot_items, web_items)
    
    if args.report_only:
        print(result["morning_report"])
    else:
        # 输出结果摘要
        print(json.dumps({
            "added": result["added_count"],
            "skipped": result["skipped_count"],
            "filtered": result["filtered_count"],
            "report_items": result["report_item_count"],
            "distribution": result["score_distribution"]
        }, ensure_ascii=False, indent=2))
        print("\n" + "=" * 60)
        print(result["morning_report"])
