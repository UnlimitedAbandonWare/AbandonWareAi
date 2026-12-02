export const LENGTH = 25;

export function createSwim(mode) {
    return {
        mode, distance: 0, air: 100, water: 0, seconds: 0, submerged: false,
        gasps: 0, assists: 0, surfaceReturns: 0, finished: false, splashing: false
    };
}

function surface(state, assisted) {
    return {
        ...state, submerged: false, splashing: false,
        surfaceReturns: state.surfaceReturns + 1, assists: state.assists + Number(assisted)
    };
}

export function changeDepth(state) {
    if (state.finished) return state;
    return state.submerged ? surface(state, false) : { ...state, submerged: true };
}

function advanceStep(state, dt) {
    const air = Math.max(0, Math.min(100, state.air + dt * (state.submerged ? -13 : 19)));
    if (state.mode === 'assist' && state.submerged && air <= 27) {
        return surface({ ...state, air, seconds: state.seconds + dt }, true);
    }

    const splashing = state.submerged && air < 18;
    const water = Math.max(0, Math.min(100, state.water + dt * (splashing ? 34 : -24)));
    const speed = (state.submerged ? (splashing ? 0.45 : 1.85) : 0.85) * (1 - water / 160);
    const traveled = Math.min(LENGTH - state.distance, speed * dt);
    const distance = state.distance + traveled;
    return {
        ...state, air, water, distance, splashing, finished: distance >= LENGTH,
        seconds: state.seconds + traveled / speed,
        gasps: state.gasps + Number(splashing && !state.splashing)
    };
}

export function advanceSwim(state, seconds) {
    if (state.finished || !Number.isFinite(seconds) || seconds <= 0) return state;
    const elapsed = Math.min(seconds, 1);
    const steps = Math.ceil(elapsed / 0.05);
    for (let step = 0; step < steps && !state.finished; step += 1) {
        state = advanceStep(state, elapsed / steps);
    }
    return state;
}
