"""寫入動作的稽核紀錄（JSONL，只附加）。

每筆寫入至少有兩列：執行前的 executing，執行後的 result。
啟動時若有 executing 找不到對應的 result，代表上次在送出後中斷，結果未知。
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any

AUDIT_PATH = Path("logs/audit.jsonl")


def append(event: dict[str, Any], path: Path = AUDIT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ts": time.time(), **event}, ensure_ascii=False, default=str)
    with path.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
        f.flush()
        os.fsync(f.fileno())


def read(path: Path = AUDIT_PATH) -> list[dict[str, Any]]:
    """讀取全部紀錄。寫到一半的最後一行（當機造成）直接略過。"""
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def unfinished(path: Path = AUDIT_PATH) -> list[dict[str, Any]]:
    """已送出、但沒有結果紀錄的寫入。"""
    rows = read(path)
    done = {r["id"] for r in rows if r.get("event") == "result"}
    return [r for r in rows if r.get("event") == "executing" and r["id"] not in done]
