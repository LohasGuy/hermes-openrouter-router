// openrouter-router — desktop half.
// Comparison pane + model-menu badge + model-pill label.
// Auto-locks the best provider whenever the model changes to an OpenRouter model.
// Strings ship with the plugin: ctx.i18n.register + usePluginI18n follow the
// app's display.language (en / zh), falling back to en then the raw key.
import { host, useValue, usePluginI18n, Button, Badge, COMPOSER_AREAS } from '@hermes/plugin-sdk'
import { jsx, jsxs } from 'react/jsx-runtime'
import { useEffect, useRef, useState } from 'react'

const ID = 'openrouter-router'
const MODEL_MENU_ROW_AREA = 'model_menu_row'
const COMPOSER_MODEL_PILL = 'composer.modelPill'

const EN = {
  pane: { title: 'OpenRouter providers' },
  button: { title: 'Compare OpenRouter providers' },
  balance: {
    label: 'Balance',
    loading: 'Loading…',
    unavailable: 'Unavailable',
    used: (used, total) => `used ¥${used} / limit ¥${total}`,
    month: m => `· this month ¥${m}`,
    titleCredits: (credits, used) => `Credits ¥${credits} · Used ¥${used}`,
    titleMonth: m => `Last 30 days ¥${m}`,
    titleRate: (rate, at) => `Converted at 1 USD = ¥${rate} · read at ${at}`,
    titleKey: label => `key ${label}`,
    missingKey: 'No OpenRouter API key found (Hermes secret scope / environment / ~/.hermes/.env)',
    failed: 'Balance request failed'
  },
  model: { none: 'no model' },
  lock: {
    current: p => `Locked to ${p}`,
    none: 'Not locked (OpenRouter auto-routing)'
  },
  btn: {
    refresh: 'Refresh',
    refreshing: 'Refreshing…',
    hide: 'Hide',
    lock: 'Lock',
    locked: 'Locked'
  },
  table: {
    provider: 'Provider',
    input: 'In/M',
    output: 'Out/M',
    cache: 'Cache/M',
    latency: 'Latency',
    throughput: 'Throughput',
    uptime: 'Uptime'
  },
  badge: {
    locked: p => `lock ${p}`,
    recommended: 'pick',
    count: n => `${n} providers`
  },
  footer: n => `Ranked by stability > price > speed · ${n} eligible · applies on the next request`,
  notify: {
    locked: (p, m) => `Locked ${p} → ${m}`,
    unlocked: m => `No eligible provider; unlocked ${m}`
  }
}

const ZH = {
  pane: { title: 'OpenRouter 提供商' },
  button: { title: 'OpenRouter 提供商对比' },
  balance: {
    label: '账户余额',
    loading: '读取中…',
    unavailable: '读取失败',
    used: (used, total) => `已用 ¥${used} / 额度 ¥${total}`,
    month: m => `· 本月 ¥${m}`,
    titleCredits: (credits, used) => `累计额度 ¥${credits} · 累计已用 ¥${used}`,
    titleMonth: m => `近 30 天 ¥${m}`,
    titleRate: (rate, at) => `按 1 USD = ¥${rate} 折算 · 读取 ${at}`,
    titleKey: label => `key ${label}`,
    missingKey: '未找到 OPENROUTER_API_KEY（Hermes 密钥 / 环境变量 / ~/.hermes/.env）',
    failed: '余额加载失败'
  },
  model: { none: '无模型' },
  lock: {
    current: p => `当前锁定：${p}`,
    none: '未锁定（OpenRouter 自动路由）'
  },
  btn: {
    refresh: '刷新',
    refreshing: '刷新中…',
    hide: '隐藏',
    lock: '锁定',
    locked: '已锁'
  },
  table: {
    provider: '提供商',
    input: 'In/M',
    output: 'Out/M',
    cache: 'Cache/M',
    latency: '延迟',
    throughput: '吞吐',
    uptime: 'Uptime'
  },
  badge: {
    locked: p => `锁 ${p}`,
    recommended: '荐',
    count: n => `${n} 家`
  },
  footer: n => `按稳定性 > 价格 > 速度排序 · ${n} 家可选 · 修改下一轮请求生效`,
  notify: {
    locked: (p, m) => `已锁定 ${p} → ${m}`,
    unlocked: m => `无合格提供商，已解除 ${m} 的锁定`
  }
}

