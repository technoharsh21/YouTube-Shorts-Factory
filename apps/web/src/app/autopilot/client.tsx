'use client';

import { useCallback, useEffect, useState } from 'react';
import { Badge, Card, EmptyState, PageHeader, ProgressBar, Stat } from '@/components/ui';
import { api, useApi } from '@/lib/api';

/* ── Shapes ─────────────────────────────────────────────────────────────── */

type EpisodeScanItem = {
  filename: string;
  filepath: string;
  file_size_bytes: number;
  duration_s?: number | null;
  status: string;
  shorts_count?: number;
  already_processed?: boolean;
  existing_shorts_types?: string[];
  existing_shorts_count?: number;
  error?: string | null;
  detected_subtitles?: Array<{
    id: string;
    codec: string;
    language?: string | null;
    language_label?: string | null;
    title?: string | null;
    extractable?: boolean;
  }>;
  selected_subtitle?: string | null;
  has_subtitles?: boolean;
};

type ScanResponse = {
  folder_path: string;
  is_valid_dir: boolean;
  total_episodes_found: number;
  episodes: EpisodeScanItem[];
  estimated_shorts_total: number;
  estimated_publishing_days: number;
};

type GeneratedShortItem = {
  id: string;
  title: string;
  short_type: string;
  language: string;
  status: string;
  stage?: string;
  error?: string | null;
  source_id?: string;
  source_filename?: string;
  output_path?: string | null;
  has_video?: boolean;
  created_at?: string;
};

type EpisodeStatusItem = {
  source_id?: string;
  filename: string;
  status: string;
  duration_s?: number | null;
  shorts_count?: number;
  completed_count?: number;
};

type AutopilotStatusResponse = {
  run_id?: string;
  project_id?: string;
  folder_path?: string;
  status: string;
  current_step?: string;
  total_episodes?: number;
  episodes_analyzed_count?: number;
  current_episode_index?: number;
  current_episode_name?: string;
  shorts_generated_count?: number;
  shorts_rendering_count?: number;
  shorts_queued_count?: number;
  shorts_completed_count?: number;
  shorts_failed_count?: number;
  shorts_scheduled_count?: number;
  shorts_published_count?: number;
  message?: string;
  counts?: Record<string, number>;
  episodes?: EpisodeStatusItem[];
  shorts?: GeneratedShortItem[];
  is_resumed_from_db?: boolean;
};

type CatchupAction = {
  short_id: string;
  title: string;
  action_type: string;
  upload_id?: string | null;
  message?: string;
};

type DailyCatchupReport = {
  current_local_date: string;
  current_local_time: string;
  timezone: string;
  daily_target: number;
  published_today_count: number;
  awaiting_today_count: number;
  deficit: number;
  remaining_deficit: number;
  actions: CatchupAction[];
};

type CalendarSlot = {
  schedule_id?: string;
  short_id?: string;
  title?: string;
  state?: string;
  time_str: string;
  scheduled_at_utc: string;
  privacy_status?: string;
};

type CalendarDay = {
  date: string;
  day_name: string;
  published_count: number;
  awaiting_count: number;
  slots: CalendarSlot[];
};

