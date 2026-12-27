// SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
// SPDX-License-Identifier: AGPL-3.0-or-later

import FormSelect from './FormSelect'
import { useCallback, useEffect, useState } from 'react'
import {
  getHouseParty, setHouseParty, getLockdown, standDownLockdown,
  getLifeboat, getDoormat, getOctavius, runOctaviusBackup,
  getOctaviusBackups, getOctaviusRestore, restoreOctavius,
} from '../lib/api'
import type { BackupEntry, OctaviusRestoreState, LockdownState, LifeboatState, DoormatState, OctaviusState } from '../lib/api'
import type { AppConfig } from '../lib/types'
import { SettingsSection, SettingsRow, PillBtn } from './settingsUI'
import SkyfallProjects from './SkyfallProjects'
import { SkeletonText } from './Skeleton'
import { useT } from '../lib/i18n'
import { fade, tones, white } from '../profile/theme'

/**
 * PROTOCOLS — the standing operational modes, in one place.
 *
 * Five of them now, and they do not all have the same shape, deliberately:
 *
 *   Lockdown   engaged through an authorization modal, stood down with a button
 *   Lifeboat   read-only here; reclamation is owner-led THROUGH Orion
 *   Octavius   backup and owner-confirmed restore through an independent host job
 *   Doormat    read-only here; a domain move is a conversation, not a form
 *   Skyfall    the owner's own launch rail — the one pane that CONFIGURES
 *   House Party  owner voice only
 *
 * The read-only ones are not an omission. Each has a gate in its skill that
 * requires the owner in the conversation, and a button here would be a second
 * path around that gate — the thing CLAUDE.md forbids for House Party and for
 * the same reason. What a panel is genuinely better at than a chat message is
 * showing STATE you want to look at while doing something else: a disk figure, a
 * backup age, the console checklist you are working through. That is what these
 * sections carry.
 *
 * TWO POLLING RATES, ON PURPOSE. Lockdown and House Party are process flags that
 * can move from chat or the phone, and reading them is free — every 5s. Lifeboat
 * costs an SSH round trip to the host and Octavius costs a Google API call;
 * neither answer changes in five seconds, so they are fetched once on mount and
 * after an action. Polling those at 5s for as long as a settings window is open
 * would be a real cost for no information.
 *
 * Every panel here reports the flag AND what the machine actually shows, and
 * says so when the two disagree. That is the whole reason these are panels and
 * not switches.
 */