// Fallback for a desktop without ctx.i18n (older builds): English literals.
const pick = (tree, key) =>
  key.split('.').reduce((cur, part) => (cur && typeof cur === 'object' ? cur[part] : undefined), tree)
const tr = (ctx, key, ...args) => {
  try {
    if (ctx && ctx.i18n && typeof ctx.i18n.t === 'function') return ctx.i18n.t(key, ...args)
  } catch (_) {}
  const value = pick(EN, key)
  return typeof value === 'function' ? value(...args) : value != null ? value : key
}

// model -> { count, locked, recommended, provider, ts }
const info = {}
const listeners = new Set()
const notify = () => listeners.forEach(fn => fn())
const setInfo = (model, value) => { info[model] = value; notify() }

// host.state.model is the composer's global draft atom, which can diverge from a
// stored chat's own model (e.g. after a resume/restart). session.info carries the
// live session model, so remember it per stored session and resolve from there.
const sessionModels = new Map()
const modelWatchers = new Set()
const pendingModelLookups = new Set()
function rememberSessionModel(session, model) {
  if (!session || !model || sessionModels.get(session) === model) return
  sessionModels.set(session, model)
  modelWatchers.forEach(fn => fn())
}
// After a plugin reload the live session's earlier session.info is gone; ask the
// gateway for the live session list once to recover the focused session's model.
function resolveSessionModel(sessionId) {
  if (!sessionId || sessionModels.has(sessionId) || pendingModelLookups.has(sessionId)) return
  if (typeof host.request !== 'function') return
  pendingModelLookups.add(sessionId)
  host.request('session.active_list', { current_session_id: sessionId })
    .then(res => {
      const row = ((res && res.sessions) || []).find(s => s.id === sessionId || s.session_key === sessionId)
      if (row && row.model) rememberSessionModel(sessionId, row.model)
    })
    .catch(() => {})
    .finally(() => pendingModelLookups.delete(sessionId))
}
function useSessionModel() {
  const fallback = useValue(host.state.model)
  const focused = useValue(host.state.focusedStoredSessionId || host.state.activeSessionId || host.state.model)
  const [, setTick] = useState(0)
  useEffect(() => {
    const fn = () => setTick(t => t + 1)
    modelWatchers.add(fn)
    resolveSessionModel(focused)
    return () => modelWatchers.delete(fn)
  }, [focused])
  return (focused && sessionModels.get(focused)) || fallback
}

const isOpenRouter = (model, provider) =>
  provider === 'openrouter' || (!provider && typeof model === 'string' && model.includes('/'))

const unwrap = res => (res && res.data !== undefined ? res.data : res)

// 账户余额：¥ 两位小数；缺值给 —
const fmtMoney = v => {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '—'
  return Number(v).toFixed(2)
}

const toCny = (usd, rate) => (usd === null || usd === undefined ? null : Number(usd) * (rate || 6.8))

async function loadBalance(ctx, refresh) {
  const res = unwrap(await ctx.rest(`/balance${refresh ? '?refresh=true' : ''}`)) || {}
  if (res.ok === false) throw new Error(res.error || tr(ctx, 'balance.failed'))
  return res
}

const balanceTitle = (b, t) =>
  [
    t('balance.titleCredits', fmtMoney(b.total_credits_cny), fmtMoney(b.total_usage_cny)),
    b.usage_monthly_usd != null ? t('balance.titleMonth', fmtMoney(toCny(b.usage_monthly_usd, b.cny_per_usd))) : '',
    t('balance.titleRate', b.cny_per_usd, b.fetched_at_cst),
    b.key_label ? t('balance.titleKey', b.key_label) : ''
  ].filter(Boolean).join('\n')

async function loadCompare(ctx, model, refresh) {
  const q = `/compare?model=${encodeURIComponent(model)}${refresh ? '&refresh=true' : ''}`
  const data = unwrap(await ctx.rest(q))
  if (data && !data.error) {
    setInfo(model, {
      count: data.count,
      locked: data.locked,
      recommended: data.recommended,
      provider: data.recommended_provider,
      ts: Date.now(),
      rows: data.eligible || [],
      ineligible: data.ineligible || []
    })
  }
  return data
}

