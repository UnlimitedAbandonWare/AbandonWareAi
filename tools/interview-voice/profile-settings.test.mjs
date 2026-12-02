import assert from 'node:assert/strict';
import test from 'node:test';
import { formatTtsPolicy, readProfileSettings, saveProfileSettings } from './app.mjs';

function memoryStorage() {
  const values = new Map();
  return {
    getItem: key => values.get(key) ?? null,
    setItem: (key, value) => values.set(key, value),
    entries: () => [...values],
  };
}

test('selected topic and all three profiles survive reload independently of notes', () => {
  const storage = memoryStorage();
  const notesKey = 'interview-voice-reviewed-v1';
  const notes = JSON.stringify([{ topic: 'interview', id: 'fixture', text: '검토한 발췌' }]);
  storage.setItem(notesKey, notes);
  const settings = readProfileSettings(storage);
  assert.equal(settings.topic, 'interview');
  assert.deepEqual(Object.values(settings.profiles), Array(3).fill({
    concise: true, voice: 'Kore', speak: false,
  }));
  settings.profiles.interview = { concise: false, voice: 'Aoede', speak: true };
  settings.profiles.development = { concise: true, voice: 'Puck', speak: false };
  settings.profiles.bicycle = { concise: false, voice: 'Charon', speak: true };
  settings.topic = 'bicycle';

  assert.equal(saveProfileSettings(settings, storage), true);
  const reloaded = readProfileSettings(storage);
  assert.deepEqual(reloaded, settings);
  reloaded.topic = 'development';
  reloaded.profiles.development.speak = true;
  assert.equal(saveProfileSettings(reloaded, storage), true);
  assert.equal(readProfileSettings(storage).topic, 'development');
  assert.deepEqual(readProfileSettings(storage).profiles.interview, settings.profiles.interview);
  assert.deepEqual(readProfileSettings(storage).profiles.bicycle, settings.profiles.bicycle);
  assert.equal(storage.getItem(notesKey), notes);
});

test('malformed settings default safely and only allowlisted fields are stored', () => {
  const storage = memoryStorage();
  const defaults = readProfileSettings(storage);
  for (const old of ['{broken', 'null', '[]', 'true', '{"profiles":{"interview":null}}']) {
    assert.deepEqual(readProfileSettings({ getItem: () => old }), defaults);
  }
  const old = {
    topic: 'unknown',
    token: 'fixture',
    profiles: {
      interview: { concise: 'false', voice: 'Aoede', speak: 'true', transcript: 'fixture' },
      development: { concise: false, voice: 'Unknown', speak: true },
      bicycle: { concise: false, voice: 'Charon', speak: true },
      unknown: { speak: true },
    },
  };
  const sanitized = {
    topic: 'interview',
    profiles: {
      interview: { concise: true, voice: 'Aoede', speak: false },
      development: { concise: false, voice: 'Kore', speak: false },
      bicycle: { concise: false, voice: 'Charon', speak: true },
    },
  };
  assert.deepEqual(readProfileSettings({ getItem: () => JSON.stringify(old) }), sanitized);
  assert.equal(saveProfileSettings(old, storage), true);
  assert.deepEqual(storage.entries().map(([, value]) => JSON.parse(value)), [sanitized]);
});

test('blocked browser storage defaults to speech off and reports unsaved preferences', () => {
  const denied = {
    getItem() { throw new Error('denied'); },
    setItem() { throw new Error('denied'); },
  };
  const settings = readProfileSettings(denied);
  assert.equal(settings.topic, 'interview');
  assert.ok(Object.values(settings.profiles).every(profile => !profile.speak));
  assert.equal(saveProfileSettings(settings, denied), false);
});

test('optional status renders only Google project metadata and dates the observed prices', () => {
  const date = new Date(2026, 10, 17, 12);
  const billing = 'google-project';
  const model = 'gemini-fixture-tts';
  const policy = { billing, model, priceUsdPerMillion: { input: 0.5, output: 10 } };
  assert.equal(formatTtsPolicy(undefined, date), '');
  assert.equal(formatTtsPolicy({ ...policy, billing: 'free' }, date), '');
  assert.equal(formatTtsPolicy({ ...policy, model: 'invalid model' }, date), '');
  for (const invalid of ['0.5', -1, Infinity, null]) {
    assert.equal(formatTtsPolicy({ ...policy, priceUsdPerMillion: { input: invalid, output: 10 } }, date),
      '합성 모델 ' + model);
  }
  assert.equal(formatTtsPolicy(policy, date),
    '합성 모델 gemini-fixture-tts · 유료 100만 토큰당 입력 $0.50 / 출력 $10.00 USD (2026. 11. 17. 조회)');
});