export default function ProtocolsTab({ config, onEngageLockdown }: {
  config: AppConfig
  /** Opens the Lockdown authorization modal — owned by Layout, which renders it
   *  above the settings window. */
  onEngageLockdown: () => void
}) {
  const t = useT()
  const [party, setParty] = useState(false)
  const [lock, setLock] = useState<LockdownState | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<string | null>(null)

  // The expensive half — see the polling note above.
  const [boat, setBoat] = useState<LifeboatState | null>(null)
  const [door, setDoor] = useState<DoormatState | null>(null)
  const [arc, setArc] = useState<OctaviusState | null>(null)
  const [hostLoaded, setHostLoaded] = useState(false)
  const [backing, setBacking] = useState(false)
  const [archives, setArchives] = useState<BackupEntry[]>([])
  const [selected, setSelected] = useState('')
  const [restore, setRestore] = useState<OctaviusRestoreState | null>(null)
  const [confirmRestore, setConfirmRestore] = useState(false)
  const [restoreBusy, setRestoreBusy] = useState(false)
  const [archiveError, setArchiveError] = useState(false)
  const restoring = restoreBusy || (!!restore && !['idle', 'complete', 'failed'].includes(restore.phase))

  const refresh = useCallback(async () => {
    try {
      const [p, l] = await Promise.all([getHouseParty(config), getLockdown(config)])
      setParty(p)
      setLock(l)
    } finally {
      // Always clear — an unreachable backend must not skeleton this forever.
      setLoaded(true)
    }
  }, [config])

  const refreshHost = useCallback(async () => {
    try {
      const [b, d, a] = await Promise.all([
        getLifeboat(config), getDoormat(config), getOctavius(config),
      ])
      setBoat(b); setDoor(d); setArc(a)
      if (a.reachable && a.enabled) {
        try {
          const found = await getOctaviusBackups(config)
          setArchives(found)
          setSelected(id => found.some(f => f.id === id) ? id : found[0]?.id || '')
          setArchiveError(false)
        } catch { setArchiveError(true); setArchives([]); setSelected('') }
      }
    } finally {
      setHostLoaded(true)
    }
  }, [config])

  useEffect(() => {
    refresh()
    // The flag can move from chat or the phone, so this pane cannot assume it is
    // the only thing changing it.
    const t = setInterval(refresh, 5000)
    return () => clearInterval(t)
  }, [refresh])

  useEffect(() => { refreshHost() }, [refreshHost])

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout>
    const poll = async () => {
      const state = await getOctaviusRestore(config, restore?.job_id)
      if (cancelled) return
      if (state) setRestore(state)
      timer = setTimeout(poll, 3000)
    }
    poll()
    return () => { cancelled = true; clearTimeout(timer) }
  }, [config, restore?.job_id])

  const restoreNow = async () => {
    if (restoring || backing || !selected) return
    setRestoreBusy(true); setConfirmRestore(false)
    try { setRestore(await restoreOctavius(config, selected)) }
    finally { setRestoreBusy(false) }
  }

  const standDown = async () => {
    setBusy(true); setNote(null)
    const res = await standDownLockdown(config)
    setNote(res.ok ? (res.report || t.protocolsTab.containmentStoodDown) : (res.error || t.protocolsTab.standDownFailed))
    await refresh()
    setBusy(false)
  }

  const backUpNow = async () => {
    setBacking(true); setNote(null)
    const res = await runOctaviusBackup(config)
    setNote(
      res.ok
        ? t.protocolsTab.backupDone(res.name || '')
        // The stage is carried through because they are not interchangeable: an
        // integrity failure is a statement about the LIVE database.
        : t.protocolsTab.backupFailed(res.stage || '?', res.error || ''),
    )
    await refreshHost()
    setBacking(false)
  }

  const engaged = !!lock?.engaged
  const ruleList = Object.entries(lock?.rules || {})
  // The flag says contained but the rules are not all in place (or vice versa).
  // Worth surfacing loudly: it is the difference between believing you are
  // sealed and being sealed.
  const drift = !!lock && lock.enabled && ruleList.length > 0
    && ruleList.some(([, on]) => on !== engaged)
  // Whether anything is ACTUALLY sealed, regardless of what the flag believes.
  // This — not `engaged` — is what decides whether standing down is offered.
  const sealed = ruleList.some(([, on]) => on)

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      <SettingsSection title={t.protocolsTab.lockdownTitle} first />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.lockdownDesc}
      </div>

      {!loaded ? (
        <Loading />
      ) : (
        <SettingsRow
          title={
            !lock?.reachable ? t.protocolsTab.backendUnreachable
              : engaged ? t.protocolsTab.containmentActive
                : t.protocolsTab.containmentInactive
          }
          desc={
            !lock?.reachable
              ? t.protocolsTab.backendUnreachableHint
              : !lock.enabled
                ? (lock.report || t.protocolsTab.lockdownDisabled)
                : engaged
                  ? `${t.protocolsTab.portsSealed}${lock.until ? ` ${t.protocolsTab.liftsItself(lock.until)}` : ''}`
                  : t.protocolsTab.acceptingNormally
          }
        >
          {/* Offered whenever the flag says contained OR a rule is actually in
              place. Gating this on the flag alone hid the escape hatch in the one
              state that most needs it: engage() applies the firewall rules BEFORE
              it persists the flag (deliberately — see lockdown.py), so a request
              that dies in between leaves the ports sealed with the flag still
              reading off. The panel would then correctly report "firewall does not
              match the flag" while showing only an Engage button. disengage() is
              ungated and removes rules unconditionally, so this is always safe. */}
          {engaged || sealed ? (
            <PillBtn tone="danger" onClick={standDown} title={t.protocolsTab.removeRulesTitle}>
              {busy ? t.protocolsTab.standingDown : t.protocolsTab.standDown}
            </PillBtn>
          ) : (
            <PillBtn
              tone="danger"
              onClick={lock?.enabled ? onEngageLockdown : undefined}
              title={lock?.enabled ? t.protocolsTab.requiresPassphrase : t.protocolsTab.notEnabled}
            >
              {t.protocolsTab.engageLockdown}
            </PillBtn>
          )}
        </SettingsRow>
      )}

      {/* What the firewall actually shows, not just what the flag claims. */}
      {ruleList.length > 0 && (
        <Readout title={drift ? t.protocolsTab.firewallMismatch : t.protocolsTab.firewallRules} alarm={drift}>
          {ruleList.map(([label, on]) => (
            <Line key={label} left={label} right={on ? t.protocolsTab.sealed : t.protocolsTab.open}
                  tone={on ? 'alarm' : 'faint'} />
          ))}
        </Readout>
      )}

      {/* ── LIFEBOAT ─────────────────────────────────────────────────────── */}
      <SettingsSection title={t.protocolsTab.lifeboatTitle} />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.lifeboatDesc}
      </div>

      {!hostLoaded ? <Loading /> : (
        <>
          <SettingsRow
            title={
              !boat?.reachable ? t.protocolsTab.backendUnreachable
                : boat.status === 'disabled' ? t.protocolsTab.notEnabled
                  : boat.status === 'error' ? t.protocolsTab.hostUnreadable
                    : t.protocolsTab.lifeboatLevel(boat.level)
            }
            /* Three different failures, three different answers. Reporting an
               unreachable backend as "disabled on this deployment" sends the
               owner to change a setting that was never the problem. */
            desc={
              !boat?.reachable ? t.protocolsTab.backendUnreachableHint
                : boat.status === 'disabled' ? t.protocolsTab.lifeboatDisabledHint
                  : boat.status === 'error'
                    ? (boat.detail || t.protocolsTab.hostUnreadableHint)
                    : (boat.summary || t.protocolsTab.hostHealthy)
            }
          >
            <span style={{ fontSize: '0.845rem', color: 'var(--hb-text-faint)' }}>
              {t.protocolsTab.throughOrion}
            </span>
          </SettingsRow>

          {boat?.status === 'ok' && (
            <Readout
              title={boat.pressed.length ? t.protocolsTab.underPressure : t.protocolsTab.hostResources}
              alarm={boat.level === 'critical'}
            >
              <Line left="disk" right={`${boat.readings.disk_pct ?? '?'}%  ·  ${boat.readings.disk_free_gb ?? '?'} GB free`}
                    tone={levelTone(boat.by_resource.disk)} />
              <Line left="inodes" right={`${boat.readings.inode_pct ?? '?'}%`}
                    tone={levelTone(boat.by_resource.inodes)} />
              <Line left="memory" right={`${boat.readings.mem_pct ?? '?'}%  ·  ${boat.readings.mem_available_gb ?? '?'} GB free`}
                    tone={levelTone(boat.by_resource.memory)} />
              <Line left="docker reclaimable" right={boat.readings.docker_reclaimable_gb == null ? '—' : `${boat.readings.docker_reclaimable_gb} GB`} tone="faint" />
            </Readout>
          )}
        </>
      )}

      {/* ── OCTAVIUS ─────────────────────────────────────────────────────── */}
      <SettingsSection title={t.protocolsTab.octaviusTitle} />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.octaviusDesc}
      </div>

      {!hostLoaded ? <Loading /> : (
        <SettingsRow
          title={
            !arc?.reachable ? t.protocolsTab.backendUnreachable
              : !arc.enabled ? t.protocolsTab.notEnabled
                : arc.count === 0 ? t.protocolsTab.noBackups
                  : arc.stale ? t.protocolsTab.backupsStale
                    : t.protocolsTab.backupsHealthy
          }
          desc={
            !arc?.reachable ? t.protocolsTab.backendUnreachableHint
              : !arc.enabled ? t.protocolsTab.octaviusDisabledHint
                : arc.latest
                  ? t.protocolsTab.backupLatest(
                    arc.latest.name, arc.latest.mb, arc.age_hours, arc.count)
                  : (arc.detail || t.protocolsTab.nothingToRestoreFrom)
          }
        >
          {arc?.reachable && arc.enabled ? (
            <PillBtn
              tone={arc.stale ? 'danger' : 'neutral'}
              onClick={backUpNow}
              disabled={backing || restoring}
              title={t.protocolsTab.backupNowTitle}
            >
              {backing ? t.protocolsTab.backingUp : t.protocolsTab.backupNow}
            </PillBtn>
          ) : (
            <span style={{ fontSize: '0.845rem', color: 'var(--hb-text-faint)' }}>
              {t.protocolsTab.notEnabled}
            </span>
          )}
        </SettingsRow>
      )}

      {((arc?.reachable && arc.enabled) || (restore && restore.phase !== 'idle')) && (
        <Readout title={t.protocolsTab.restoreBackup}>
          <div style={{ fontSize: '0.8125rem', lineHeight: 1.6 }}>{t.protocolsTab.restoreHint}</div>
          {archiveError && <div>{t.protocolsTab.restoreListFailed}</div>}
          <FormSelect aria-label={t.protocolsTab.restoreBackup} value={selected}
            disabled={restoring || backing || confirmRestore || archives.length === 0}
            onValueChange={value => setSelected(value)}
            style={{ width: '100%', padding: 8, color: 'var(--hb-text)', background: 'var(--bg-primary)' }}>
            {archives.map(f => <option key={f.id} value={f.id}>{f.name} · {f.mb} MB · {f.created}</option>)}
          </FormSelect>
          {confirmRestore ? (
            <>
              <div style={{ color: tones.dangerText, lineHeight: 1.6 }}>
                {t.protocolsTab.restoreConfirm(archives.find(f => f.id === selected)?.name || selected)}
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <PillBtn tone="danger" onClick={restoreNow} disabled={restoring || backing}>
                  {t.protocolsTab.restoreConfirmButton}
                </PillBtn>
                <PillBtn onClick={() => setConfirmRestore(false)}>{t.protocolsTab.restoreCancel}</PillBtn>
              </div>
            </>
          ) : (
            <PillBtn tone="danger" onClick={() => setConfirmRestore(true)}
              disabled={!selected || restoring || backing}>
              {restoring ? t.protocolsTab.restoring : t.protocolsTab.restoreBackup}
            </PillBtn>
          )}
          {restore && restore.phase !== 'idle' && <div role="status" style={{ whiteSpace: 'pre-wrap', lineHeight: 1.6 }}>
            {restore.phase === 'complete' ? t.protocolsTab.restoreDone
              : restore.phase === 'failed' || restore.phase === 'recovery_required'
                ? t.protocolsTab.restoreFailed(restore.error || '', !!restore.rolled_back)
                : t.protocolsTab.restoring}
            {restore.error && !['failed', 'recovery_required'].includes(restore.phase) && <div>{restore.error}</div>}
            {restore.rollback_path && <div>{t.protocolsTab.restorePreserved}: {restore.rollback_path}</div>}
          </div>}
        </Readout>
      )}

      {/* ── DOORMAT ──────────────────────────────────────────────────────── */}
      <SettingsSection title={t.protocolsTab.doormatTitle} />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.doormatDesc}
      </div>

      {!hostLoaded ? <Loading /> : (
        <>
          <SettingsRow
            title={
              !door?.reachable ? t.protocolsTab.backendUnreachable
                : !door.enabled ? t.protocolsTab.notEnabled
                  : door.phase === 'staged' ? t.protocolsTab.movePreparing
                    : door.phase === 'cutover' ? t.protocolsTab.moveCutOver
                      : t.protocolsTab.noMoveInProgress
            }
            desc={
              !door?.reachable ? t.protocolsTab.backendUnreachableHint
                : !door.enabled ? t.protocolsTab.doormatDisabledHint
                  : door.phase
                    ? t.protocolsTab.movingFromTo(door.previous || door.current_domain, door.target)
                    : t.protocolsTab.servingDomain(door.current_domain || '—')
            }
          >
            <span style={{ fontSize: '0.845rem', color: 'var(--hb-text-faint)' }}>
              {t.protocolsTab.throughOrion}
            </span>
          </SettingsRow>

          {/* Whether the domain still reaches THIS server and how long it is
              registered for. Built from the structured fields, not the server's
              English reasons, so it reads in the interface language. */}
          {door?.reachable && door.enabled && door.current_domain && (
            <Readout title={t.protocolsTab.domainHealth} alarm={door.level === 'critical'}>
              <Line left={t.protocolsTab.doormatLevelLabel}
                right={t.protocolsTab.doormatLevel(door.level)} tone={levelTone(door.level)} />
              <Line left={door.current_domain}
                right={door.current_probe?.serving ? t.protocolsTab.reachesThisServer
                  : t.protocolsTab.doesNotReach(door.current_probe?.addresses.join(', ') || '')}
                tone={door.current_probe?.serving ? 'faint' : 'alarm'} />
              {door.registration?.known ? (
                <>
                  <Line left={t.protocolsTab.registeredUntil(door.registration.domain)}
                    right={door.registration.days_left === null ? '—'
                      : t.protocolsTab.expiresIn(door.registration.expires_at.slice(0, 10), door.registration.days_left)}
                    tone={door.registration.days_left !== null && door.registration.days_left < 0 ? 'alarm'
                      : door.registration.days_left !== null && door.registration.days_left < 30 ? 'warn' : 'faint'} />
                  {door.registration.status.length > 0 && (
                    <Line left={t.protocolsTab.registryStatus} right={door.registration.status.join(', ')} tone="faint" />
                  )}
                </>
              ) : (
                <Line left={t.protocolsTab.registeredUntil(door.current_domain)}
                  right={t.protocolsTab.registrationUnknown} tone="faint" />
              )}
            </Readout>
          )}

          {/* The Spare Key: the free sslip.io name that keeps the server and
              Telegram reachable while the real domain is lost. The address is
              selectable because the owner pastes it into every client. */}
          {door?.spare_key && (
            <Readout title={t.protocolsTab.spareKeyTitle} alarm={!door.spare_key.serving}>
              <div style={{ fontSize: '0.72rem', color: 'var(--hb-text-dim)', lineHeight: 1.6 }}>
                {t.protocolsTab.spareKeyHint}
              </div>
              <div style={{ fontSize: '0.72rem', color: 'var(--hb-cyan-bright)', wordBreak: 'break-all', userSelect: 'text' }}>
                https://{door.spare_key.host}
              </div>
              <Line left={t.protocolsTab.spareKeyServing}
                right={door.spare_key.serving ? t.protocolsTab.reachesThisServer : t.protocolsTab.notYet}
                tone={door.spare_key.serving ? 'faint' : 'alarm'} />
              <Line left={t.protocolsTab.spareKeyTelegram}
                right={door.spare_key.active ? t.protocolsTab.onSpareKey : t.protocolsTab.notMoved} tone="faint" />
            </Readout>
          )}

          {/* Peers that move with the domain (Hisar, n8n, …), while a move is staged. */}
          {door?.phase && door.peers.length > 0 && (
            <Readout title={t.protocolsTab.peerSites}>
              {door.peers.map(peer => (
                <Line key={peer.host} left={peer.host}
                  right={peer.serving ? t.protocolsTab.answers : t.protocolsTab.notYet}
                  tone={peer.serving ? 'faint' : 'warn'} />
              ))}
            </Readout>
          )}

          {/* Where each Telegram bot delivers, while anything is moving. */}
          {door?.telegram && door.telegram.length > 0 && (
            <Readout title={t.protocolsTab.telegramWebhooks}
              alarm={door.telegram.some(hook => !hook.ok || !!hook.last_error)}>
              {door.telegram.map(hook => (
                <Line key={hook.agent} left={hook.agent}
                  right={!hook.ok ? t.protocolsTab.telegramUnreachable
                    : hook.last_error ? `${hook.host} · ${hook.last_error}` : hook.host || '—'}
                  tone={!hook.ok || hook.last_error ? 'alarm' : 'faint'} />
              ))}
            </Readout>
          )}

          {/* The restart Orion was supposed to run after cutover. Loud, because
              until it happens every redirect URI still names the old domain. */}
          {door?.restart_pending && (
            <Readout title={t.protocolsTab.restartOutstanding} alarm>
              <div style={{ fontSize: '0.72rem', color: 'var(--hb-text-dim)', lineHeight: 1.6 }}>
                {t.protocolsTab.restartOutstandingHint}
              </div>
            </Readout>
          )}

          {/* The reason this section is worth a panel at all: the console steps
              are something you sit and work through, not something to ask an
              agent to re-print each time you finish one. */}
          {door?.phase === 'staged' && door.checklist.length > 0 && (
            <Readout title={t.protocolsTab.consoleChecklist}>
              <div style={{ fontSize: '0.72rem', color: 'var(--hb-text-dim)', lineHeight: 1.6, marginBottom: 4 }}>
                {t.protocolsTab.addDoNotReplace}
              </div>
              {door.checklist.map((step, i) => (
                <div key={`${step.provider}-${i}`} style={{ marginTop: 8 }}>
                  <div style={{ fontSize: '0.72rem', color: 'var(--hb-text)' }}>
                    {i + 1}. {step.provider}
                  </div>
                  <div style={{ fontSize: '0.68rem', color: 'var(--hb-text-faint)' }}>{step.where}</div>
                  <div style={{
                    fontSize: '0.68rem', color: 'var(--hb-cyan-bright)',
                    wordBreak: 'break-all', userSelect: 'text',
                  }}>
                    {step.field}: {step.value}
                  </div>
                </div>
              ))}
            </Readout>
          )}
        </>
      )}

      {/* ── SKYFALL ──────────────────────────────────────────────────────── */}
      <SettingsSection title={t.protocolsTab.skyfallTitle} />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.skyfallDesc}
      </div>
      {/* The only protocol pane that writes rather than reads, and deliberately:
          a project is a URL, a body and a credential, and no agent has a tool
          that can create one. The countdown means something because the owner
          wrote what is behind it. */}
      <SkyfallProjects config={config} />

      {note && (
        <div style={{
          padding: '10px 14px', background: white(0.03),
          border: `1px solid ${white(0.07)}`,
          fontFamily: 'var(--font-mono)', fontSize: '0.68rem', lineHeight: 1.6,
          color: 'var(--hb-text-dim)', whiteSpace: 'pre-wrap',
        }}>
          {note}
        </div>
      )}

      <SettingsSection title={t.protocolsTab.housePartyTitle} />
      <div style={{ fontSize: '0.8125rem', color: 'var(--hb-text-faint)', lineHeight: 1.6, marginTop: -8 }}>
        {t.protocolsTab.housePartyDesc}
      </div>

      {!loaded ? (
        <Loading />
      ) : (
        <SettingsRow
          title={party ? t.protocolsTab.protocolEngaged : t.protocolsTab.protocolOffline}
          desc={party ? t.protocolsTab.rosterMobilized : t.protocolsTab.sayToRequest}
        >
          {party ? (
            <PillBtn
              tone="danger"
              onClick={async () => { setParty(await setHouseParty(config, false)) }}
              title={t.protocolsTab.endHouseParty}
            >
              {t.protocolsTab.standDown}
            </PillBtn>
          ) : (
            <span style={{ fontSize: '0.845rem', color: 'var(--hb-text-faint)' }}>{t.protocolsTab.ownerVoiceOnly}</span>
          )}
        </SettingsRow>
      )}
    </div>
  )
}