let workspaceClose = null
let paneDispose = null
let lastModel = ''
let lastSession = ''
let hiddenModel = ''

function closeProviderPane() {
  if (workspaceClose) {
    const close = workspaceClose
    workspaceClose = null
    try { close() } catch (_) {}
  }
  if (paneDispose) {
    try { paneDispose() } catch (_) {}
    paneDispose = null
  }
}

function openProviderPane(ctx, model) {
  if (workspaceClose || paneDispose || hiddenModel === model) return
  if (typeof host.openWorkspace === 'function') {
    workspaceClose = host.openWorkspace(ID, {
      title: tr(ctx, 'pane.title'),
      dock: { pane: 'workspace', pos: 'right' },
      minWidth: '24rem',
      render: () => jsx(ProviderPane, {
        ctx,
        onHide: () => { hiddenModel = model; closeProviderPane() }
      }),
      onClose: () => { hiddenModel = model; workspaceClose = null }
    })
    return
  }
  // Fallback for older desktops: a right-side pane. It may only appear in the
  // pane menu, so this path is best-effort.
  paneDispose = ctx.register({
    id: 'openrouter-provider-pane',
    area: 'panes',
    title: tr(ctx, 'pane.title'),
    data: { placement: 'right', width: '460px', uncloseable: true },
    render: () => jsx(ProviderPane, {
      ctx,
      onHide: () => { hiddenModel = model; closeProviderPane() }
    })
  })
}

function ComposerOpenButton({ ctx }) {
  const model = useSessionModel()
  const t = usePluginI18n(ID)
  return jsx(Button, {
    type: 'button',
    size: 'xs',
    variant: 'ghost',
    title: t('button.title'),
    onClick: () => {
      const m = model || ''
      if (!m) return
      hiddenModel = ''
      openProviderPane(ctx, m)
    },
    children: 'OR'
  })
}