export default function AutopilotClient() {
  const [activeTab, setActiveTab] = useState<'setup' | 'monitor' | 'calendar'>('setup');

  // Setup form states
  const [folderPath, setFolderPath] = useState('/home/web-lp-044/Videos');
  const [projectName, setProjectName] = useState('My Anime Series Autopilot');
  const [introSkipS, setIntroSkipS] = useState(90);
  const [outroSkipS, setOutroSkipS] = useState(30);
  const [subtitlePreference, setSubtitlePreference] = useState('english');

  // Short types
  const [enableHindiRecap, setEnableHindiRecap] = useState(true);
  const [enableEnglishRecap, setEnableEnglishRecap] = useState(true);
  const [enableActionClips, setEnableActionClips] = useState(true);
  const [actionClipsCount, setActionClipsCount] = useState(1);
  const [enableComedyClips, setEnableComedyClips] = useState(true);
  const [comedyClipsCount, setComedyClipsCount] = useState(1);
  const [enableDialoguePunchlines, setEnableDialoguePunchlines] = useState(false);
  const [dialoguePunchlinesCount, setDialoguePunchlinesCount] = useState(1);

  // Publishing config
  const [dailyTarget, setDailyTarget] = useState(3);
  const [timezone, setTimezone] = useState('Asia/Kolkata');
  const [playlistId, setPlaylistId] = useState('');
  const [autoPublish, setAutoPublish] = useState(true);

  // Scan state
  const [isScanning, setIsScanning] = useState(false);
  const [scanResult, setScanResult] = useState<ScanResponse | null>(null);
  const [scanError, setScanError] = useState<string | null>(null);

  // Launch state
  const [isLaunching, setIsLaunching] = useState(false);
  const [launchMessage, setLaunchMessage] = useState<string | null>(null);

  // Catchup state
  const [isCatchingUp, setIsCatchingUp] = useState(false);
  const [catchupReport, setCatchupReport] = useState<DailyCatchupReport | null>(null);

  // Live status query
  const { data: statusData, refresh: refreshStatus } = useApi<AutopilotStatusResponse>('/autopilot/status');

  // Calendar query
  const { data: calendarData, refresh: refreshCalendar } = useApi<CalendarDay[]>('/autopilot/calendar?days=14');

  // Auto-refresh status periodically if running or on monitor tab
  useEffect(() => {
    const isRunning =
      statusData?.status === 'running' ||
      (statusData?.shorts_rendering_count || 0) > 0 ||
      (statusData?.shorts_queued_count || 0) > 0;
    const pollInterval = isRunning ? 3000 : activeTab === 'monitor' ? 6000 : 15000;

    const interval = setInterval(() => {
      refreshStatus();
      if (isRunning) refreshCalendar();
    }, pollInterval);
    return () => clearInterval(interval);
  }, [statusData?.status, statusData?.shorts_rendering_count, statusData?.shorts_queued_count, activeTab, refreshStatus, refreshCalendar]);

  const handleScan = async () => {
    if (!folderPath.trim()) return;
    setIsScanning(true);
    setScanError(null);
    try {
      const res = await api<ScanResponse>('/autopilot/scan', {
        method: 'POST',
        json: {
          folder_path: folderPath.trim(),
          intro_skip_s: introSkipS,
          outro_skip_s: outroSkipS,
          short_types: {
            enable_hindi_recap: enableHindiRecap,
            enable_english_recap: enableEnglishRecap,
            enable_action_clips: enableActionClips,
            action_clips_count: actionClipsCount,
            enable_comedy_clips: enableComedyClips,
            comedy_clips_count: comedyClipsCount,
            enable_dialogue_punchlines: enableDialoguePunchlines,
            dialogue_punchlines_count: dialoguePunchlinesCount,
          },
          subtitle_preference: subtitlePreference,
          daily_target: dailyTarget,
          timezone,
        },
      });
      setScanResult(res);
      if (!res.is_valid_dir || res.total_episodes_found === 0) {
        setScanError(`No video files (.mp4, .mkv, .mov, etc.) discovered in ${folderPath}`);
      }
    } catch (err: any) {
      setScanError(err.message || 'Failed to scan folder');
    } finally {
      setIsScanning(false);
    }
  };

  const handleStartAutopilot = async () => {
    if (!folderPath.trim()) return;
    setIsLaunching(true);
    setLaunchMessage(null);
    try {
      const res = await api<any>('/autopilot/start', {
        method: 'POST',
        json: {
          folder_path: folderPath.trim(),
          project_name: projectName.trim() || 'Autopilot Series',
          intro_skip_s: introSkipS,
          outro_skip_s: outroSkipS,
          short_types: {
            enable_hindi_recap: enableHindiRecap,
            enable_english_recap: enableEnglishRecap,
            enable_action_clips: enableActionClips,
            action_clips_count: actionClipsCount,
            enable_comedy_clips: enableComedyClips,
            comedy_clips_count: comedyClipsCount,
            enable_dialogue_punchlines: enableDialoguePunchlines,
            dialogue_punchlines_count: dialoguePunchlinesCount,
          },
          subtitle_preference: subtitlePreference,
          daily_target: dailyTarget,
          publish_time_slots: ['09:30', '14:30', '19:30'],
          timezone,
          playlist_id: playlistId.trim() || null,
          auto_publish: autoPublish,
        },
      });
      setLaunchMessage(res.message || 'Autopilot pipeline launched successfully!');
      setActiveTab('monitor');
      refreshStatus();
      refreshCalendar();
    } catch (err: any) {
      setScanError(err.message || 'Failed to start autopilot');
    } finally {
      setIsLaunching(false);
    }
  };

  // Reset state
  const [isResetting, setIsResetting] = useState(false);

  const handleResetAll = async () => {
    if (!confirm('Are you sure you want to reset all Autopilot progress, project data, and start completely fresh?')) {
      return;
    }
    setIsResetting(true);
    try {
      await api<any>('/autopilot/reset?clear_db=true', { method: 'POST' });
      setScanResult(null);
      setScanError(null);
      setLaunchMessage(null);
      setCatchupReport(null);
      setActiveTab('setup');
      refreshStatus();
      refreshCalendar();
      alert('Autopilot progress and data reset successfully. Ready for a new run!');
    } catch (err: any) {
      alert(`Reset failed: ${err.message}`);
    } finally {
      setIsResetting(false);
    }
  };

  const handleRunCatchup = async () => {
    setIsCatchingUp(true);
    try {
      const res = await api<DailyCatchupReport>('/autopilot/catchup', {
        method: 'POST',
        json: {
          daily_target: dailyTarget,
          timezone,
          playlist_id: playlistId.trim() || null,
        },
      });
      setCatchupReport(res);
      refreshStatus();
      refreshCalendar();
    } catch (err: any) {
      alert(`Catch-up check failed: ${err.message}`);
    } finally {
      setIsCatchingUp(false);
    }
  };

  const totalTypesPerEpisode =
    (enableHindiRecap ? 1 : 0) +
    (enableEnglishRecap ? 1 : 0) +
    (enableActionClips ? actionClipsCount : 0) +
    (enableComedyClips ? comedyClipsCount : 0) +
    (enableDialoguePunchlines ? dialoguePunchlinesCount : 0);

  const estimatedTotalShorts = (scanResult?.total_episodes_found || 0) * totalTypesPerEpisode;
  const estimatedDays = estimatedTotalShorts > 0 ? (estimatedTotalShorts / dailyTarget).toFixed(1) : '0';

  return (
    <div style={{ maxWidth: 1200, margin: '0 auto', paddingBottom: 64 }}>
      <PageHeader
        title="⚡ Folder-to-Channel Autopilot"
        subtitle="100% automated episode processing: scan folders, generate multi-format Hindi/English recaps and action clips, and publish 3 Shorts/day on schedule with offline server catch-up."
        actions={
          <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
            <button
              onClick={handleResetAll}
              disabled={isResetting}
              className="btn"
              style={{
                background: 'var(--surface-sunken)',
                border: '1px solid var(--border)',
                color: 'var(--fg-muted)',
                fontWeight: 600,
                display: 'flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              {isResetting ? '⏳ Resetting...' : '🗑️ Reset All Progress'}
            </button>
            <button
              onClick={handleRunCatchup}
              disabled={isCatchingUp}
              className="btn"
              style={{
                background: 'linear-gradient(135deg, #10b981, #059669)',
                color: '#fff',
                border: 'none',
                fontWeight: 600,
                display: 'flex',
                alignItems: 'center',
                gap: 6,
              }}
            >
              {isCatchingUp ? '⏳ Evaluating Quota...' : '⚡ Daily Catch-Up Check'}
            </button>
          </div>
        }
      />

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 8, marginBottom: 20, borderBottom: '1px solid var(--border)', paddingBottom: 8 }}>
        <button
          onClick={() => setActiveTab('setup')}
          className={`btn ${activeTab === 'setup' ? 'primary' : ''}`}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          ⚙️ 1. Setup & Channel Recipe
        </button>
        <button
          onClick={() => setActiveTab('monitor')}
          className={`btn ${activeTab === 'monitor' ? 'primary' : ''}`}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          📊 2. Live Execution Monitor
          {statusData?.status === 'running' && (
            <span style={{ width: 8, height: 8, borderRadius: '50%', background: '#10b981', display: 'inline-block' }} />
          )}
        </button>
        <button
          onClick={() => setActiveTab('calendar')}
          className={`btn ${activeTab === 'calendar' ? 'primary' : ''}`}
          style={{ display: 'flex', alignItems: 'center', gap: 6 }}
        >
          📅 3. Publishing Calendar (3/Day)
        </button>
      </div>

      {/* Daily Catch-Up Result Alert */}
      {catchupReport && (
        <Card>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <h3
              style={{
                margin: 0,
                display: 'flex',
                alignItems: 'center',
                gap: 8,
                color: catchupReport.deficit > 0 ? '#d97706' : '#10b981',
              }}
            >
              {catchupReport.deficit > 0 ? '⚡ Daily Target Evaluation Report (Deficit Detected)' : '✓ Daily Target Evaluation Report (Fulfilled)'}
            </h3>
            <button className="btn" style={{ fontSize: 12, padding: '4px 8px' }} onClick={() => setCatchupReport(null)}>
              ✕ Dismiss
            </button>
          </div>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 12, marginBottom: 12 }}>
            <Stat label="Daily Target" value={`${catchupReport.daily_target} / day`} />
            <Stat label="Published Today" value={catchupReport.published_today_count} tone="ok" />
            <Stat label="Awaiting / Scheduled" value={catchupReport.awaiting_today_count} tone="warn" />
            <Stat
              label="Quota Deficit"
              value={catchupReport.deficit > 0 ? `${catchupReport.deficit} Missing` : 'Fulfilled (0)'}
              tone={catchupReport.deficit > 0 ? 'warn' : 'ok'}
            />
          </div>
          {catchupReport.actions.length > 0 ? (
            <div style={{ background: 'var(--surface-sunken)', padding: 12, borderRadius: 6, fontSize: 13 }}>
              <strong>Catch-up Actions Triggered:</strong>
              <ul style={{ margin: '6px 0 0 16px', padding: 0 }}>
                {catchupReport.actions.map((act, i) => (
                  <li key={i} style={{ marginBottom: 4 }}>
                    <Badge status={act.action_type === 'upload_enqueued' ? 'ok' : 'warn'} label={act.action_type} />{' '}
                    <strong>{act.title}</strong> — {act.message}
                  </li>
                ))}
              </ul>
            </div>
          ) : catchupReport.deficit > 0 ? (
            <div style={{ padding: 12, background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 6, fontSize: 13, color: '#92400e' }}>
              <strong>⚠️ Today&apos;s quota deficit is {catchupReport.deficit} Shorts</strong>, but no rendered Shorts are ready in the library yet.
              <div style={{ marginTop: 4 }}>
                👉 Enter your episodes folder below in <strong>Step 1</strong> and click <strong>&quot;🚀 Launch Autopilot&quot;</strong> to start generating and uploading Shorts automatically!
              </div>
            </div>
          ) : (
            <div style={{ fontSize: 13, color: 'var(--fg-muted)' }}>
              ✓ Today&apos;s daily upload quota is already satisfied or scheduled in YouTube&apos;s cloud. No immediate offline catch-up uploads needed.
            </div>
          )}
        </Card>
      )}

      {/* TAB 1: SETUP & CHANNEL RECIPE */}
      {activeTab === 'setup' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          {/* Step 1: Folder Selection */}
          <Card title="📁 Step 1: Select Episodes Directory">
            <p style={{ color: 'var(--fg-muted)', fontSize: 14, marginTop: 0 }}>
              Point to any folder containing full episode video files (e.g. anime, cartoon seasons, long videos). Files will be discovered and sorted naturally (Ep 1, Ep 2, Ep 10).
            </p>
            <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginTop: 12 }}>
              <input
                type="text"
                value={folderPath}
                onChange={(e) => setFolderPath(e.target.value)}
                placeholder="/path/to/episodes/folder"
                className="input"
                style={{ flex: 1, fontFamily: 'monospace' }}
              />
              <button
                onClick={handleScan}
                disabled={isScanning || !folderPath.trim()}
                className="btn primary"
                style={{ whiteSpace: 'nowrap', display: 'flex', alignItems: 'center', gap: 6 }}
              >
                {isScanning ? '🔍 Scanning Folder...' : '🔍 Scan Folder'}
              </button>
            </div>

            {scanError && (
              <div style={{ marginTop: 12, padding: 10, background: '#fef2f2', border: '1px solid #fecaca', color: '#991b1b', borderRadius: 6, fontSize: 13 }}>
                ⚠️ {scanError}
              </div>
            )}

            {/* Subtitle / Transcript Configuration */}
            <div style={{ marginTop: 16, padding: 14, background: 'var(--surface-sunken)', borderRadius: 8, border: '1px solid var(--border)' }}>
              <div style={{ marginBottom: 8 }}>
                <div style={{ fontWeight: 600, fontSize: 13, display: 'flex', alignItems: 'center', gap: 6 }}>
                  💬 Transcript Source & Subtitle Preference (Use Subtitles Instead of Whisper Voice ASR)
                </div>
                <div style={{ fontSize: 12, color: 'var(--fg-muted)', marginTop: 2 }}>
                  When video files contain embedded or sidecar subtitle tracks, using them provides instant timed text, 100% accurate transcripts, and avoids slow Whisper audio processing.
                </div>
              </div>
              <div style={{ display: 'flex', gap: 12, alignItems: 'center', marginTop: 10 }}>
                <select
                  value={subtitlePreference}
                  onChange={(e) => {
                    setSubtitlePreference(e.target.value);
                  }}
                  className="input"
                  style={{ flex: 1, fontWeight: 500 }}
                >
                  <option value="english">⭐ Prefer English Subtitles (Embedded / Sidecar - Instant & Fast)</option>
                  <option value="hindi">Prefer Hindi Subtitles (Embedded / Sidecar - Instant & Fast)</option>
                  <option value="first_available">Use First Available Subtitle Track (Instant & Fast)</option>
                  <option value="whisper_asr">Always Run Faster-Whisper ASR (Audio Speech-to-Text)</option>
                </select>
                <button
                  onClick={handleScan}
                  disabled={isScanning || !folderPath.trim()}
                  className="btn"
                  style={{ fontSize: 12, whiteSpace: 'nowrap' }}
                >
                  🔄 Re-probe Subtitles
                </button>
              </div>
            </div>

            {scanResult && scanResult.is_valid_dir && (
              <div style={{ marginTop: 16 }}>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 12, marginBottom: 16 }}>
                  <Stat label="Episodes Discovered" value={`${scanResult.total_episodes_found} Files`} tone="ok" />
                  <Stat label="Estimated Total Shorts" value={`${estimatedTotalShorts} Shorts`} tone="warn" />
                  <Stat label="Content Duration" value={`${estimatedDays} Days of Content`} />
                </div>

                <div style={{ maxHeight: 260, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 6 }}>
                  <table className="table" style={{ width: '100%', fontSize: 13 }}>
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Episode Filename</th>
                        <th>File Size</th>
                        <th>Duration</th>
                        <th>Detected Subtitles</th>
                        <th>Transcript Path</th>
                        <th>Status</th>
                      </tr>
                    </thead>
                    <tbody>
                      {scanResult.episodes.map((ep, i) => (
                        <tr key={i}>
                          <td>{i + 1}</td>
                          <td style={{ fontWeight: 600 }}>{ep.filename}</td>
                          <td>{(ep.file_size_bytes / (1024 * 1024)).toFixed(1)} MB</td>
                          <td>{ep.duration_s ? `${(ep.duration_s / 60).toFixed(1)} mins` : 'Pending probe'}</td>
                          <td>
                            {ep.detected_subtitles && ep.detected_subtitles.length > 0 ? (
                              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                                {ep.detected_subtitles.map((sub, sIdx) => (
                                  <span
                                    key={sIdx}
                                    style={{
                                      fontSize: 11,
                                      padding: '2px 6px',
                                      borderRadius: 4,
                                      background: '#dbeafe',
                                      color: '#1e40af',
                                      border: '1px solid #bfdbfe',
                                    }}
                                  >
                                    {sub.language_label || sub.language || 'Sub'} ({sub.codec})
                                  </span>
                                ))}
                              </div>
                            ) : (
                              <span style={{ fontSize: 11, color: 'var(--fg-muted)' }}>None embedded</span>
                            )}
                          </td>
                          <td>
                            {ep.selected_subtitle && ep.selected_subtitle.includes('Whisper') ? (
                              <span style={{ fontSize: 11, padding: '2px 6px', background: '#fef3c7', color: '#92400e', borderRadius: 4 }}>
                                🎙️ Whisper ASR
                              </span>
                            ) : (
                              <span style={{ fontSize: 11, padding: '2px 6px', background: '#ecfdf5', color: '#065f46', borderRadius: 4, fontWeight: 600 }}>
                                ⚡ {ep.selected_subtitle || 'Fast Subtitle'}
                              </span>
                            )}
                          </td>
                          <td>
                            {ep.already_processed ? (
                              <span style={{ fontSize: 11, padding: '3px 8px', borderRadius: 4, background: '#ecfdf5', color: '#065f46', fontWeight: 600, border: '1px solid #a7f3d0' }}>
                                ✓ {ep.existing_shorts_count} Shorts in DB
                              </span>
                            ) : ep.status === 'validated' || ep.status === 'completed' ? (
                              <Badge status="ok" label={ep.status} />
                            ) : (
                              <Badge status="ok" label="New Episode" />
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>

          {/* Step 2: Recipe Selection */}
          <Card title="🎬 Step 2: Choose Channel Shorts Recipe">
            <p style={{ color: 'var(--fg-muted)', fontSize: 14, marginTop: 0 }}>
              Select which multi-format Short types to generate automatically from every episode.
            </p>

            {/* Intro/Outro Skip */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16, marginBottom: 20, background: 'var(--surface-sunken)', padding: 14, borderRadius: 8 }}>
              <div>
                <label style={{ display: 'block', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                  ✂️ Skip Intro Theme Song (seconds)
                </label>
                <input
                  type="number"
                  value={introSkipS}
                  onChange={(e) => setIntroSkipS(Number(e.target.value))}
                  className="input"
                  min={0}
                  max={300}
                />
                <span style={{ fontSize: 12, color: 'var(--fg-muted)' }}>Default 90s skips typical anime/cartoon opening themes.</span>
              </div>
              <div>
                <label style={{ display: 'block', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                  ✂️ Skip Outro / Ending Credits (seconds)
                </label>
                <input
                  type="number"
                  value={outroSkipS}
                  onChange={(e) => setOutroSkipS(Number(e.target.value))}
                  className="input"
                  min={0}
                  max={300}
                />
                <span style={{ fontSize: 12, color: 'var(--fg-muted)' }}>Default 30s skips ending song and rolling credits.</span>
              </div>
            </div>

            {/* Short Type Checkboxes */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {/* Hindi Story Recap */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, border: '1px solid var(--border)', borderRadius: 8 }}>
                <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={enableHindiRecap}
                    onChange={(e) => setEnableHindiRecap(e.target.checked)}
                    id="hi_recap"
                    style={{ width: 18, height: 18 }}
                  />
                  <label htmlFor="hi_recap" style={{ cursor: 'pointer' }}>
                    <div style={{ fontWeight: 600 }}>🇮🇳 Narrated Hindi Story Recap (75s)</div>
                    <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                      High-retention story explanation in Hindi using Pratham voice, Devanagari bottom karaoke captions, 1.25x pacing, and broadcast loudness mastering.
                    </div>
                  </label>
                </div>
                <Badge status="ok" label="1 per ep" />
              </div>

              {/* English Story Recap */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, border: '1px solid var(--border)', borderRadius: 8 }}>
                <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={enableEnglishRecap}
                    onChange={(e) => setEnableEnglishRecap(e.target.checked)}
                    id="en_recap"
                    style={{ width: 18, height: 18 }}
                  />
                  <label htmlFor="en_recap" style={{ cursor: 'pointer' }}>
                    <div style={{ fontWeight: 600 }}>🇬🇧 Narrated English Story Recap (75s)</div>
                    <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                      Chronological story explainer in English using Ryan voice, yellow bottom-bar karaoke captions, and centered anime framing.
                    </div>
                  </label>
                </div>
                <Badge status="ok" label="1 per ep" />
              </div>

              {/* Peak Action Clips */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, border: '1px solid var(--border)', borderRadius: 8 }}>
                <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={enableActionClips}
                    onChange={(e) => setEnableActionClips(e.target.checked)}
                    id="act_clips"
                    style={{ width: 18, height: 18 }}
                  />
                  <label htmlFor="act_clips" style={{ cursor: 'pointer' }}>
                    <div style={{ fontWeight: 600 }}>🔥 Real Exciting Action / Climax Clips (Original Audio)</div>
                    <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                      Raw 30–45s peak-action fight, chase, or gadget reveal moments with preserved original Japanese/English/Hindi audio and styled subtitles.
                    </div>
                  </label>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 12 }}>Count:</span>
                  <select
                    value={actionClipsCount}
                    onChange={(e) => setActionClipsCount(Number(e.target.value))}
                    className="input"
                    style={{ width: 70 }}
                    disabled={!enableActionClips}
                  >
                    <option value={1}>1</option>
                    <option value={2}>2</option>
                    <option value={3}>3</option>
                  </select>
                </div>
              </div>

              {/* Comedy Clips */}
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: 12, border: '1px solid var(--border)', borderRadius: 8 }}>
                <div style={{ display: 'flex', gap: 12, alignItems: 'center' }}>
                  <input
                    type="checkbox"
                    checked={enableComedyClips}
                    onChange={(e) => setEnableComedyClips(e.target.checked)}
                    id="com_clips"
                    style={{ width: 18, height: 18 }}
                  />
                  <label htmlFor="com_clips" style={{ cursor: 'pointer' }}>
                    <div style={{ fontWeight: 600 }}>😂 Hilarious Comedy & Gag Moments (Original Audio)</div>
                    <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                      Funniest comedic reactions and slapstick scenes with original character dialogue.
                    </div>
                  </label>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 12 }}>Count:</span>
                  <select
                    value={comedyClipsCount}
                    onChange={(e) => setComedyClipsCount(Number(e.target.value))}
                    className="input"
                    style={{ width: 70 }}
                    disabled={!enableComedyClips}
                  >
                    <option value={1}>1</option>
                    <option value={2}>2</option>
                  </select>
                </div>
              </div>
            </div>
          </Card>

          {/* Step 3: Smart Publishing & Quota Engine */}
          <Card title="🚀 Step 3: Smart Publishing & Offline Recovery (3 Shorts/Day)">
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 16, marginBottom: 16 }}>
              <div>
                <label style={{ display: 'block', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                  Daily Publishing Target
                </label>
                <select
                  value={dailyTarget}
                  onChange={(e) => setDailyTarget(Number(e.target.value))}
                  className="input"
                >
                  <option value={1}>1 Short / Day</option>
                  <option value={2}>2 Shorts / Day</option>
                  <option value={3}>3 Shorts / Day (Recommended)</option>
                  <option value={4}>4 Shorts / Day</option>
                  <option value={5}>5 Shorts / Day</option>
                </select>
              </div>

              <div>
                <label style={{ display: 'block', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                  Channel Timezone
                </label>
                <select
                  value={timezone}
                  onChange={(e) => setTimezone(e.target.value)}
                  className="input"
                >
                  <option value="Asia/Kolkata">Asia/Kolkata (IST - UTC+5:30)</option>
                  <option value="UTC">UTC (Coordinated Universal Time)</option>
                  <option value="America/New_York">America/New_York (EST/EDT)</option>
                  <option value="America/Los_Angeles">America/Los_Angeles (PST/PDT)</option>
                  <option value="Europe/London">Europe/London (GMT/BST)</option>
                </select>
              </div>

              <div>
                <label style={{ display: 'block', fontWeight: 600, fontSize: 13, marginBottom: 4 }}>
                  YouTube Target Playlist ID (Optional)
                </label>
                <input
                  type="text"
                  value={playlistId}
                  onChange={(e) => setPlaylistId(e.target.value)}
                  placeholder="e.g. PLxyz..."
                  className="input"
                />
              </div>
            </div>

            {/* Offline resiliency notice */}
            <div style={{ background: '#ecfdf5', border: '1px solid #a7f3d0', padding: 14, borderRadius: 8, fontSize: 13, color: '#065f46', marginBottom: 20 }}>
              <div style={{ fontWeight: 600, marginBottom: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
                💡 Cloud Scheduling & Offline Server Resiliency Active
              </div>
              <div>
                Uploads are scheduled directly into YouTube's cloud using <code>status.publishAt</code> (09:30 AM, 02:30 PM, 07:30 PM $\pm 15$m jitter). YouTube flips the video public even if your local computer is turned off. If your server is offline all day and turned on at night (e.g. 11:00 PM), the catch-up engine automatically fulfills today's missed quota sequentially!
              </div>
            </div>

            {/* Launch Action */}
            <button
              onClick={handleStartAutopilot}
              disabled={isLaunching || !scanResult?.is_valid_dir || scanResult.total_episodes_found === 0}
              className="btn primary"
              style={{
                width: '100%',
                padding: '14px 20px',
                fontSize: 16,
                fontWeight: 700,
                background: 'linear-gradient(135deg, #6366f1, #4f46e5)',
                boxShadow: '0 4px 12px rgba(99, 102, 241, 0.3)',
              }}
            >
              {isLaunching
                ? '⏳ Initializing Pipeline...'
                : `🚀 Launch Autopilot (${estimatedTotalShorts} Shorts across ${scanResult?.total_episodes_found || 0} Episodes)`}
            </button>
          </Card>
        </div>
      )}

      {/* TAB 2: LIVE MONITOR */}
      {activeTab === 'monitor' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <Card title="📊 Live Autopilot Pipeline Status">
            {launchMessage && (
              <div style={{ marginBottom: 16, padding: 12, background: '#ecfdf5', border: '1px solid #a7f3d0', borderRadius: 6, color: '#065f46', fontSize: 14 }}>
                ✓ {launchMessage}
              </div>
            )}

            {/* Resume from DB alert */}
            {statusData?.is_resumed_from_db && (
              <div
                style={{
                  marginBottom: 16,
                  padding: 12,
                  background: '#f0fdf4',
                  border: '1px solid #bbf7d0',
                  borderRadius: 6,
                  color: '#166534',
                  fontSize: 13,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                }}
              >
                <span style={{ fontSize: 18 }}>💾</span>
                <div>
                  <strong>Database History Restored:</strong> Active autopilot pipeline recovered from SQLite.
                  All generated videos and scheduling history are preserved across server restarts — no need to re-launch!
                </div>
              </div>
            )}

            {/* Comprehensive Pipeline Statistics */}
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(6, 1fr)', gap: 12, marginBottom: 20 }}>
              <Stat label="Pipeline State" value={<Badge status={statusData?.status === 'running' ? 'ok' : statusData?.status === 'completed' ? 'ok' : 'idle'} label={(statusData?.status || 'idle').toUpperCase()} />} />
              <Stat
                label="Episodes"
                value={`${statusData?.episodes_analyzed_count || 0} / ${statusData?.total_episodes || 0}`}
              />
              <Stat
                label="🎬 Rendering"
                value={`${statusData?.shorts_rendering_count || 0} In Process`}
                tone={(statusData?.shorts_rendering_count || 0) > 0 ? 'warn' : undefined}
              />
              <Stat
                label="⏳ Queued"
                value={`${statusData?.shorts_queued_count || 0} Pending`}
              />
              <Stat
                label="✓ Completed"
                value={`${statusData?.shorts_completed_count || 0} Ready`}
                tone="ok"
              />
              <Stat
                label="📅 Scheduled"
                value={`${statusData?.shorts_scheduled_count || 0} on YouTube`}
                tone="warn"
              />
            </div>

            {/* Current Step Live Banner */}
            <div style={{ background: 'var(--surface-sunken)', padding: 16, borderRadius: 8, border: '1px solid var(--border)', marginBottom: 20 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <div style={{ fontWeight: 700, fontSize: 14, display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 16 }}>⚡ Current Pipeline Step:</span>
                  <span style={{ color: 'var(--primary)', fontFamily: 'monospace', fontWeight: 600 }}>
                    {statusData?.current_step || 'Autopilot idle'}
                  </span>
                </div>
                <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                  {statusData?.folder_path && <span>Folder: <code>{statusData.folder_path}</code></span>}
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: 'var(--fg-muted)', marginBottom: 6 }}>
                <span>
                  Episode Analysis: {statusData?.episodes_analyzed_count || 0} of {statusData?.total_episodes || 0} finished
                </span>
                <span>
                  Shorts Produced: {statusData?.shorts_completed_count || 0} of {statusData?.shorts_generated_count || 0} ready
                </span>
              </div>
              <ProgressBar
                fraction={
                  statusData?.shorts_generated_count && statusData.shorts_generated_count > 0
                    ? (statusData.shorts_completed_count || 0) / statusData.shorts_generated_count
                    : statusData?.total_episodes && statusData.total_episodes > 0
                    ? (statusData.episodes_analyzed_count || 0) / statusData.total_episodes
                    : 0
                }
              />
            </div>

            {/* Generated Shorts & Live Render Queue Table */}
            {statusData?.shorts && statusData.shorts.length > 0 && (
              <div style={{ marginTop: 20 }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                  <h4 style={{ margin: 0, fontSize: 15, fontWeight: 700, display: 'flex', alignItems: 'center', gap: 8 }}>
                    🎬 Generated Shorts & Render Queue ({statusData.shorts.length} Shorts in Pipeline)
                  </h4>
                  <div style={{ fontSize: 12, color: 'var(--fg-muted)' }}>
                    Auto-refreshing every 3s
                  </div>
                </div>
                <div style={{ maxHeight: 380, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 8 }}>
                  <table className="table" style={{ width: '100%', fontSize: 13 }}>
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Short Title</th>
                        <th>Source Episode</th>
                        <th>Format / Type</th>
                        <th>Language</th>
                        <th>Render Status / Stage</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statusData.shorts.map((sh, idx) => {
                        const isRendering = ['narrating', 'timing', 'tts', 'composing', 'rendering', 'validating'].includes(sh.status);
                        const isCompleted = sh.status === 'completed';
                        const isPending = sh.status === 'pending';

                        return (
                          <tr key={sh.id} style={{ background: isRendering ? 'rgba(59, 130, 246, 0.05)' : undefined }}>
                            <td>{idx + 1}</td>
                            <td style={{ fontWeight: 600 }}>{sh.title}</td>
                            <td style={{ color: 'var(--fg-muted)', fontSize: 12 }}>{sh.source_filename || 'Episode'}</td>
                            <td>
                              {sh.short_type === 'hindi_recap' ? (
                                <span style={{ fontSize: 11, padding: '2px 6px', borderRadius: 4, background: '#fef3c7', color: '#92400e', fontWeight: 600 }}>
                                  🇮🇳 Hindi Recap (75s)
                                </span>
                              ) : sh.short_type === 'english_recap' ? (
                                <span style={{ fontSize: 11, padding: '2px 6px', borderRadius: 4, background: '#eff6ff', color: '#1e40af', fontWeight: 600 }}>
                                  🇬🇧 Story Explainer (75s)
                                </span>
                              ) : sh.short_type === 'action_clip' ? (
                                <span style={{ fontSize: 11, padding: '2px 6px', borderRadius: 4, background: '#fee2e2', color: '#991b1b', fontWeight: 600 }}>
                                  🔥 Action Climax
                                </span>
                              ) : sh.short_type === 'comedy_clip' ? (
                                <span style={{ fontSize: 11, padding: '2px 6px', borderRadius: 4, background: '#f3e8ff', color: '#6b21a8', fontWeight: 600 }}>
                                  😂 Comedy Highlight
                                </span>
                              ) : (
                                <Badge status="ok" label={sh.short_type} />
                              )}
                            </td>
                            <td>
                              <span style={{ fontSize: 12, textTransform: 'capitalize' }}>
                                {sh.language === 'hi' ? 'Hindi (Audio)' : sh.language === 'en' ? 'English (Audio)' : 'Original'}
                              </span>
                            </td>
                            <td>
                              {isRendering ? (
                                <span
                                  style={{
                                    display: 'inline-flex',
                                    alignItems: 'center',
                                    gap: 6,
                                    fontSize: 11,
                                    padding: '3px 8px',
                                    borderRadius: 4,
                                    background: '#dbeafe',
                                    color: '#1e40af',
                                    fontWeight: 700,
                                    border: '1px solid #bfdbfe',
                                  }}
                                >
                                  ⏳ Rendering ({sh.status})
                                </span>
                              ) : isCompleted ? (
                                <span
                                  style={{
                                    fontSize: 11,
                                    padding: '3px 8px',
                                    borderRadius: 4,
                                    background: '#ecfdf5',
                                    color: '#065f46',
                                    fontWeight: 700,
                                    border: '1px solid #a7f3d0',
                                  }}
                                >
                                  ✓ Completed (Ready)
                                </span>
                              ) : isPending ? (
                                <span
                                  style={{
                                    fontSize: 11,
                                    padding: '3px 8px',
                                    borderRadius: 4,
                                    background: 'var(--surface-sunken)',
                                    color: 'var(--fg-muted)',
                                  }}
                                >
                                  ⏳ In Queue
                                </span>
                              ) : (
                                <Badge status="error" label={sh.status} />
                              )}
                            </td>
                            <td>
                              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                                <a
                                  href={`/shorts/${sh.id}`}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="btn"
                                  style={{ fontSize: 11, padding: '3px 8px' }}
                                >
                                  Open Short ↗
                                </a>
                                {sh.has_video && (
                                  <a
                                    href={`http://127.0.0.1:8750/shorts/${sh.id}/media/video?download=1`}
                                    target="_blank"
                                    rel="noopener noreferrer"
                                    className="btn"
                                    style={{
                                      fontSize: 11,
                                      padding: '3px 8px',
                                      background: '#ecfdf5',
                                      color: '#065f46',
                                      border: '1px solid #a7f3d0',
                                      fontWeight: 600,
                                    }}
                                  >
                                    ⬇ MP4
                                  </a>
                                )}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              </div>
            )}

            {/* Episode Processing Breakdown Table */}
            {statusData?.episodes && statusData.episodes.length > 0 && (
              <div style={{ marginTop: 24 }}>
                <h4 style={{ margin: '0 0 10px 0', fontSize: 15, fontWeight: 700 }}>
                  📁 Source Episodes Analysis Breakdown ({statusData.episodes.length} Episodes)
                </h4>
                <div style={{ maxHeight: 240, overflowY: 'auto', border: '1px solid var(--border)', borderRadius: 8 }}>
                  <table className="table" style={{ width: '100%', fontSize: 13 }}>
                    <thead>
                      <tr>
                        <th>#</th>
                        <th>Episode Filename</th>
                        <th>Duration</th>
                        <th>Analysis Status</th>
                        <th>Shorts Generated</th>
                      </tr>
                    </thead>
                    <tbody>
                      {statusData.episodes.map((ep, i) => (
                        <tr key={ep.source_id || i}>
                          <td>{i + 1}</td>
                          <td style={{ fontWeight: 600 }}>{ep.filename}</td>
                          <td>{ep.duration_s ? `${(ep.duration_s / 60).toFixed(1)} mins` : 'Probed'}</td>
                          <td>
                            {ep.status === 'validated' || ep.status === 'completed' || ep.status === 'analyzed' ? (
                              <Badge status="ok" label="✓ Analyzed" />
                            ) : ep.status === 'analyzing' || ep.status === 'registered' ? (
                              <Badge status="warn" label="🔄 In Analysis" />
                            ) : (
                              <Badge status="idle" label={ep.status} />
                            )}
                          </td>
                          <td>
                            <span style={{ fontWeight: 600, color: ep.shorts_count ? '#065f46' : 'var(--fg-muted)' }}>
                              {ep.shorts_count || 0} Shorts ({ep.completed_count || 0} ready)
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            )}
          </Card>
        </div>
      )}

      {/* TAB 3: PUBLISHING CALENDAR */}
      {activeTab === 'calendar' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 20 }}>
          <Card title="📅 14-Day YouTube Publishing Calendar (3 Shorts / Day)">
            <p style={{ color: 'var(--fg-muted)', fontSize: 14, marginTop: 0 }}>
              View upcoming scheduled publication slots across peak viewing hours with organic jitter and language interleaving.
            </p>

            {calendarData && calendarData.length > 0 ? (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))', gap: 14 }}>
                {calendarData.map((day, idx) => (
                  <div
                    key={idx}
                    style={{
                      border: '1px solid var(--border)',
                      borderRadius: 8,
                      padding: 12,
                      background: day.published_count > 0 ? 'var(--surface)' : 'var(--surface-sunken)',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: '1px solid var(--border)', paddingBottom: 6, marginBottom: 8 }}>
                      <span style={{ fontWeight: 700, fontSize: 14 }}>{day.day_name}</span>
                      <span style={{ fontSize: 12, color: 'var(--fg-muted)' }}>{day.date}</span>
                    </div>

                    <div style={{ display: 'flex', gap: 6, marginBottom: 8 }}>
                      <span style={{ fontSize: 11, padding: '2px 6px', background: '#ecfdf5', color: '#065f46', borderRadius: 4 }}>
                        ✓ {day.published_count} Published
                      </span>
                      <span style={{ fontSize: 11, padding: '2px 6px', background: '#eff6ff', color: '#1e40af', borderRadius: 4 }}>
                        ⏳ {day.awaiting_count} Scheduled
                      </span>
                    </div>

                    {day.slots && day.slots.length > 0 ? (
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                        {day.slots.map((slot, sIdx) => (
                          <div
                            key={sIdx}
                            style={{
                              padding: '6px 8px',
                              background: 'var(--surface)',
                              border: '1px solid var(--border)',
                              borderRadius: 4,
                              fontSize: 12,
                            }}
                          >
                            <div style={{ display: 'flex', justifyContent: 'space-between', fontWeight: 600 }}>
                              <span>🕒 {slot.time_str}</span>
                              <Badge status={slot.state || 'scheduled'} />
                            </div>
                            <div style={{ color: 'var(--fg-muted)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', marginTop: 2 }}>
                              {slot.title || 'Autopilot Short'}
                            </div>
                          </div>
                        ))}
                      </div>
                    ) : (
                      <div style={{ fontSize: 12, color: 'var(--fg-muted)', padding: '12px 0', textAlign: 'center' }}>
                        Open publishing slots (09:30, 14:30, 19:30)
                      </div>
                    )}
                  </div>
                ))}
              </div>
            ) : (
              <EmptyState title="No Calendar Data" hint="Publishing calendar slots will populate as Shorts are rendered." />
            )}
          </Card>
        </div>
      )}
    </div>
  );
}
