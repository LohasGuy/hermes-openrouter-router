"""OpenRouter provider comparison + hard-lock routing for Hermes.

Data sources:
  * https://openrouter.ai/api/v1/providers                  -> name -> slug map
  * https://openrouter.ai/api/v1/models/<id>/endpoints      -> price / uptime / status
  * https://openrouter.ai/<id> (HTML, server-rendered JSON) -> p50 latency / throughput

Scoring: stability > price > speed (weights 1:1:1 on normalised ranks).
Hard lock writes provider_routing.models.<model>.only = [slug].
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

PLUGIN_DIR = Path(__file__).resolve().parent


# 运行时状态出同步目录：源码在 OneDrive 项目目录（多端同步），cache/state 若写在此处
# 会因多端并发写产生 OneDrive conflict 副本。落点跟当前 active profile 的 HERMES_HOME，
# 每次调用现取（同一宿主进程可能托管多个 profile，不能在 import 时定死）。
def _state_dir() -> Path:
    from hermes_constants import get_hermes_home
    return Path(get_hermes_home()) / "cache" / "openrouter-router"


def _cache_file() -> Path:
    return _state_dir() / "cache.json"


def _state_file() -> Path:
    return _state_dir() / "state.json"

_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"
_PROVIDERS_TTL = 3600
_MODEL_TTL = 600
_LOCK = threading.RLock()

# eligibility thresholds
_MIN_UPTIME = 99.0
# A provider slower than this (p50 latency, when known) is not eligible: a 7 s
# first token is worse than paying a little more. Unknown latency stays eligible
# (missing data is not evidence of slowness) and ranks last on the speed key.
_MAX_LATENCY_MS = 3000.0
_REQUIRED_PARAM = "tools"


# --------------------------------------------------------------------------- io
def _read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _cache() -> dict:
    return _read_json(_cache_file())


def _state() -> dict:
    return _read_json(_state_file())


def _save_state(state: dict) -> None:
    _write_json(_state_file(), state)


def _http_get(url: str, timeout: int = 25) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": _UA, "Accept": "application/json,text/html"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


# ------------------------------------------------------------------- providers
def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


def providers_map(refresh: bool = False) -> dict[str, str]:
    """normalized name/slug -> canonical provider slug."""
    cache = _cache()
    entry = cache.get("providers") or {}
    if not refresh and entry.get("ts", 0) + _PROVIDERS_TTL > time.time():
        return entry.get("map") or {}
    try:
        raw = json.loads(_http_get("https://openrouter.ai/api/v1/providers"))
        mapping: dict[str, str] = {}
        for item in raw.get("data") or []:
            slug = (item.get("slug") or "").strip()
            name = (item.get("name") or "").strip()
            if not slug:
                continue
            for key in {_norm(name), _norm(slug)}:
                if key:
                    mapping[key] = slug
        cache["providers"] = {"ts": time.time(), "map": mapping}
        _write_json(_cache_file(), cache)
        return mapping
    except Exception as exc:
        logger.warning("openrouter providers fetch failed: %s", exc)
        return entry.get("map") or {}


def endpoints(model: str) -> list[dict]:
    url = f"https://openrouter.ai/api/v1/models/{model}/endpoints"
    raw = json.loads(_http_get(url))
    return ((raw.get("data") or {}).get("endpoints")) or []


# ----------------------------------------------------------------- page stats
def page_stats(model: str, refresh: bool = False) -> dict[str, dict]:
    """permaslug -> {latency_p50_ms, throughput_p50_tps, status} parsed from page HTML."""
    cache = _cache()
    entry = (cache.get("pages") or {}).get(model) or {}
    if not refresh and entry.get("ts", 0) + _MODEL_TTL > time.time():
        return entry.get("stats") or {}
    stats: dict[str, dict] = {}
    try:
        html = _http_get(f"https://openrouter.ai/{model}", timeout=40)
        text = html.replace('\\"', '"')
        # Stats blocks are keyed by endpoint_id and sit *after* their provider object.
        # For each stats block, look back ~4KB for the nearest provider_permaslug.
        seen: dict[str, set[tuple]] = {}
        for m in re.finditer(r'"endpoint_id":"([0-9a-f\-]{36})"', text):
            chunk = text[m.start():m.start() + 1600]
            lat = re.search(r'"p50_latency":([0-9.]+)', chunk)
            tps = re.search(r'"p50_throughput":([0-9.]+)', chunk)
            if not (lat or tps):
                continue
            pre = text[max(0, m.start() - 4000):m.start()]
            pm = [x.group(1) for x in re.finditer(r'"provider_permaslug":"([^"]+)"', pre)]
            if not pm:
                continue
            key = pm[-1]
            pair = (float(lat.group(1)) if lat else None,
                    float(tps.group(1)) if tps else None)
            seen.setdefault(key, set()).add(pair)
        for key, pairs in seen.items():
            lats = [p[0] for p in pairs if p[0] is not None]
            tpss = [p[1] for p in pairs if p[1] is not None]
            stats[key] = {
                "latency_p50_ms": min(lats) if lats else None,
                "throughput_p50_tps": max(tpss) if tpss else None,
                "status": 0,
            }
        cache = _cache()
        cache.setdefault("pages", {})[model] = {"ts": time.time(), "stats": stats}
        _write_json(_cache_file(), cache)
    except Exception as exc:
        logger.warning("openrouter page stats fetch failed for %s: %s", model, exc)
    return stats


# ------------------------------------------------------------------- compare
def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _aggregate(eps: list[dict]) -> dict[str, dict]:
    """provider_name -> aggregated metrics across that provider's endpoints."""
    out: dict[str, dict] = {}
    for ep in eps:
        name = (ep.get("provider_name") or "").strip()
        if not name:
            continue
        pricing = ep.get("pricing") or {}
        params = ep.get("supported_parameters") or []
        up30 = ep.get("uptime_last_30m")
        up1d = ep.get("uptime_last_1d")
        status = ep.get("status")
        row = out.setdefault(name, {
            "provider": name,
            "input_per_token": None,
            "output_per_token": None,
            "cache_per_token": None,
            "uptime_30m": None,
            "uptime_1d": None,
            "status": None,
            "supports_tools": False,
            "endpoints": 0,
        })
        row["endpoints"] += 1
        for key, field in (("prompt", "input_per_token"), ("completion", "output_per_token"),
                           ("input_cache_read", "cache_per_token")):
            val = _num(pricing.get(key), -1)
            if val >= 0 and (row[field] is None or val < row[field]):
                row[field] = val
        if _num(status, -99) == 0 or row["status"] is None:
            row["status"] = status if row["status"] is None else min(_num(row["status"], 99), _num(status, 99))
        for key, field in (("uptime_last_30m", "uptime_30m"), ("uptime_last_1d", "uptime_1d")):
            val = _num(ep.get(key), -1)
            if val >= 0 and (row[field] is None or val > row[field]):
                row[field] = val
        if _REQUIRED_PARAM in params:
            row["supports_tools"] = True
    return out