/* ── The shapes these five sections share ─────────────────────────────────── */

type Tone = 'alarm' | 'warn' | 'faint'

/** healthy → faint, watch → amber, critical → the same red the firewall uses. */
function levelTone(level?: string): Tone {
  return level === 'critical' ? 'alarm' : level === 'watch' ? 'warn' : 'faint'
}

const TONE_COLOR: Record<Tone, string> = {
  alarm: tones.dangerText, warn: tones.amberWatch, faint: 'var(--hb-text-faint)',
}

function Loading() {
  return (
    <div className="hb-tile" style={{
      padding: '16px 18px', background: white(0.03),
      border: `1px solid ${white(0.07)}`,
    }}>
      <SkeletonText lines={2} lastWidth="60%" />
    </div>
  )
}

/** A mono readout of what the machine actually reports, under a small caption.
 *  `alarm` reddens the whole block — used when the numbers are the bad news, not
 *  merely the detail. */
function Readout({ title, alarm, children }: {
  title: string; alarm?: boolean; children: React.ReactNode
}) {
  return (
    <div style={{
      display: 'flex', flexDirection: 'column', gap: 6,
      padding: '12px 16px',
      background: alarm ? fade(tones.alarm, 0.08) : white(0.03),
      border: `1px solid ${alarm ? fade(tones.alarm, 0.35) : white(0.07)}`,
      fontFamily: 'var(--font-mono)',
    }}>
      <div style={{
        fontSize: '0.6rem', letterSpacing: '0.18em', textTransform: 'uppercase',
        color: alarm ? tones.dangerText : 'var(--hb-text-faint)',
      }}>
        {title}
      </div>
      {children}
    </div>
  )
}

function Line({ left, right, tone }: { left: string; right: string; tone: Tone }) {
  return (
    <div style={{
      display: 'flex', justifyContent: 'space-between', gap: 12,
      fontSize: '0.68rem', color: 'var(--hb-text-dim)',
    }}>
      <span>{left}</span>
      <span style={{ color: TONE_COLOR[tone] }}>{right}</span>
    </div>
  )
}