function ProviderPane({ ctx, onHide }) {
  const model = useSessionModel()
  const t = usePluginI18n(ID)
  const [state, setState] = useState({ loading: false, error: '', data: null })
  const [bal, setBal] = useState({ loading: true, error: '', data: null })
  // A slower compare() for the previous model must not overwrite the current one.
  const modelRef = useRef(model)
  modelRef.current = model
  const reqSeq = useRef(0)

  const refresh = async (force = false) => {
    if (!model) return
    const reqModel = model
    const seq = ++reqSeq.current
    setState(s => ({ ...s, loading: true, error: '' }))
    try {
      const data = await loadCompare(ctx, reqModel, force)
      if (modelRef.current !== reqModel || seq !== reqSeq.current) return
      setState({ loading: false, error: '', data })
    } catch (err) {
      if (modelRef.current !== reqModel || seq !== reqSeq.current) return
      setState({ loading: false, error: String(err && err.message ? err.message : err), data: null })
    }
  }

  const refreshBal = async (force = false) => {
    setBal(s => ({ ...s, loading: true, error: '' }))
    try {
      const data = await loadBalance(ctx, force)
      setBal({ loading: false, error: '', data })
    } catch (err) {
      setBal({ loading: false, error: String(err && err.message ? err.message : err), data: null })
    }
  }

  useEffect(() => {
    refresh(false)
    refreshBal(false)
    // Copy the shared cache into local state instead of re-fetching: loadCompare
    // calls setInfo -> notify, so a listener that called refresh again would loop
    // forever (each fetch notifies, each notify fetches).
    const fn = () => {
      const st = info[model]
      if (!st) return
      setState(s => ({
        ...s,
        data: {
          model,
          count: st.count,
          locked: st.locked,
          recommended_provider: st.provider,
          eligible: st.rows,
          ineligible: st.ineligible
        }
      }))
    }
    listeners.add(fn)
    return () => listeners.delete(fn)
  }, [model])

  const lock = async provider => {
    try {
      const res = await ctx.rest('/apply', {
        method: 'POST',
        body: { model, provider, manual: true }
      })
      if (!res || res.ok === false) {
        setState(s => ({ ...s, error: (res && res.error) || 'apply failed' }))
        return
      }
      await refresh(true)
      host.notify(t('notify.locked', provider, model), { kind: 'success' })
    } catch (err) {
      setState(s => ({ ...s, error: String(err) }))
    }
  }

  const data = state.data && state.data.model === model ? state.data : null
  const rows = data && data.eligible ? data.eligible : []
  const locked = data ? data.locked : null

  const balError = bal.error && bal.error.indexOf('missing_api_key') === 0
    ? t('balance.missingKey')
    : bal.error

  const balBar = jsxs('div', {
    className: 'flex flex-wrap items-center gap-x-2 gap-y-1 rounded border border-(--ui-border) bg-(--ui-surface) px-2 py-1',
    children: [
      jsx('span', { className: 'text-(--ui-text-tertiary)', children: t('balance.label') }),
      bal.data
        ? jsx('span', {
            className: 'font-medium',
            title: balanceTitle(bal.data, t),
            children: `¥${fmtMoney(bal.data.balance_cny)}`
          })
        : jsx('span', {
            className: balError ? 'text-red-400' : 'text-(--ui-text-tertiary)',
            title: balError || '',
            children: bal.loading ? t('balance.loading') : balError ? t('balance.unavailable') : '—'
          }),
      bal.data
        ? jsx('span', {
            className: 'text-(--ui-text-tertiary)',
            children: t('balance.used', fmtMoney(bal.data.total_usage_cny), fmtMoney(bal.data.total_credits_cny))
          })
        : null,
      bal.data
        ? jsx('span', {
            className: 'text-(--ui-text-tertiary)',
            children: t('balance.month', fmtMoney(toCny(bal.data.usage_monthly_usd, bal.data.cny_per_usd)))
          })
        : null
    ]
  })

  return jsxs('div', {
    className: 'flex h-full flex-col gap-2 p-2 text-xs',
    children: [
      jsxs('div', {
        className: 'flex items-center justify-between gap-2',
        children: [
          jsxs('div', {
            className: 'min-w-0',
            children: [
              jsx('div', { className: 'truncate font-medium', children: model || t('model.none') }),
              jsx('div', {
                className: 'text-(--ui-text-tertiary)',
                children: locked ? t('lock.current', locked) : t('lock.none')
              })
            ]
          }),
          jsxs('div', {
            className: 'flex items-center gap-1',
            children: [
              jsx(Button, {
                size: 'sm',
                variant: 'outline',
                disabled: state.loading,
                onClick: () => { refresh(true); refreshBal(true) },
                children: state.loading ? t('btn.refreshing') : t('btn.refresh')
              }),
              jsx(Button, {
                size: 'sm',
                variant: 'ghost',
                onClick: () => (onHide ? onHide() : null),
                children: t('btn.hide')
              })
            ]
          })
        ]
      }),
      balBar,
      state.error
        ? jsx('div', { className: 'rounded border border-red-500/40 p-2 text-red-400', children: state.error })
        : null,
      jsxs('div', {
        className: 'min-h-0 flex-1 overflow-auto rounded border border-(--ui-border)',
        children: jsxs('table', {
          className: 'w-full border-collapse',
          children: [
            jsx('thead', {
              children: jsx('tr', {
                className: 'sticky top-0 bg-(--ui-surface) text-left text-(--ui-text-tertiary)',
                children: [
                  t('table.provider'), t('table.input'), t('table.output'), t('table.cache'),
                  t('table.latency'), t('table.throughput'), t('table.uptime'), ''
                ].map((h, i) =>
                  jsx('th', { className: 'whitespace-nowrap px-2 py-1 font-normal', children: h }, i))
              })
            }),
            jsx('tbody', {
              children: rows.map((p, idx) => jsxs('tr', {
                className: 'border-t border-(--ui-border) hover:bg-(--ui-hover)',
                children: [
                  jsxs('td', {
                    className: 'whitespace-nowrap px-2 py-1',
                    children: [
                      jsx('span', { children: p.provider }),
                      p.slug === locked ? jsx(Badge, { className: 'ml-1', children: t('badge.locked', p.slug) }) : null,
                      idx === 0 && p.slug !== locked
                        ? jsx(Badge, { variant: 'secondary', className: 'ml-1', children: t('badge.recommended') })
                        : null
                    ]
                  }),
                  jsx('td', { className: 'px-2 py-1', children: p.input_per_m_usd ?? '—' }),
                  jsx('td', { className: 'px-2 py-1', children: p.output_per_m_usd ?? '—' }),
                  jsx('td', { className: 'px-2 py-1', children: p.cache_per_m_usd ?? '—' }),
                  jsx('td', { className: 'px-2 py-1', children: p.latency_p50_ms != null ? `${Math.round(p.latency_p50_ms)}ms` : '—' }),
                  jsx('td', { className: 'px-2 py-1', children: p.throughput_p50_tps != null ? `${Math.round(p.throughput_p50_tps)}tps` : '—' }),
                  jsx('td', { className: 'px-2 py-1', children: p.uptime_30m != null ? `${p.uptime_30m}%` : '—' }),
                  jsx('td', {
                    className: 'px-2 py-1',
                    children: jsx(Button, {
                      size: 'xs',
                      variant: p.slug === locked ? 'secondary' : 'ghost',
                      onClick: () => lock(p.slug),
                      children: p.slug === locked ? t('btn.locked') : t('btn.lock')
                    })
                  })
                ]
              }, `${p.slug}-${idx}`))
            })
          ]
        })
      }),
      jsx('div', {
        className: 'text-(--ui-text-tertiary)',
        children: t('footer', rows.length)
      })
    ]
  })
}

