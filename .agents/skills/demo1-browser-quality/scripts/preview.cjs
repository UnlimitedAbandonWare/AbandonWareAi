'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {performance} = require('node:perf_hooks');
const {checkG2Live} = require('./preview-g2-live.cjs');
const {root, fixtures, open, checkG2, checkDabark} = require('./preview_fixtures.cjs');

async function main(args) {
  const modes = args.filter(arg => Object.hasOwn(fixtures, arg));
  const headless = args.includes('--check');
  const live = args.includes('--live');
  if (args.length !== modes.length + Number(headless) + Number(live) || modes.length > 1 || (live && modes[0] !== 'g2')) {
    console.error('Usage: node preview.cjs [g2|dabark] [--check] | node preview.cjs g2 --live [--check]');
    return 2;
  }
  const names = modes.length ? modes : Object.keys(fixtures);
  const {chromium} = require(path.join(root, 'var/input-verify/node_modules/playwright-core'));
  const browser = await chromium.launch({channel: 'msedge', headless,
    args: ['--host-resolver-rules=MAP * ~NOTFOUND', '--no-proxy-server']});
  const started = performance.now();
  const report = {layer: live ? 'local_luna_g2_browser' : 'offline_fixture_browser',
    browserVersion: browser.version(), required: live ? 6 : names.reduce((total, name) => total + (name === 'g2' ? 4 : 5), 0),
    checks: [], ...(live ? {samples: []} : {})};
  try {
    if (!headless) {
      await Promise.all(names.map(async name => {
        const {page} = await open(browser, name, live);
        if (!page.isClosed()) await new Promise(resolve => page.once('close', resolve));
      }));
      return 0;
    }
    const output = path.join(root, 'var/browser-quality');
    fs.mkdirSync(output, {recursive: true});
    const run = fs.mkdtempSync(path.join(output, 'preview-'));
    const step = async (id, action) => {
      report.firstFailedCheck = id;
      await action();
      report.checks.push(id);
      delete report.firstFailedCheck;
    };
    try {
      for (const name of names) {
        report.firstFailedCheck = `${name}-startup`;
        const {page, state, context} = await open(browser, name, live);
        await step(`${name}-startup`, () => context.cookies().then(cookies => assert.deepEqual(cookies, [])));
        const verifyIsolation = () => step(`${name}-network-isolation`, async () => {
          assert.equal(state.blocked, 0);
          const probe = await context.newPage();
          try {
            await assert.rejects(probe.goto('https://network-check.invalid/'), /ERR_FAILED/);
          } finally {
            await probe.close();
          }
          assert.equal(state.blocked, 1);
          assert.equal(state.errors, 0);
          assert.deepEqual(await context.cookies(), []);
        });
        if (live) await verifyIsolation();
        const check = live ? checkG2Live : name === 'g2' ? checkG2 : checkDabark;
        await check(page, state, () => page.screenshot({path: path.join(run, `${name}.png`)}), step, report.samples);
        if (!live) await verifyIsolation();
        await context.close();
      }
    } catch (error) {
      report.firstFailedCheck ??= 'browser-session';
      report.error = error.name;
    }
    report.elapsedMs = Math.round(performance.now() - started);
    fs.writeFileSync(path.join(run, 'report.json'), JSON.stringify(report, null, 2) + '\n');
    console.log(JSON.stringify({...report, reportPath: path.relative(root, path.join(run, 'report.json'))}));
    return report.firstFailedCheck ? 1 : 0;
  } finally {
    await browser.close();
  }
}

main(process.argv.slice(2)).then(code => { process.exitCode = code; }).catch(error => {
  console.error(JSON.stringify({reason: 'preview_launch_failed', error: error.code || error.name}));
  process.exitCode = 2;
});