def _speed_for(name: str, stats: dict[str, dict], pmap: dict[str, str]) -> tuple[float | None, float | None]:
    keys = [_norm(name)]
    slug = pmap.get(_norm(name))
    if slug:
        keys.append(_norm(slug))
    best_lat = None
    best_tps = None
    for permaslug, st in stats.items():
        if _norm(permaslug) in keys:
            if st.get("latency_p50_ms") is not None:
                best_lat = st["latency_p50_ms"] if best_lat is None else min(best_lat, st["latency_p50_ms"])
            if st.get("throughput_p50_tps") is not None:
                best_tps = st["throughput_p50_tps"] if best_tps is None else max(best_tps, st["throughput_p50_tps"])
    return best_lat, best_tps


def compare(model: str, refresh: bool = False) -> dict:
    pmap = providers_map(refresh=refresh)
    eps = endpoints(model)
    stats = page_stats(model, refresh=refresh)
    rows = _aggregate(eps)

    providers: list[dict] = []
    for name, row in rows.items():
        slug = pmap.get(_norm(name)) or _norm(name).replace(" ", "-") or None
        lat, tps = _speed_for(name, stats, pmap)
        inp = row["input_per_token"]
        out = row["output_per_token"]
        cache = row["cache_per_token"]
        composite = None
        if inp is not None and out is not None:
            composite = ((inp or 0) + (out or 0) + (cache or 0)) * 1_000_000
        up30 = row["uptime_30m"]
        up1d = row["uptime_1d"]
        eff_uptime = up30 if up30 is not None else up1d
        reasons: list[str] = []
        if row["status"] not in (None, 0):
            reasons.append(f"status={row['status']}")
        if eff_uptime is not None and eff_uptime < _MIN_UPTIME:
            reasons.append(f"uptime={eff_uptime:.2f}%")
        if lat is not None and lat > _MAX_LATENCY_MS:
            reasons.append(f"latency={round(lat)}ms")
        if not row["supports_tools"]:
            reasons.append("no tools")
        if not slug:
            reasons.append("unknown slug")
        providers.append({
            "provider": name,
            "slug": slug,
            "eligible": not reasons,
            "reasons": reasons,
            "input_per_m_usd": round((inp or 0) * 1_000_000, 6) if inp is not None else None,
            "output_per_m_usd": round((out or 0) * 1_000_000, 6) if out is not None else None,
            "cache_per_m_usd": round((cache or 0) * 1_000_000, 6) if cache is not None else None,
            "composite_per_m_usd": round(composite, 6) if composite is not None else None,
            "uptime_30m": up30,
            "uptime_1d": up1d,
            "latency_p50_ms": lat,
            "throughput_p50_tps": tps,
            "status": row["status"],
            "supports_tools": row["supports_tools"],
        })

    eligible = [p for p in providers if p["eligible"]]
    eligible.sort(key=lambda p: (
        -(p["uptime_30m"] if p["uptime_30m"] is not None else (p["uptime_1d"] or 0)),
        p["composite_per_m_usd"] if p["composite_per_m_usd"] is not None else 9e9,
        p["latency_p50_ms"] if p["latency_p50_ms"] is not None else 9e9,
        -(p["throughput_p50_tps"] or 0),
    ))
    ineligible = [p for p in providers if not p["eligible"]]

    cfg = _load_config()
    locked = _locked_slug(cfg, model)
    return {
        "model": model,
        "fetched_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "cached": not refresh,
        "locked": locked,
        "recommended": eligible[0]["slug"] if eligible else None,
        "recommended_provider": eligible[0]["provider"] if eligible else None,
        "eligible": eligible,
        "ineligible": ineligible,
        "count": len(providers),
    }


