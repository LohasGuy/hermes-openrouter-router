"""Gateway routes for openrouter-router: /api/plugins/openrouter-router/*."""

from __future__ import annotations

import importlib.util
import json
import logging
import sys
from pathlib import Path

from fastapi import APIRouter

logger = logging.getLogger(__name__)

router = APIRouter()
_PLUGIN_DIR = Path(__file__).resolve().parent.parent
_MODULE = None


def _tools():
    global _MODULE
    if _MODULE is not None:
        return _MODULE
    if str(_PLUGIN_DIR) not in sys.path:
        sys.path.insert(0, str(_PLUGIN_DIR))
    spec = importlib.util.spec_from_file_location(
        "openrouter_router_tools", _PLUGIN_DIR / "tools.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    _MODULE = module
    return module


@router.get("/compare")
async def compare_route(model: str = "", refresh: bool = False):
    if not model:
        return {"ok": False, "error": "model query parameter required"}
    try:
        return {"ok": True, "data": _tools().compare(model, refresh=refresh)}
    except Exception as exc:
        logger.exception("compare failed")
        return {"ok": False, "error": str(exc)}


@router.post("/apply")
async def apply_route(body: dict):
    try:
        return _tools().apply(
            str(body.get("model", "")).strip(),
            str(body.get("provider", "")).strip(),
            manual=bool(body.get("manual", True)),
        )
    except Exception as exc:
        logger.exception("apply failed")
        return {"ok": False, "error": str(exc)}


@router.post("/autolock")
async def autolock_route(body: dict):
    try:
        return _tools().autolock(
            str(body.get("model", "")).strip(),
            refresh=bool(body.get("refresh", False)),
        )
    except Exception as exc:
        logger.exception("autolock failed")
        return {"ok": False, "error": str(exc)}


@router.get("/state")
async def state_route():
    try:
        state = _tools()._state()
        return {"ok": True, "state": state}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@router.post("/guard")
async def guard_route():
    try:
        return _tools().guard()
    except Exception as exc:
        logger.exception("guard failed")
        return {"ok": False, "error": str(exc)}


@router.get("/health")
async def health_route():
    return {"ok": True, "plugin": "openrouter-router"}


@router.get("/balance")
async def balance_route(refresh: bool = False):
    try:
        return {"ok": True, "data": _tools().balance(refresh=refresh)}
    except Exception as exc:
        logger.exception("balance failed")
        return {"ok": False, "error": str(exc)}
