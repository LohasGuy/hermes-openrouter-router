"""openrouter-router — provider comparison + hard lock for OpenRouter models."""

from __future__ import annotations

import json
import logging

from . import schemas, tools

logger = logging.getLogger(__name__)


def _slash_openrouter(raw_args: str, **kwargs) -> str:
    """`/openrouter compare <model>` or `/openrouter lock <model> <provider>`."""
    parts = (raw_args or "").split()
    if not parts:
        return "用法：/openrouter compare <model> | /openrouter lock <model> <provider> | /openrouter guard"
    cmd = parts[0].lower()
    try:
        if cmd == "compare" and len(parts) >= 2:
            data = tools.compare(parts[1], refresh=True)
            lines = [f'{data["model"]} — {data["count"]} 家，推荐 {data.get("recommended_provider")} ({data.get("recommended")})']
            for p in data["eligible"][:10]:
                lines.append(
                    f'  {p["provider"]:<16} ${p["composite_per_m_usd"]:<9} up30={p["uptime_30m"]} '
                    f'lat={p["latency_p50_ms"]} tps={p["throughput_p50_tps"]} slug={p["slug"]}'
                )
            return "\n".join(lines)
        if cmd == "lock" and len(parts) >= 3:
            res = tools.apply(parts[1], parts[2], manual=True)
            return json.dumps(res, ensure_ascii=False)
        if cmd == "guard":
            return json.dumps(tools.guard(), ensure_ascii=False)
    except Exception as exc:
        logger.exception("slash command failed")
        return f"失败：{exc}"
    return "未知命令"


def register(ctx):
    ctx.register_tool(
        name=schemas.COMPARE["name"],
        toolset="openrouter",
        schema=schemas.COMPARE,
        handler=tools.handle_compare,
    )
    ctx.register_tool(
        name=schemas.APPLY["name"],
        toolset="openrouter",
        schema=schemas.APPLY,
        handler=tools.handle_apply,
    )
    try:
        ctx.register_command("openrouter", _slash_openrouter,
                             description="OpenRouter 提供商对比 / 硬锁 / 守护检查")
    except Exception:
        logger.debug("slash command registration unavailable", exc_info=True)