# -------------------------------------------------------------------- config
def _load_config() -> dict:
    from hermes_cli.config import load_config
    return load_config()


def _locked_slug(cfg: dict, model: str) -> str | None:
    try:
        from hermes_constants import resolve_per_model_provider_routing
        pr = cfg.get("provider_routing") or {}
        entry = resolve_per_model_provider_routing(model, pr.get("models") if isinstance(pr, dict) else None)
        only = entry.get("only") if isinstance(entry, dict) else None
        if isinstance(only, list) and only:
            return str(only[0])
        if isinstance(only, str) and only:
            return only
    except Exception as exc:
        logger.warning("read provider_routing failed: %s", exc)
    return None


def _save_config(mutate) -> dict:
    """Load, mutate, save with provider_routing preserved, then verify by readback."""
    from hermes_cli.config import load_config, save_config
    cfg = load_config()
    mutate(cfg)
    save_config(cfg, strip_defaults=True, preserve_keys={("provider_routing",)})
    return load_config()


def _set_only(cfg: dict, model: str, slug: str | None) -> None:
    pr = cfg.setdefault("provider_routing", {})
    models = pr.setdefault("models", {})
    if slug:
        models.setdefault(model, {})["only"] = [slug]
    else:
        models.pop(model, None)
        if not models:
            cfg.pop("provider_routing", None)


def _record_state(model: str, slug: str | None, manual: bool, action: str) -> None:
    state = _state()
    models = state.setdefault("models", {})
    if slug:
        models[model] = {"slug": slug, "manual": manual, "ts": time.time(), "action": action}
    else:
        models.pop(model, None)
    _write_json(_state_file(), state)


def _state_entry(model: str) -> dict:
    return ((_state().get("models") or {}).get(model)) or {}


