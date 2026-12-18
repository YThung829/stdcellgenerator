import { useMemo, useState } from 'react'
import type { ActionMeta, JsonProp } from './api'
import { Btn, Field, inputCls } from './ui'

/** Pull the effective type out of Pydantic's JSON Schema (anyOf [T, null] etc.). */
function kind(p: JsonProp): { t: string; nullable: boolean; enumVals?: unknown[] } {
  if (p.enum) return { t: 'enum', nullable: false, enumVals: p.enum }
  if (p.anyOf) {
    const nonNull = p.anyOf.filter((x) => x.type !== 'null')
    const nullable = nonNull.length < p.anyOf.length
    if (nonNull.length === 1) return { ...kind(nonNull[0]), nullable }
    return { t: 'any', nullable }
  }
  if (p.$ref) return { t: 'object', nullable: false }
  if (p.type === 'array') return { t: p.items?.type === 'string' ? 'strings' : 'json', nullable: false }
  return { t: p.type ?? 'any', nullable: false }
}

function parseValue(t: string, raw: string): unknown {
  if (raw.trim() === '') return undefined
  switch (t) {
    case 'integer': return parseInt(raw, 10)
    case 'number': return parseFloat(raw)
    case 'boolean': return raw === 'true'
    case 'strings': return raw.split(/[\s,]+/).filter(Boolean)
    case 'json': case 'object': return JSON.parse(raw)
    case 'any': try { return JSON.parse(raw) } catch { return raw }
    default: return raw
  }
}

/**
 * A form generated from an action's parameter schema -- the same schema the
 * LLMs get as their tool definition, so humans and agents see one contract.
 */
export function ActionForm({ actions, onRun, busy, disabled }: {
  actions: ActionMeta[]; busy: boolean; disabled?: boolean
  onRun: (name: string, params: Record<string, unknown>) => void
}) {
  const writable = actions.filter((a) => !a.readonly && a.name !== 'finish')
  const [name, setName] = useState('solve_full')
  const [values, setValues] = useState<Record<string, string>>({})
  const [err, setErr] = useState('')
  const action = writable.find((a) => a.name === name) ?? writable[0]
  const props = useMemo(() => Object.entries(action?.schema.properties ?? {}), [action])

  if (!action) return null

  const submit = () => {
    try {
      const params: Record<string, unknown> = {}
      for (const [key, p] of props) {
        const v = parseValue(kind(p).t, values[key] ?? '')
        if (v !== undefined) params[key] = v
      }
      setErr('')
      onRun(action.name, params)
    } catch (e) {
      setErr(`參數格式錯誤：${(e as Error).message}`)
    }
  }

  const groups: Record<string, string> = { setup: '設定', solve: '求解', model: '調模型', rules: '規則與積木', episode: 'Episode' }
  return (
    <div className="space-y-2.5">
      <Field label="Action">
        <select className={inputCls} value={action.name}
          onChange={(e) => { setName(e.target.value); setValues({}); setErr('') }}>
          {Object.entries(groups).map(([g, label]) => (
            <optgroup key={g} label={label}>
              {writable.filter((a) => a.category === g).map((a) => (
                <option key={a.name} value={a.name}>{a.name}{a.solves ? '  ·  會求解' : ''}</option>
              ))}
            </optgroup>
          ))}
        </select>
      </Field>
      <p className="text-[11.5px] leading-snug text-ink-400">{action.description}</p>
      {props.map(([key, p]) => {
        const k = kind(p)
        const val = values[key] ?? ''
        const set = (v: string) => setValues((s) => ({ ...s, [key]: v }))
        const required = action.schema.required?.includes(key)
        return (
          <Field key={key} label={`${key}${required ? '' : '（選填）'}`} hint={p.description}>
            {k.t === 'enum' ? (
              <select className={inputCls} value={val} onChange={(e) => set(e.target.value)}>
                <option value="">—</option>
                {k.enumVals!.map((v) => <option key={String(v)} value={String(v)}>{String(v)}</option>)}
              </select>
            ) : k.t === 'boolean' ? (
              <select className={inputCls} value={val} onChange={(e) => set(e.target.value)}>
                <option value="">{p.default === undefined ? '—' : `預設 (${String(p.default)})`}</option>
                <option value="true">true</option><option value="false">false</option>
              </select>
            ) : k.t === 'json' || k.t === 'object' ? (
              <textarea className={`${inputCls} h-16 font-mono`} value={val} onChange={(e) => set(e.target.value)}
                placeholder={k.t === 'json' ? '[{"name": "MM0S0", "x": 45}]' : '{}'} />
            ) : (
              <input className={inputCls} value={val} onChange={(e) => set(e.target.value)}
                placeholder={p.default !== undefined && p.default !== null ? `預設 ${String(p.default)}` : k.t === 'strings' ? 'MM0S0, MM1S0' : ''} />
            )}
          </Field>
        )
      })}
      {err && <p className="text-[13px] text-poly">{err}</p>}
      <Btn tone="primary" onClick={submit} disabled={busy || disabled}>
        {busy ? '執行中…' : action.solves ? `執行並求解` : '套用'}
      </Btn>
    </div>
  )
}
