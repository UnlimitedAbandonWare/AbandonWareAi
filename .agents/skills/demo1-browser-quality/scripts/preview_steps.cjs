'use strict';

const assert = require('node:assert/strict');
const dabark = require('./preview-dabark.cjs');

async function checkG2(page, state, capture, step) {
  await step('g2-enter-and-both-eyes', async () => {
    await page.locator('#g2-message').fill('정비 시간');
    await page.locator('#g2-message').press('Enter');
    await page.waitForFunction(() => /^ok/.test(document.querySelector('#g2-status').textContent));
    const left = await page.locator('#eye-left').innerText();
    assert.match(left, /hwayoil\s+15:00/i);
    assert.equal(left, await page.locator('#eye-right').innerText());
    assert.equal(state.chat, 1);
  });
  await capture();
  await step('g2-page-and-reset', async () => {
    const first = await page.locator('#eye-left').innerText();
    await page.keyboard.press('ArrowDown');
    assert.match(await page.locator('#g2-page-no').innerText(), /^2\//);
    assert.notEqual(await page.locator('#eye-left').innerText(), first);
    assert.equal(await page.locator('#eye-left').innerText(), await page.locator('#eye-right').innerText());
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('#eye-left').innerText(), '');
    assert.equal(await page.locator('#eye-right').innerText(), '');
  });
}

async function checkDabark(page, state, capture, step) {
  const ask = async () => {
    await page.locator('#question').fill('합성 텍스트 질문');
    await page.locator('#send').click();
    await page.getByText('답변을 받았습니다.', {exact: true}).waitFor();
    assert.equal(await page.locator('#answer-text').textContent(), dabark.answer);
  };
  await step('dabark-text-without-user-setup', async () => {
    assert.equal(await page.locator('#connection').isVisible(), false);
    await ask();
    assert.equal(state.chat, 1);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  });
  await step('dabark-microphone-and-replay', async () => {
    const listen = page.locator('#listen');
    await listen.click();
    await page.getByText('듣기 끝내기', {exact: true}).waitFor();
    await listen.click();
    await page.getByText('답변을 받았습니다.', {exact: true}).waitFor();
    assert.equal(state.transcriptions, 1);
    assert.equal(state.chat, 2);
    await page.locator('#replay').click();
    assert.equal(await page.evaluate(() => window.previewSpeechCount), 1);
    assert.equal(state.chat, 2);
    await page.locator('#answer-view summary').click();
  });
  await capture();
  await step('dabark-camera-unavailable-and-reload', async () => {
    await page.locator('#camera-connect').click();
    await page.getByText('카메라 연결 또는 촬영을 완료하지 못했습니다. 음성 대화를 이용할 수 있습니다.', {exact: true}).waitFor();
    assert.equal(state.camera, 1);
    assert.equal(await page.locator('#send').isEnabled(), true);
    await page.reload();
    assert.equal(await page.locator('#answer-text').textContent(), '');
    await ask();
    assert.equal(state.chat, 3);
  });
}

module.exports = {checkG2, checkDabark};