def _eligible_slugs(model: str, refresh: bool = False) -> tuple[set[str], str | None, list[dict]]:
    data = compare(model, refresh=refresh)
    slugs = {p["slug"] for p in data["eligible"] if p["slug"]}
    return slugs, data.get("recommended"), data["eligible"]


# --------------------------------------------------------------------- apply
def apply(model: str, provider: str, manual: bool = True) -> dict:
    if not model or not provider:
        return {"ok": False, "error": "model and provider are required"}
    slugs, _, eligible = _eligible_slugs(model, refresh=True)
    if provider not in slugs:
        return {"ok": False, "error": f"{provider} is not an eligible provider for {model}",
                "eligible": sorted(slugs)}
    cfg = _save_config(lambda c: _set_only(c, model, provider))
    readback = _locked_slug(cfg, model)
    ok = readback == provider
    if ok:
        _record_state(model, provider, manual, "apply")
    return {"ok": ok, "model": model, "only": readback,
            "error": None if ok else "config readback mismatch"}


def autolock(model: str, refresh: bool = False) -> dict:
    if not model:
        return {"ok": False, "error": "model required"}
    slugs, recommended, eligible = _eligible_slugs(model, refresh=refresh)
    entry = _state_entry(model)
    manual_slug = entry.get("slug") if entry.get("manual") else None
    target = manual_slug if manual_slug in slugs else recommended
    cfg = _load_config()
    current = _locked_slug(cfg, model)

    if not target:
        if current:
            _save_config(lambda c: _set_only(c, model, None))
            _record_state(model, None, False, "unlocked")
            _broadcast("unlocked", {"model": model, "reason": "no eligible provider"})
            return {"ok": True, "action": "unlocked", "model": model, "only": None}
        return {"ok": True, "action": "none", "model": model, "only": None}

    if current == target:
        _record_state(model, target, bool(manual_slug), "kept")
        return {"ok": True, "action": "kept", "model": model, "only": target}

    cfg = _save_config(lambda c: _set_only(c, model, target))
    readback = _locked_slug(cfg, model)
    _record_state(model, target, bool(manual_slug), "autolock")
    _broadcast("locked", {"model": model, "only": readback, "manual": bool(manual_slug)})
    return {"ok": readback == target, "action": "locked", "model": model, "only": readback,
            "manual": bool(manual_slug), "candidates": [p["slug"] for p in eligible[:5]]}


def guard() -> dict:
    """Rewrite only when the per-model entry is MISSING; warn on conflicts."""
    cfg = _load_config()
    state = _state().get("models") or {}
    fixed, conflicts = [], []
    for model, entry in state.items():
        slug = entry.get("slug")
        if not slug:
            continue
        if _locked_slug(cfg, model) is None:
            cfg = _save_config(lambda c, m=model, s=slug: _set_only(c, m, s))
            fixed.append({"model": model, "only": _locked_slug(cfg, model)})
        elif _locked_slug(cfg, model) != slug:
            conflicts.append({"model": model, "expected": slug, "actual": _locked_slug(cfg, model)})
    if conflicts:
        _broadcast("conflict", {"conflicts": conflicts})
    return {"ok": True, "fixed": fixed, "conflicts": conflicts}


def _broadcast(kind: str, payload: dict) -> None:
    try:
        from hermes_cli.plugin_events import broadcast_plugin_event
        broadcast_plugin_event("openrouter-router", f"routing.{kind}", payload)
    except Exception as exc:
        logger.debug("broadcast failed: %s", exc)


# ----------------------------------------------------------------- 账户余额
# OpenRouter 没有单独的 balance 端点：累计购买额度 - 累计用量 = 剩余余额。
# 单位 USD；面板统一按 CNY_PER_USD 折人民币（与 hermes-ops-hud 同一口径）。
CNY_PER_USD = 6.8
_BALANCE_TTL = 60.0
# Keyed by (active profile home, key) so a multiplexed host never serves one
# profile's balance from another profile's cache entry.
_balance_cache: dict[str, dict[str, Any]] = {}


