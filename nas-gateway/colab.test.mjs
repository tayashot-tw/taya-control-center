import assert from 'node:assert/strict';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { createColabStore, validateColabConfig } from './colab.mjs';

const dir = await mkdtemp(join(tmpdir(), 'taya-colab-test-'));
try {
  const cfgPath = join(dir, 'colab-settings.json');
  const store = createColabStore(cfgPath);

  const initial = await store.get();
  assert.equal(initial.storageReady, true);
  assert.equal(initial.stopOnQuotaExhausted, true);
  assert.equal(initial.fallbackLocalOnExhausted, true);
  assert.equal(initial.maxMonthlyCreditUsd, 8);

  const saved = await store.save({
    notebookUrl: 'https://colab.research.google.com/drive/1txzDYQf01KZFrcrXBGm50tatQxCrv5_1',
    driveFolder: '1E3osKPKrJxS-mIV_WEj9puClufjqrXF7',
    geminiModel: 'gemini-3.5-flash-lite',
    maxDailyAiCalls: 20,
    maxMonthlyCreditUsd: 8.5,
    stopOnQuotaExhausted: true,
    fallbackLocalOnExhausted: true,
  }, 'tester');
  assert.equal(saved.updatedBy, 'tester');
  assert.equal(saved.maxMonthlyCreditUsd, 8.5);

  const reloaded = await store.get();
  assert.equal(reloaded.notebookUrl, saved.notebookUrl);
  assert.equal(reloaded.driveFolder, saved.driveFolder);

  const rawText = await readFile(cfgPath, 'utf8');
  assert.ok(!/api.?key/i.test(rawText));

  for (const bad of [
    { notebookUrl: 'http://colab.research.google.com/drive/123' },
    { notebookUrl: 'https://evil.example.com/nb' },
    { notebookUrl: 'javascript:alert(1)' },
    { driveFolder: 'bad folder!' },
    { geminiModel: 'gemini-2.0-flash' },
    { maxDailyAiCalls: 999 },
    { maxMonthlyCreditUsd: 15 },
    { gemini_api_key: 'AQ.secret' },
  ]) {
    assert.throws(() => validateColabConfig(bad));
  }

  console.log('PASS: colab store validation, persistence, URL allowlist, budget cap, and secret rejection');
} finally {
  await rm(dir, { recursive: true, force: true });
}
