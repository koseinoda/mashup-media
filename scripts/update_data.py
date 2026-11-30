"""3銘柄の株価と指標を yfinance で取得し、data.json を更新する。

- 取れなかった数字は null のまま残す（推測で埋めない）
- 数字ごとに取得日と出典を記録する
- PER × ROE と PBR が大きくずれたら warnings に残す
- 前回の data.json と比べた変更点を changes に3行で残す
- レポートの発行元（資料一覧）に新しい資料が出ていないか確認する
"""
from __future__ import annotations

import json
import re
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

import yfinance as yf

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data.json"
JST = timezone(timedelta(hours=9))

STOCKS = [
    {"code": "7203.T", "name": "トヨタ自動車", "sector": "輸送用機器"},
    {"code": "2914.T", "name": "JT（日本たばこ産業）", "sector": "食料品"},
    {"code": "9984.T", "name": "ソフトバンクグループ", "sector": "情報・通信業"},
]
REPORT_INDEX = "https://katsuagezzz.github.io/inopro-docs/index.html"
TOLERANCE = 0.20  # PER×ROE と PBR の差がこの割合を超えたら警告


def num(v):
    """数値として使える値だけ返す。NaN・0以下・文字列は None。"""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f <= 0:  # NaN または 0以下
        return None
    return f


def cell(value, date, source, digits=2):
    return {"value": None if value is None else round(value, digits), "date": date, "source": source}


def fetch_stock(code: str, today: str) -> dict:
    src = f"Yahoo Finance（yfinance） https://finance.yahoo.com/quote/{code}"
    try:
        info = yf.Ticker(code).info or {}
    except Exception as e:  # ネットワークや銘柄の取得失敗
        print(f"[warn] {code}: {e}", file=sys.stderr)
        info = {}

    price = num(info.get("currentPrice")) or num(info.get("regularMarketPrice"))
    roe = num(info.get("returnOnEquity"))           # 0.12 = 12%
    per = num(info.get("trailingPE"))
    pbr = num(info.get("priceToBook"))
    div_rate = num(info.get("dividendRate"))        # 1株当たり年間配当（予想）
    div_yield = div_rate / price * 100 if (div_rate and price) else None

    return {
        "price": cell(price, today, src, 1),
        "roe": cell(roe * 100 if roe else None, today, src + "（直近12か月）"),
        "per": cell(per, today, src + "（実績PER）"),
        "pbr": cell(pbr, today, src),
        "dividend_yield": cell(div_yield, today, src + "（年間配当 ÷ 株価）"),
    }


def check(m: dict) -> dict:
    per, roe, pbr = m["per"]["value"], m["roe"]["value"], m["pbr"]["value"]
    if None in (per, roe, pbr):
        return {"per_x_roe": None, "pbr": pbr, "gap_pct": None, "status": "計算できない（空欄あり）"}
    calc = per * roe / 100
    gap = (calc - pbr) / pbr
    return {
        "per_x_roe": round(calc, 2),
        "pbr": pbr,
        "gap_pct": round(gap * 100, 1),
        "status": "ほぼ一致" if abs(gap) <= TOLERANCE else "ずれが大きい",
    }


def report_links() -> list[str]:
    try:
        with urllib.request.urlopen(REPORT_INDEX, timeout=20) as r:
            html = r.read().decode("utf-8", "replace")
    except Exception as e:
        print(f"[warn] report index: {e}", file=sys.stderr)
        return []
    return sorted(set(re.findall(r'href="([a-z0-9][\w-]*\.html)"', html)) - {"index.html"})


def main() -> None:
    old = json.loads(DATA.read_text(encoding="utf-8")) if DATA.exists() else {}
    old_stocks = {s["code"]: s for s in old.get("stocks", [])}
    now = datetime.now(JST)
    today = now.strftime("%Y-%m-%d")

    stocks, warnings, moves = [], [], []
    for s in STOCKS:
        m = fetch_stock(s["code"], today)
        prev = old_stocks.get(s["code"], {})
        c = check(m)
        if c["status"] == "ずれが大きい":
            warnings.append(
                f"{s['name']}：PER×ROE＝{c['per_x_roe']} に対し PBR＝{c['pbr']}（差 {c['gap_pct']}%）。"
                "数字の時点や定義の違い（直近12か月のROEと最新のPBRなど）か、どれかの値の誤りを確認"
            )
        for k in ("price", "roe", "per", "pbr", "dividend_yield"):
            if m[k]["value"] is None:
                warnings.append(f"{s['name']}：{k} を取得できなかったので空欄にした")
        p_new, p_old = m["price"]["value"], prev.get("metrics", {}).get("price", {}).get("value")
        if p_new and p_old:
            moves.append(f"{s['name']} {p_old:,.0f}→{p_new:,.0f}円（{(p_new / p_old - 1) * 100:+.1f}%）")
        stocks.append({**s, "metrics": m, "check": c, "peer": prev.get("peer", {"per": None, "pbr": None, "roe": None, "dividend_yield": None, "date": None, "source": None})})

    links = report_links()
    seen = old.get("reports_seen", [])
    new_reports = [l for l in links if l not in seen] if seen else []

    changes = [
        "株価：" + ("、".join(moves) if moves else "前回の値がないため比較なし"),
        "検算：" + ("ずれの大きい銘柄あり（warnings を参照）" if any(st["check"]["status"] == "ずれが大きい" for st in stocks) else "3銘柄とも大きなずれなし、または計算できる値なし"),
        "新しい資料：" + ("、".join(new_reports) if new_reports else "なし"),
    ]

    out = {
        "updated_at": now.isoformat(timespec="minutes"),
        "note": "数字は yfinance 経由の Yahoo Finance の値。取れなかった値は null（空欄）。投資の助言ではありません。",
        "stocks": stocks,
        "warnings": warnings,
        "changes": changes,
        "reports_seen": links or seen,
        "new_reports": new_reports,
    }
    DATA.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n".join(changes))


if __name__ == "__main__":
    main()
