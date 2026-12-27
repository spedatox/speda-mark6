// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { black, fade, tones, white } from '../profile/theme'

/**
 * GlassSelect — the fluid-glass replacement for native <select>.
 *
 * Native dropdowns are OS chrome: white panels, blue highlights, no theming.
 * This renders the same compact trigger, but opens a liquid-glass popover in a
 * portal — and freezes the whole background behind it (blur + dim backdrop)
 * as part of the component, so no caller ever has to hand-roll the freeze
 * again. Flips upward when there is no room below, clamps to the viewport,
 * scrolls the selected option into view, closes on Esc / backdrop click.
 */

const MONO = "var(--font-mono)"
const UI = 'var(--font-ui)'

export interface GlassOption {
  value: string
  label: string
  /**
   * Optional collapsible section, e.g. the model's provider. When ANY option
   * carries one the popover groups by it and opens only the group holding the
   * current value — the model catalogue runs to a hundred-odd entries across
   * seven providers, and a flat list buries the one you came for. Options with
   * no group (a "PROFILE" default, say) stay pinned above the groups, always
   * visible. Omit it everywhere and the list renders flat exactly as before.
   */
  group?: string
}

interface Pos {
  left: number
  width: number
  maxHeight: number
  /** exactly one of top/bottom is set, depending on flip direction */
  top?: number
  bottom?: number
}

