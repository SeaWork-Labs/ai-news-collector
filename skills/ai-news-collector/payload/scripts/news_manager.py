#!/usr/bin/env python3
"""
资讯数据库管理模块 - Excel 增量存储
负责新闻数据库 Excel 文件的创建、增量写入、去重、查询。
"""

import os
import json
import sys
from datetime import datetime, date
from pathlib import Path

# Excel 文件路径
SKILL_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SKILL_DIR / "data"
EXCEL_PATH = DATA_DIR / "news_database.xlsx"

# 列定义
COLUMNS = [
    "收集日期",      # 本次运行的日期
    "发布日期",      # 资讯原始发布日期
    "资讯标题",      # 标题
    "资讯类型",      # AI分析得出的类型标签
    "摘要",         # AI生成的摘要
    "资讯来源",      # 来源名称（36氪、极客公园等）
    "发布机构",      # 发布机构（若有）
    "原文地址",      # 原文URL
    "来源类型",      # "固定网址" / "AIHOT" / "其他"
    "AIHOT分类",    # AIHOT返回的原始分类（仅AIHOT来源有值）
]

# 表头样式配置（供 openpyxl 使用）
HEADER_FILL_COLOR = "1F4E79"   # 深蓝色背景
HEADER_FONT_COLOR = "FFFFFF"    # 白色字体


def ensure_openpyxl():
    """确保 openpyxl 可用"""
    try:
        import openpyxl
        return openpyxl
    except ImportError:
        print("[INFO] 正在安装 openpyxl...")
        import subprocess
        subprocess.check_call([sys.executable, "-m", "pip", "install", "openpyxl", "-q"])
        import openpyxl
        return openpyxl


