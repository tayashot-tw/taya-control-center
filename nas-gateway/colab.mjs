import { mkdir, readFile, rename, writeFile } from 'node:fs/promises';
import { dirname } from 'node:path';

export const ALLOWED_MODELS = [
  'gemini-3.5-flash-lite',
  'gemini-3.1-flash-lite',
  'gemini-helium',
  'gemini-4-neon',
];

export const ALLOWED_ACCELERATORS = ['T4 GPU', 'L4 GPU', 'A100 GPU', 'CPU'];

export const DEFAULT_COLAB_CONFIG = Object.freeze({
  schema: 2,
  notebookUrl: '',
  driveFolder: '',
  accelerator: 'T4 GPU',
  geminiModel: 'gemini-3.5-flash-lite',
  maxDailyAiCalls: 20,
  maxMonthlyCreditUsd: 8.0,
  stopOnQuotaExhausted: true,
  fallbackLocalOnExhausted: true,
  usage: {
    dateUtc: null,
    callsToday: 0,
    monthUtc: null,
    estimatedMonthUsd: 0,
    haltedForQuota: false,
    mode: 'cloud',
  },
  updatedAt: null,
  updatedBy: null,
});

export function isAllowedColabOrDriveUrl(raw) {
  if (!raw) return true;
  let u;
  try {
    u = new URL(String(raw).trim());
  } catch {
    return false;
  }
  if (u.protocol !== 'https:' || u.username || u.password) return false;
  const host = u.hostname.toLowerCase();
  return host === 'colab.research.google.com' || host === 'drive.google.com';
}

export function isValidDriveFolder(raw) {
  if (!raw) return true;
  const v = String(raw).trim();
  if (isAllowedColabOrDriveUrl(v)) return true;
  return /^[A-Za-z0-9_-]{10,128}$/.test(v);
}

export function validateColabConfig(input = {}) {
  if (!input || typeof input !== 'object' || Array.isArray(input)) {
    throw new Error('Colab 設定格式錯誤');
  }
  // Hard reject any attempt to store API keys on NAS
  for (const k of Object.keys(input)) {
    if (/api.?key|secret|token|password/i.test(k)) {
      throw new Error('基於安全原則，API 金鑰僅限存於本機環境變數，不可寫入 NAS');
    }
  }
  const notebookUrl = String(input.notebookUrl ?? input.notebook_url ?? '').trim();
  const driveFolder = String(input.driveFolder ?? input.drive_folder ?? '').trim();
  const accelerator = String(input.accelerator || 'T4 GPU').trim();
  const geminiModel = String(input.geminiModel ?? input.gemini_model ?? 'gemini-3.5-flash-lite').trim();
  const maxDailyAiCalls = Number(input.maxDailyAiCalls ?? input.max_daily_ai_calls ?? 20);
  const maxMonthlyCreditUsd = Number(input.maxMonthlyCreditUsd ?? input.max_monthly_credit_usd ?? 8.0);
  const stopOnQuotaExhausted = Boolean(
    input.stopOnQuotaExhausted ?? input.stop_on_quota_exhausted ?? true
  );
  const fallbackLocalOnExhausted = Boolean(
    input.fallbackLocalOnExhausted ?? input.fallback_local_on_exhausted ?? true
  );

  if (!isAllowedColabOrDriveUrl(notebookUrl)) {
    throw new Error('Colab Notebook 網址僅允許 https://colab.research.google.com/ 或 https://drive.google.com/');
  }
  if (!isValidDriveFolder(driveFolder)) {
    throw new Error('Google Drive 資料夾請填寫有效的 https://drive.google.com/ 網址或資料夾 ID');
  }
  if (!ALLOWED_ACCELERATORS.includes(accelerator)) {
    throw new Error('不支援的 Colab 加速器類型');
  }
  if (!ALLOWED_MODELS.includes(geminiModel)) {
    throw new Error('不支援的 Gemini 雲端模型');
  }
  if (!Number.isInteger(maxDailyAiCalls) || maxDailyAiCalls < 0 || maxDailyAiCalls > 500) {
    throw new Error('每日雲端 AI 上限次數須為 0 至 500 的整數');
  }
  if (!Number.isFinite(maxMonthlyCreditUsd) || maxMonthlyCreditUsd < 0 || maxMonthlyCreditUsd > 10.0) {
    throw new Error('每月贈送額度上限須介於 0 至 10.00 USD（不超過 Google AI Pro 贈送額度）');
  }

  return {
    schema: 2,
    notebookUrl,
    driveFolder,
    accelerator,
    geminiModel,
    maxDailyAiCalls,
    maxMonthlyCreditUsd: Math.round(maxMonthlyCreditUsd * 100) / 100,
    stopOnQuotaExhausted,
    fallbackLocalOnExhausted,
  };
}

