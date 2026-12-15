# OpenRouter Provider Router

A [Hermes Agent](https://github.com/NousResearch/hermes-agent) plugin that compares every upstream
provider OpenRouter offers for a model, ranks them by **stability > price > speed**, and hard-locks
the best one. When you switch to an OpenRouter model it locks the current winner automatically; you
can override the pick from a desktop pane. The pane also shows your OpenRouter account balance.

## What it adds

- **Desktop pane** — a sortable table of every provider for the current model: input / output /
  cache price per million tokens, p50 latency, p50 throughput, 30-minute uptime, and one-click lock.
  Opened from the `OR` button to the right of the composer.
- **Automatic lock** — on every model switch to an OpenRouter model the plugin ranks the providers
  and writes a hard pin for the top one, so the first request already goes where you want.
- **Account balance bar** — credits, used, this month, converted to CNY at a single rate constant.
- **Model menu badge / composer pill** — shows how many providers are eligible, or which one is
  pinned.
- **Two agent tools** — `openrouter_compare` and `openrouter_apply`, so the agent can do the same
  thing without the UI.
- **Bilingual UI** — English and Simplified Chinese, following the app's `display.language`.

## How it differs from `openrouter-provider-picker`

`openrouter-provider-picker` is a **manual** picker: it lists the providers for a model and you tick
the ones you want. This plugin is an **automatic** one: it ranks providers by measured uptime, price
and speed, locks the winner on model switch, and keeps a manual override when you choose one. Both
write the same Hermes config key (`provider_routing.models.<model>.only`), so you should run one or
the other, not both.

## Install

```bash
hermes plugins install LohasGuy/hermes-openrouter-router
hermes plugins enable openrouter-router
```

Then enable the desktop half in **Settings → Plugins** (the in-app switch and `plugins.enabled` are
separate gates) and run **Reload desktop plugins** from the command palette if the `OR` button does
not appear.

## Requirements

- Hermes Agent with the desktop plugin SDK (`usePluginI18n`, `host.openWorkspace`).
- `OPENROUTER_API_KEY` in the active profile's Hermes secret scope, read through
  `agent.secret_scope.get_secret("OPENROUTER_API_KEY")` (no process-env or `.env` fallback).
  The key is only sent to `openrouter.ai`; cross-origin redirects are refused.

## What it writes

Only per-model pins:

```yaml
provider_routing:
  models:
    "deepseek/deepseek-v4.1-flash-1017":
      only: [wafer]
```

It never writes the flat top-level `provider_routing.only`, because that would leak a pin onto every
other OpenRouter model. Per-model pins are re-read on every request, so a change applies to the next
turn without a restart or a new chat.

## Ranking

1. Eligible = provider `status == 0`, 30-minute uptime ≥ 99% (falls back to 1-day uptime),
   the endpoint supports `tools`, and its known p50 latency is ≤ 3000 ms. A provider with
   unknown latency stays eligible (missing data is not proof of slowness) and ranks last on
   the speed key.
2. Sort by uptime descending, then blended cost ascending (input : output : cache = 1 : 1 : 1),
   then p50 latency ascending, then throughput descending.
3. No eligible provider → the model's pin is removed and the UI warns, so an upstream outage cannot
   trap a session behind a dead provider.
4. A manual pick is kept as long as it stays eligible.

Data comes from OpenRouter's public endpoints (`/api/v1/providers`,
`/api/v1/models/<id>/endpoints`) plus the server-rendered model page for p50 latency and
throughput. Responses are cached for 10 minutes per model. Cache and state files live under the
active profile's `<HERMES_HOME>/cache/openrouter-router/`, resolved per call.

## Limitations

- Ranking depends on OpenRouter's model page HTML; if that page changes shape, latency and
  throughput fall back to `—` and ranking uses price + uptime only.
- The first switch to an uncached model can take 1–2 seconds to fetch data; the very first message
  of that turn may go out before the pin lands.
- The pin only affects requests whose provider is `openrouter`. Nous Portal ignores caller routing.
- The balance figure is account-level (credits minus usage), not per-key, unless the key itself has
  a limit.
- CNY conversion uses a single constant (`6.8`), not a live FX rate.

## 中文说明

给 Hermes 用的 OpenRouter 提供商对比与硬锁插件。按稳定性 > 价格 > 速度给每个模型的全部上游
提供商排名（p50 延迟超过 3000ms 的直接不合格；延迟未知的仍算合格，只是排在后面），切到
OpenRouter 模型时自动锁第一名；面板里可以手动改锁，并显示账户余额（人民币，固定 1 USD = ¥6.8）。

和已有的 `openrouter-provider-picker` 的区别：那个是手动勾选，这个是自动排名加锁。两者写同一
个配置键，装一个就行。

安装：

```bash
hermes plugins install LohasGuy/hermes-openrouter-router
hermes plugins enable openrouter-router
```

然后在 设置 → 插件 里打开桌面半，命令面板执行 Reload desktop plugins。界面中英文跟随 Hermes
的显示语言设置。

## License

MIT — see [LICENSE](LICENSE).