def _openrouter_key() -> str:
    """OPENROUTER_API_KEY via Hermes' profile-aware secret scope only.

    No process-env / ``.env`` fallback: Hermes hands plugins secrets through
    ``agent.secret_scope`` so multiplexed profiles cannot read each other's keys.
    """
    from agent.secret_scope import get_secret

    return (get_secret("OPENROUTER_API_KEY", "") or "").strip()


def _origin(url: str) -> tuple[str, str, int]:
    parts = urllib.parse.urlsplit(url)
    scheme = (parts.scheme or "").lower()
    port = parts.port or (443 if scheme == "https" else 80)
    return scheme, (parts.hostname or "").lower(), port


class _SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse redirects that change scheme, host or port (Authorization stays put)."""

    def __init__(self, origin: tuple[str, str, int]) -> None:
        self._origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if _origin(newurl) != self._origin:
            raise urllib.error.HTTPError(
                req.full_url, code,
                f"refusing cross-origin redirect to {newurl}", headers, fp,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _http_get_json(url: str, *, key: str = "", timeout: int = 20) -> dict:
    headers = {"User-Agent": _UA, "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    req = urllib.request.Request(url, headers=headers)
    opener = urllib.request.build_opener(_SameOriginRedirectHandler(_origin(url)))
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def balance(refresh: bool = False) -> dict:
    """账户余额：``/api/v1/credits``（累计额度 - 累计用量）+ ``/api/v1/key``（日/周/月用量）。"""
    now = time.time()
    key = _openrouter_key()
    if not key:
        raise RuntimeError("missing_api_key: set OPENROUTER_API_KEY in Hermes' secret scope")
    cache_key = str(_state_dir()) + "\n" + key
    cached = _balance_cache.get(cache_key) or {}
    if not refresh and cached.get("payload") and now - float(cached.get("ts") or 0) < _BALANCE_TTL:
        return cached["payload"]
    credits = _http_get_json("https://openrouter.ai/api/v1/credits", key=key).get("data") or {}
    total = _num(credits.get("total_credits"), 0.0)
    usage = _num(credits.get("total_usage"), 0.0)
    left = round(total - usage, 6)

    keyinfo: dict = {}
    try:
        keyinfo = _http_get_json("https://openrouter.ai/api/v1/key", key=key).get("data") or {}
    except Exception as exc:  # 余额已拿到，用量明细缺失不阻断
        logger.info("openrouter key info unavailable: %s", exc)

    payload = {
        "balance_usd": left,
        "balance_cny": round(left * CNY_PER_USD, 2),
        "total_credits_usd": round(total, 6),
        "total_credits_cny": round(total * CNY_PER_USD, 2),
        "total_usage_usd": round(usage, 6),
        "total_usage_cny": round(usage * CNY_PER_USD, 2),
        "limit_remaining_usd": keyinfo.get("limit_remaining"),
        "usage_daily_usd": keyinfo.get("usage_daily"),
        "usage_weekly_usd": keyinfo.get("usage_weekly"),
        "usage_monthly_usd": keyinfo.get("usage_monthly"),
        "is_free_tier": keyinfo.get("is_free_tier"),
        "key_label": keyinfo.get("label"),
        "cny_per_usd": CNY_PER_USD,
        "fetched_at": now,
        "fetched_at_cst": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
    }
    _balance_cache[cache_key] = {"ts": now, "payload": payload}
    return payload


# ------------------------------------------------------------------ handlers
def handle_compare(args: dict, **kwargs) -> str:
    try:
        model = (args.get("model") or "").strip()
        if not model:
            return json.dumps({"error": "model required"}, ensure_ascii=False)
        return json.dumps(compare(model, refresh=bool(args.get("refresh"))), ensure_ascii=False)
    except Exception as exc:
        logger.exception("compare failed")
        return json.dumps({"error": str(exc)}, ensure_ascii=False)


def handle_apply(args: dict, **kwargs) -> str:
    try:
        return json.dumps(apply(
            (args.get("model") or "").strip(),
            (args.get("provider") or "").strip(),
            manual=bool(args.get("manual", True)),
        ), ensure_ascii=False)
    except Exception as exc:
        logger.exception("apply failed")
        return json.dumps({"error": str(exc)}, ensure_ascii=False)