def init_database():
    """
    初始化 Excel 数据库，如果不存在则创建。
    返回 (workbook对象, worksheet对象)
    """
    openpyxl = ensure_openpyxl()
    
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    
    if EXCEL_PATH.exists():
        wb = openpyxl.load_workbook(EXCEL_PATH)
        ws = wb.active
        # 验证列结构
        existing_headers = [cell.value for cell in ws[1]]
        if existing_headers != COLUMNS:
            print(f"[WARN] 表头结构不匹配，将使用现有结构")
        return wb, ws
    else:
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "资讯数据库"
        
        # 写入表头
        for col_idx, header in enumerate(COLUMNS, 1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.fill = openpyxl.styles.PatternFill(
                start_color=HEADER_FILL_COLOR,
                end_color=HEADER_FILL_COLOR,
                fill_type="solid"
            )
            cell.font = openpyxl.styles.Font(
                color=HEADER_FONT_COLOR,
                bold=True,
                size=11
            )
            cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")
        
        # 设置列宽
        col_widths = [12, 12, 40, 15, 50, 15, 15, 50, 12, 12]
        for col_idx, width in enumerate(col_widths, 1):
            ws.column_dimensions[openpyxl.utils.get_column_letter(col_idx)].width = width
        
        # 冻结首行
        ws.freeze_panes = "A2"
        
        # 添加筛选
        ws.auto_filter.ref = ws.dimensions
        
        wb.save(EXCEL_PATH)
        print(f"[OK] 数据库已创建: {EXCEL_PATH}")
        return wb, ws


def get_existing_urls(ws) -> set:
    """获取已存在的URL集合（用于去重）"""
    urls = set()
    for row in ws.iter_rows(min_row=2, values_only=True):
        if row[7]:  # 原文地址在第8列（索引7）
            urls.add(row[7].strip())
    return urls


def add_news_items(items: list) -> dict:
    """
    将新闻条目增量写入 Excel。
    
    Args:
        items: 列表，每个元素为 dict，key 对应 COLUMNS 中的列名
        
    Returns:
        {"added": N, "skipped": N, "total": N}
    """
    openpyxl = ensure_openpyxl()
    
    wb, ws = init_database()
    existing_urls = get_existing_urls(ws)
    
    added = 0
    skipped = 0
    
    for item in items:
        url = (item.get("原文地址") or "").strip()
        if url and url in existing_urls:
            skipped += 1
            continue
        
        # 追加新行
        new_row = ws.max_row + 1
        for col_idx, col_name in enumerate(COLUMNS, 1):
            value = item.get(col_name, "")
            cell = ws.cell(row=new_row, column=col_idx, value=value)
            cell.alignment = openpyxl.styles.Alignment(vertical="center", wrap_text=True)
        
        if url:
            existing_urls.add(url)
        added += 1
    
    if added > 0:
        wb.save(EXCEL_PATH)
    
    return {"added": added, "skipped": skipped, "total": ws.max_row - 1}


def get_all_items() -> list:
    """读取所有资讯条目"""
    openpyxl = ensure_openpyxl()
    
    if not EXCEL_PATH.exists():
        return []
    
    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb.active
    
    items = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        item = {COLUMNS[i]: row[i] for i in range(len(COLUMNS))}
        items.append(item)
    
    return items


def get_items_by_date_range(start_date: str, end_date: str = None) -> list:
    """按收集日期范围查询"""
    openpyxl = ensure_openpyxl()
    
    if not EXCEL_PATH.exists():
        return []
    
    if end_date is None:
        end_date = start_date
    
    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb.active
    
    items = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        collect_date = str(row[0]) if row[0] else ""
        if start_date <= collect_date <= end_date:
            item = {COLUMNS[i]: row[i] for i in range(len(COLUMNS))}
            items.append(item)
    
    return items


def get_stats() -> dict:
    """获取数据库统计信息"""
    openpyxl = ensure_openpyxl()
    
    if not EXCEL_PATH.exists():
        return {"total_items": 0, "total_sources": 0, "date_range": None, "sources": {}}
    
    wb = openpyxl.load_workbook(EXCEL_PATH)
    ws = wb.active
    
    if ws.max_row <= 1:
        return {"total_items": 0, "total_sources": 0, "date_range": None, "sources": {}}
    
    sources = {}
    dates = []
    
    for row in ws.iter_rows(min_row=2, values_only=True):
        source = row[5]  # 资讯来源
        collect_date = str(row[0]) if row[0] else None
        
        if source:
            sources[source] = sources.get(source, 0) + 1
        if collect_date:
            dates.append(collect_date)
    
    dates.sort()
    
    return {
        "total_items": ws.max_row - 1,
        "total_sources": len(sources),
        "date_range": f"{dates[0]} ~ {dates[-1]}" if dates else None,
        "sources": dict(sorted(sources.items(), key=lambda x: x[1], reverse=True))
    }


# CLI 入口
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="资讯数据库管理")
    subparsers = parser.add_subparsers(dest="command")
    
    # init
    subparsers.add_parser("init", help="初始化数据库")
    
    # stats
    subparsers.add_parser("stats", help="查看统计信息")
    
    # add
    add_parser = subparsers.add_parser("add", help="添加新闻条目")
    add_parser.add_argument("--items", type=str, required=True, help="JSON格式的条目列表")
    
    # list
    list_parser = subparsers.add_parser("list", help="列出条目")
    list_parser.add_argument("--start", type=str, help="开始日期")
    list_parser.add_argument("--end", type=str, help="结束日期")
    
    args = parser.parse_args()
    
    if args.command == "init":
        wb, ws = init_database()
        print(json.dumps({"status": "ok", "path": str(EXCEL_PATH)}))
    
    elif args.command == "stats":
        stats = get_stats()
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    
    elif args.command == "add":
        items = json.loads(args.items)
        result = add_news_items(items)
        print(json.dumps(result, ensure_ascii=False))
    
    elif args.command == "list":
        if args.start:
            result = get_items_by_date_range(args.start, args.end or args.start)
        else:
            result = get_all_items()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    
    else:
        parser.print_help()
