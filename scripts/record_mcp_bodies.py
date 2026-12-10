"""用官方 MCP 套件的 body 組裝函式產生合約網格 create body，存成測試素材。

body_js 是從 @pionex/pionex-trade-mcp dist/index.js 抽出的純函式
（normalizePerpBase + parseAndValidateCreateFuturesGridBuOrderData），不含網路存取。
用法：python -m scripts.record_mcp_bodies <body.js>
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

OUT = Path("tests/fixtures/mcp_futures_create_bodies.json")

CASES = [
    {"base": "BTC", "trend": "long", "leverage": 10, "top": Decimal("52000"), "bottom": Decimal("45000"),
     "row": 10, "quote_investment": Decimal("20")},
    {"base": "ETH.PERP", "trend": "short", "leverage": 3, "top": Decimal("4100.5"), "bottom": Decimal("3200.25"),
     "row": 2, "quote_investment": Decimal("12.34")},
    {"base": "TSLAX", "trend": "no_trend", "leverage": 1, "top": Decimal("0.00012"), "bottom": Decimal("0.0001"),
     "row": 50, "quote_investment": Decimal("5"), "grid_type": "geometric"},
]


def main(body_js: str) -> None:
    records = []
    for case in CASES:
        mcp_input = {"base": case["base"], "quote": "USDT", "buOrderData": {
            "top": str(case["top"]), "bottom": str(case["bottom"]), "row": case["row"],
            "grid_type": case.get("grid_type", "arithmetic"), "trend": case["trend"],
            "leverage": case["leverage"], "quoteInvestment": str(case["quote_investment"]),
        }}
        out = subprocess.run([shutil.which("node") or "node", body_js], input=json.dumps(mcp_input), capture_output=True, text=True,
                             check=True, env={"PATH": "/usr/bin:/bin",
                                              "HOME": str(Path(body_js).parent)})
        records.append({"case": {k: str(v) if isinstance(v, Decimal) else v for k, v in case.items()},
                        "mcp_body": json.loads(out.stdout)})
    OUT.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")
    print(f"wrote {len(records)} cases to {OUT}")


if __name__ == "__main__":
    main(sys.argv[1])
