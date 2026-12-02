import test from 'node:test';
import assert from 'node:assert/strict';
import { createSwim, advanceSwim, changeDepth } from '../../../main/resources/static/assets/swimming/swim.mjs';

const steps = (state, count) => {
    for (let i = 0; i < count; i += 1) state = advanceSwim(state, 0.1);
    return state;
};

test('surface restores air and reduces swallowed water', () => {
    const submerged = steps(changeDepth(createSwim('free')), 70);
    assert.ok(submerged.air < 20);
    assert.ok(submerged.water > 0);
    const recovered = steps(changeDepth(submerged), 55);
    assert.equal(recovered.air, 100);
    assert.equal(recovered.water, 0);
    assert.equal(recovered.surfaceReturns, 1);
});

test('assist surfaces before a gasp in the same input sequence', () => {
    const free = steps(changeDepth(createSwim('free')), 75);
    const assist = steps(changeDepth(createSwim('assist')), 75);
    assert.ok(free.gasps > 0);
    assert.equal(assist.gasps, 0);
    assert.equal(assist.assists, 1);
    assert.equal(assist.submerged, false);
});

test('low frame rate preserves elapsed time and water events', () => {
    function submergedFor(dt) {
        let state = changeDepth(createSwim('free'));
        for (let count = 0; count < Math.round(7.4 / dt); count += 1) {
            state = advanceSwim(state, dt);
        }
        return state;
    }
    const normal = submergedFor(0.02);
    const slow = submergedFor(0.2);
    assert.ok(Math.abs(slow.seconds - normal.seconds) < 0.001);
    assert.equal(slow.gasps, normal.gasps);
    assert.ok(Math.abs(slow.water - normal.water) < 2);
});

test('finish is terminal, no invalid time is consumed, restart is deterministic', () => {
    const start = createSwim('free');
    assert.equal(advanceSwim(start, 0), start);
    assert.equal(advanceSwim(start, Infinity), start);
    const finished = steps(start, 500);
    assert.equal(finished.finished, true);
    assert.equal(finished.distance, 25);
    assert.equal(changeDepth(finished), finished);
    assert.equal(advanceSwim(finished, 0.1), finished);
    assert.deepEqual(createSwim('free'), start);
});
