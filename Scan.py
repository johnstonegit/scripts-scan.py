import json
import os
from datetime import datetime, timezone, timedelta
import akshare as ak
import pandas as pd

# 路径配置
OUTPUT_DIR = "public/data"
OUTPUT_FILE = os.path.join(OUTPUT_DIR, "latest.json")
os.makedirs(OUTPUT_DIR, exist_ok=True)

HKT = timezone(timedelta(hours=8))
NOW_STR = datetime.now(HKT).strftime("%Y-%m-%d %H:%M")
TODAY_STR = datetime.now(HKT).strftime("%Y-%m-%d")

# 施洛斯 20 问中的 18 条个股规则 ID（与你的 STOCK_RULES 顺序对齐）
RULE_IDS = [
    "Q16", "Q1", "Q2", "Q3", "Q4", "Q5", "Q6", "Q7", "Q8",
    "Q9", "Q10", "Q11", "Q12", "Q13", "Q14", "Q15", "Q17", "Q18"
]

def load_existing():
    """读取历史 JSON，用于保留最近 20 个交易日的趋势数据"""
    if os.path.exists(OUTPUT_FILE):
        with open(OUTPUT_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"history": [], "tradingDays": []}

def run():
    existing = load_existing()
    history = existing.get("history", [])
    logs = []

    securities = []
    new_low_records = []
    candidates = []
    evaluations = []

    # 1. 拉取港股通成分股（东方财富港股通接口）
    try:
        df_ggt = ak.stock_hk_ggt_components_em()
        # 常见列名兼容处理
        code_col = "代码" if "代码" in df_ggt.columns else df_ggt.columns[1]
        name_col = "名称" if "名称" in df_ggt.columns else df_ggt.columns[2]
        price_col = "最新价" if "最新价" in df_ggt.columns else None

        for _, row in df_ggt.iterrows():
            code = str(row[code_col]).zfill(5)
            name = str(row[name_col])
            # 简单按名称规则过滤常见非普通股
            sec_type = "普通股"
            if "ETF" in name.upper():
                sec_type = "ETF"
            elif "房托" in name or "REIT" in name.upper():
                sec_type = "REIT"
            elif name.endswith("-R"):
                sec_type = "R股"

            connect_status = "tradable" if sec_type == "普通股" else "not_tradable"
            securities.append({
                "code": code,
                "name": name,
                "industry": "待补充",
                "secType": sec_type,
                "connectStatus": connect_status,
                "isMock": False,
            })

        logs.append({
            "id": f"log-connect-{TODAY_STR}",
            "time": NOW_STR,
            "source": "港股通标的名单",
            "status": "success",
            "message": f"成功拉取港股通成分股 {len(securities)} 只",
            "failureReason": None,
        })
        connect_ok = True
        connect_err = None
    except Exception as e:
        logs.append({
            "id": f"log-connect-{TODAY_STR}",
            "time": NOW_STR,
            "source": "港股通标的名单",
            "status": "failed",
            "message": "拉取港股通成分股失败",
            "failureReason": str(e),
        })
        connect_ok = False
        connect_err = str(e)

    # 2. 筛选 52 周新低（使用东方财富港股实时行情中的 52周最低价 对比）
    new_low_ok = False
    new_low_err = None
    if connect_ok:
        try:
            df_spot = ak.stock_hk_spot_em()
            ggt_map = {s["code"]: s for s in securities}

            for _, row in df_spot.iterrows():
                code = str(row.get("代码", "")).zfill(5)
                if code not in ggt_map:
                    continue

                close = pd.to_numeric(row.get("最新价"), errors="coerce")
                low_52w = pd.to_numeric(row.get("52周最低", row.get("最低")), errors="coerce")
                if pd.isna(close) or pd.isna(low_52w) or low_52w <= 0:
                    continue

                # 距离 52 周低点 <= 1.5% 视为触及/创 52 周新低
                if close <= low_52w * 1.015:
                    s = ggt_map[code]
                    is_ordinary = s["secType"] == "普通股"
                    screen_status = "candidate" if is_ordinary else "excluded"
                    screen_note = "港股通普通股且贴近52周低位" if is_ordinary else f"非普通股({s['secType']})排除"

                    new_low_records.append({
                        "date": TODAY_STR,
                        "code": code,
                        "name": s["name"],
                        "secType": s["secType"],
                        "connectStatus": s["connectStatus"],
                        "close": round(float(close), 3),
                        "source": "AKShare (东方财富)",
                        "screenStatus": screen_status,
                        "screenNote": screen_note,
                        "streak": 1,
                    })
                    if is_ordinary:
                        candidates.append(code)

            logs.append({
                "id": f"log-newlow-{TODAY_STR}",
                "time": NOW_STR,
                "source": "52周新低名单",
                "status": "success",
                "message": f"筛出贴近/创52周新低港股通标的 {len(new_low_records)} 只（普通股候选 {len(candidates)} 只）",
                "failureReason": None,
            })
            new_low_ok = True
        except Exception as e:
            logs.append({
                "id": f"log-newlow-{TODAY_STR}",
                "time": NOW_STR,
                "source": "52周新低名单",
                "status": "failed",
                "message": "扫描52周新低失败",
                "failureReason": str(e),
            })
            new_low_err = str(e)

    # 3. 为候选股生成施洛斯评测结构（先占位 pending，下一步接入财报与 AI 评测）
    for code in candidates[:30]:  # 控制单日展示上限，防止前端过重
        s = next((x for x in securities if x["code"] == code), None)
        evaluations.append({
            "code": code,
            "name": s["name"] if s else code,
            "preExcluded": False,
            "answers": [
                {
                    "ruleId": rid,
                    "status": "pending",
                    "keyValue": "—",
                    "sourceDate": TODAY_STR,
                    "reason": "待接入财报定量计算与 AI 核查",
                }
                for rid in RULE_IDS
            ],
        })

    # 4. 更新最近 20 个交易日历史记录
    history = [h for h in history if h.get("date") != TODAY_STR]
    history.append({
        "date": TODAY_STR,
        "records": new_low_records,
        "candidates": candidates,
        "added": [],
        "removed": [],
    })
    history = sorted(history, key=lambda x: x["date"])[-20:]
    trading_days = [h["date"] for h in history]

    data_sources = [
        {
            "id": "new-low",
            "name": "52周新低名单",
            "purpose": "每日创52周新低的证券",
            "connected": new_low_ok,
            "lastUpdated": TODAY_STR if new_low_ok else None,
            "lastStatus": "success" if new_low_ok else "failed",
            "failureReason": new_low_err,
        },
        {
            "id": "connect",
            "name": "港股通标的名单",
            "purpose": "沪 / 深港股通可买卖范围",
            "connected": connect_ok,
            "lastUpdated": TODAY_STR if connect_ok else None,
            "lastStatus": "success" if connect_ok else "failed",
            "failureReason": connect_err,
        },
        {
            "id": "sec-type",
            "name": "证券类型资料",
            "purpose": "区分普通股与 ETF、REIT 等",
            "connected": connect_ok,
            "lastUpdated": TODAY_STR if connect_ok else None,
            "lastStatus": "success" if connect_ok else "skipped",
            "failureReason": None,
        },
        {
            "id": "financials",
            "name": "财务报表数据",
            "purpose": "施洛斯检查所需财务指标",
            "connected": False,
            "lastUpdated": None,
            "lastStatus": "skipped",
            "failureReason": "待下一步接入 yfinance / AKShare 财报",
        },
    ]

    output = {
        "sourceName": "AKShare 实时抓取",
        "latestTradingDay": TODAY_STR,
        "tradingDays": trading_days,
        "securities": securities,
        "history": history,
        "evaluations": evaluations,
        "dataSources": data_sources,
        "runLogs": logs,
    }

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {OUTPUT_FILE} successfully.")

if __name__ == "__main__":
    run()
