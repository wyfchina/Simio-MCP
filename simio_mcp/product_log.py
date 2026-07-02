from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from .config import MCPConfig


def write_product_log(config: MCPConfig, event_type: str, **fields: Any) -> None:
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_type": event_type,
        **fields,
    }
    try:
        config.log_path.parent.mkdir(parents=True, exist_ok=True)
        with config.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True, default=str) + "\n")
    except OSError:
        pass