export function createColabStore(configPath = '') {
  const filePath = String(configPath || '').trim();
  let memory = { ...DEFAULT_COLAB_CONFIG };

  function withQuotaSummary(cfg, rawUsage) {
    const today = new Date().toISOString().slice(0, 10);
    const month = today.slice(0, 7);
    const u = rawUsage && typeof rawUsage === 'object' ? rawUsage : {};
    const sameDay = u.dateUtc === today;
    const sameMonth = u.monthUtc === month;
    const callsToday = sameDay ? Math.max(0, Number(u.callsToday) || 0) : 0;
    const estimatedMonthUsd = sameMonth ? Math.max(0, Number(u.estimatedMonthUsd) || 0) : 0;
    const haltedForQuota = sameDay ? Boolean(u.haltedForQuota) : false;
    const remainingDailyCalls = Math.max(0, cfg.maxDailyAiCalls - callsToday);
    const remainingMonthlyUsd = Math.max(0, Math.round((cfg.maxMonthlyCreditUsd - estimatedMonthUsd) * 100) / 100);
    const mode = haltedForQuota || remainingDailyCalls <= 0 || remainingMonthlyUsd <= 0 ? 'local_fallback' : 'cloud';
    return {
      ...cfg,
      usage: {
        dateUtc: today,
        callsToday,
        remainingDailyCalls,
        monthUtc: month,
        estimatedMonthUsd: Math.round(estimatedMonthUsd * 10000) / 10000,
        remainingMonthlyUsd,
        haltedForQuota,
        mode,
      },
      storageReady: Boolean(filePath),
      allowedModels: ALLOWED_MODELS,
    };
  }

  async function load() {
    if (!filePath) return withQuotaSummary(memory, memory.usage);
    try {
      const raw = JSON.parse(await readFile(filePath, 'utf8'));
      const validated = validateColabConfig(raw);
      return withQuotaSummary(
        {
          ...validated,
          updatedAt: raw.updatedAt || null,
          updatedBy: raw.updatedBy || null,
        },
        raw.usage
      );
    } catch (e) {
      if (e.code === 'ENOENT') {
        return withQuotaSummary(DEFAULT_COLAB_CONFIG, DEFAULT_COLAB_CONFIG.usage);
      }
      throw e;
    }
  }

  async function save(input, username = 'admin') {
    const prev = await load();
    const validated = validateColabConfig(input);
    const next = {
      ...validated,
      usage: prev.usage,
      updatedAt: new Date().toISOString(),
      updatedBy: String(username || 'admin'),
    };
    if (!filePath) {
      memory = next;
      return withQuotaSummary(next, next.usage);
    }
    await mkdir(dirname(filePath), { recursive: true });
    const tmp = `${filePath}.${Date.now()}.tmp`;
    await writeFile(tmp, JSON.stringify(next, null, 2), 'utf8');
    await rename(tmp, filePath);
    return withQuotaSummary(next, next.usage);
  }

  return { get: load, save };
}