export default {
  id: ID,
  name: 'OpenRouter Provider Router',
  register(ctx) {
    // Ship both bundles; the app picks the active display.language.
    if (ctx.i18n && typeof ctx.i18n.register === 'function') {
      ctx.i18n.register({ en: EN, zh: ZH })
    }

    // Startup guard: restore missing per-model locks only (never overwrite a differing value).
    ctx.rest('/guard', { method: 'POST' }).catch(() => {})

    ctx.register({
      id: 'openrouter-row-badge',
      area: MODEL_MENU_ROW_AREA,
      data: {
        decorate: ({ provider, model }) => {
          if (!isOpenRouter(model, provider)) return null
          const st = info[model]
          if (!st) return null
          return { badge: st.locked ? tr(ctx, 'badge.locked', st.locked) : tr(ctx, 'badge.count', st.count) }
        }
      }
    })

    ctx.register({
      id: 'openrouter-pill-label',
      area: COMPOSER_MODEL_PILL,
      data: {
        label: ({ model }) => {
          const st = info[model]
          return st && st.locked ? `${model} · ${st.locked}` : null
        }
      }
    })

    ctx.register({
      id: 'openrouter-composer-button',
      area: COMPOSER_AREAS.actions,
      render: () => jsx(ComposerOpenButton, { ctx })
    })

    // Model switch: never auto-open the pane (input-box "OR" button is the only
    // entry). Still auto-close it when the model is not an OpenRouter model, and
    // still run autolock so the per-model provider stays pinned.
    host.onEvent('session.info', evt => {
      const payload = (evt && evt.payload) || evt || {}
      const model = payload.model || ''
      const provider = payload.provider || ''
      const session = payload.stored_session_id || payload.session_id || (evt && evt.session_id) || ''
      rememberSessionModel(session, model)
      const sessionChanged = session !== lastSession
      const changed = model !== lastModel || sessionChanged
      if (sessionChanged) {
        lastSession = session
        lastModel = model
        hiddenModel = ''        // reset hide-state per conversation
      } else if (changed) {
        hiddenModel = ''        // reset hide-state on model switch
        lastModel = model
      }
      if (!isOpenRouter(model, provider)) {
        closeProviderPane()
        return
      }
      ctx.rest('/autolock', { method: 'POST', body: { model } })
        .then(res => {
          const out = unwrap(res) || {}
          if (out.action === 'unlocked') {
            host.notify(tr(ctx, 'notify.unlocked', model), { kind: 'warning' })
          }
        })
        .catch(() => {})
        .finally(() => loadCompare(ctx, model, false).catch(() => {}))
    })
  }
}