export default function GlassSelect({ value, options, onChange, tint, active = false, title, large = false }: {
  value: string
  options: GlassOption[]
  onChange: (value: string) => void
  /** Accent for the active state + selected option. */
  tint: string
  /** Whether the trigger renders in its tinted (pinned/engaged) state. */
  active?: boolean
  title?: string
  /** Full-size liquid-glass trigger (the war-room ROSTER CORES window) rather
   *  than the 18px compact bar used on dense boards. */
  large?: boolean
}) {
  const [open, setOpen] = useState(false)
  const [pos, setPos] = useState<Pos | null>(null)
  const btnRef = useRef<HTMLButtonElement>(null)
  const selectedRef = useRef<HTMLButtonElement>(null)

  const openMenu = () => {
    const r = btnRef.current?.getBoundingClientRect()
    if (!r) return
    const below = window.innerHeight - r.bottom - 12
    const above = r.top - 12
    const up = below < 180 && above > below
    const width = Math.max(r.width, 200)
    setPos({
      left: Math.max(8, Math.min(r.left, window.innerWidth - width - 8)),
      width,
      maxHeight: Math.min(300, up ? above : below),
      ...(up ? { bottom: window.innerHeight - r.top + 4 } : { top: r.bottom + 4 }),
    })
    setOpen(true)
  }

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') { e.stopPropagation(); setOpen(false) }
    }
    // Capture phase so an overlay's own Esc handler (war room minimize) never
    // fires while the dropdown is the topmost layer.
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open])

  useLayoutEffect(() => {
    if (open) selectedRef.current?.scrollIntoView({ block: 'nearest' })
  }, [open])

  const ungrouped = options.filter(o => !o.group)
  const groups: [string, GlassOption[]][] = []
  for (const o of options) {
    if (!o.group) continue
    const found = groups.find(g => g[0] === o.group)
    if (found) found[1].push(o)
    else groups.push([o.group, [o]])
  }
  const activeGroup = options.find(o => o.value === value)?.group ?? null
  const [openGroups, setOpenGroups] = useState<Set<string>>(new Set())
  // Every time it opens, land on the selected value's group rather than
  // wherever the last visit left the accordion.
  useEffect(() => {
    if (open) setOpenGroups(new Set(activeGroup ? [activeGroup] : []))
  }, [open, activeGroup])

  const current = options.find(o => o.value === value)

  return (
    <>
      <button
        ref={btnRef}
        onClick={openMenu}
        title={title}
        className={large ? 'hb-glass-xs' : undefined}
        style={large ? {
          width: '100%', height: 32, padding: '0 8px 0 12px',
          display: 'flex', alignItems: 'center', gap: 6,
          // Full liquid-glass trigger — occluding fill + specular catch, tinted
          // rim when pinned. Reads as a proper control, not a flat mono bar.
          border: `1px solid ${active ? `${fade(tint, 0.667)}` : 'var(--hb-edge)'}`,
          background: active
            ? `linear-gradient(${fade(tint, 0.122)}, ${fade(tint, 0.122)}), var(--glass-fill)`
            : 'linear-gradient(var(--glass-tint), var(--glass-tint)), var(--glass-menu)',
          boxShadow: `inset 0 1px 0 0 ${white(0.16)}, 0 2px 10px ${black(0.22)}`,
          color: active ? tint : 'var(--hb-text-dim)',
          fontFamily: UI, fontSize: '0.8125rem', fontWeight: 600, letterSpacing: '0.03em',
          cursor: 'pointer', transition: 'border-color 0.12s, background 0.12s, color 0.12s',
        } : {
          width: '100%', height: 18, padding: '0 4px',
          display: 'flex', alignItems: 'center', gap: 4,
          border: `1px solid ${active ? `${fade(tint, 0.533)}` : 'var(--hb-line)'}`,
          background: active ? `${fade(tint, 0.078)}` : 'var(--glass-fill)',
          color: active ? tint : 'var(--hb-icon)',
          fontFamily: MONO, fontSize: '0.5rem', letterSpacing: '0.05em',
          cursor: 'pointer', transition: 'border-color 0.12s, background 0.12s',
        }}
      >
        <span style={{ flex: 1, minWidth: 0, textAlign: 'left', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {current?.label ?? value}
        </span>
        <svg width={large ? 11 : 8} height={large ? 11 : 8} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"
          style={{ flexShrink: 0, opacity: large ? 0.7 : 1, transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 0.2s' }}>
          <polyline points="6 9 12 15 18 9" />
        </svg>
      </button>

      {open && pos && createPortal(
        <>
          {/* The freeze — one dimmed blur sheet over everything behind the menu. */}
          <div
            onClick={() => setOpen(false)}
            style={{
              position: 'fixed', inset: 0, zIndex: 9950,
              background: fade(tones.inkNight, 0.45),
              backdropFilter: 'var(--hb-holo-blur)', WebkitBackdropFilter: 'var(--hb-holo-blur)',
              animation: 'fadeIn 0.15s ease both',
            }}
          />
          <div
            className="hb-holo"
            style={{
              position: 'fixed', zIndex: 9951,
              left: pos.left, top: pos.top, bottom: pos.bottom,
              width: pos.width, maxHeight: pos.maxHeight,
              overflowY: 'auto', padding: '0.25rem 0',
              // Occluding glass — never trust backdrop blur alone for
              // readability (nested backdrop roots cancel it).
              background:
                'linear-gradient(var(--glass-tint), var(--glass-tint)), var(--glass-menu)',
              animation: 'dropDown 0.15s ease both',
            }}
          >
            {/* Ungrouped options stay pinned at the top — a "PROFILE" default
                must never be hidden behind a collapsed section. */}
            {(groups.length > 0 ? ungrouped : options).map(o => {
              const selected = o.value === value
              return (
                <button
                  key={o.value}
                  ref={selected ? selectedRef : undefined}
                  className="hb-glass-opt"
                  onClick={() => { onChange(o.value); setOpen(false) }}
                  style={{
                    display: 'block', width: '100%', textAlign: 'left',
                    padding: large ? '0.45rem 0.7rem' : '0.32rem 0.6rem', border: 'none', cursor: 'pointer',
                    background: selected ? `${fade(tint, 0.078)}` : 'transparent',
                    borderLeft: `2px solid ${selected ? tint : 'transparent'}`,
                    color: selected ? tint : 'var(--hb-text-dim)',
                    fontFamily: large ? UI : MONO,
                    fontSize: large ? '0.8125rem' : '0.56rem',
                    fontWeight: large ? 600 : 400,
                    letterSpacing: large ? '0.03em' : '0.08em',
                    whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                  }}
                >
                  {o.label}
                </button>
              )
            })}

            {groups.map(([g, opts]) => {
              const open_ = openGroups.has(g)
              const holdsActive = opts.some(o => o.value === value)
              return (
                <div key={g}>
                  <button
                    className="hb-glass-opt"
                    onClick={() => setOpenGroups(prev => {
                      const next = new Set(prev)
                      next.has(g) ? next.delete(g) : next.add(g)
                      return next
                    })}
                    style={{
                      display: 'flex', alignItems: 'center', gap: '0.35rem',
                      width: '100%', textAlign: 'left', border: 'none', cursor: 'pointer',
                      padding: large ? '0.45rem 0.7rem' : '0.32rem 0.6rem',
                      background: 'transparent',
                      borderLeft: `2px solid ${holdsActive ? tint : 'transparent'}`,
                      color: holdsActive ? tint : 'var(--hb-text-faint)',
                      fontFamily: MONO,
                      fontSize: large ? '0.62rem' : '0.52rem',
                      letterSpacing: '0.16em', textTransform: 'uppercase',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    <span style={{
                      display: 'inline-block', width: '0.5rem',
                      transform: open_ ? 'rotate(90deg)' : 'none',
                      transition: 'transform 120ms ease',
                    }}>{'›'}</span>
                    {g}
                    <span style={{ opacity: 0.55 }}>{opts.length}</span>
                    {!open_ && holdsActive && <span style={{ color: tint }}>{'●'}</span>}
                  </button>

                  {open_ && opts.map(o => {
                    const selected = o.value === value
                    return (
                      <button
                        key={o.value}
                        ref={selected ? selectedRef : undefined}
                        className="hb-glass-opt"
                        onClick={() => { onChange(o.value); setOpen(false) }}
                        style={{
                          display: 'block', width: '100%', textAlign: 'left',
                          padding: large ? '0.45rem 0.7rem 0.45rem 1.35rem' : '0.32rem 0.6rem 0.32rem 1.2rem',
                          border: 'none', cursor: 'pointer',
                          background: selected ? `${fade(tint, 0.078)}` : 'transparent',
                          borderLeft: `2px solid ${selected ? tint : 'transparent'}`,
                          color: selected ? tint : 'var(--hb-text-dim)',
                          fontFamily: large ? UI : MONO,
                          fontSize: large ? '0.8125rem' : '0.56rem',
                          fontWeight: large ? 600 : 400,
                          letterSpacing: large ? '0.03em' : '0.08em',
                          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
                        }}
                      >
                        {o.label}
                      </button>
                    )
                  })}
                </div>
              )
            })}
          </div>
        </>,
        document.body,
      )}
    </>
  )
}
