import { LENGTH, advanceSwim, changeDepth, createSwim } from './swim.mjs';

const byId = id => document.getElementById(id);
const play = byId('play');
const depth = byId('depth');
const restart = byId('restart');
const mode = byId('mode');
const pool = byId('pool');
const status = byId('status');
const meters = ['distance', 'air', 'water'].map(name => [byId(name), byId(`${name}-value`)]);
let state = createSwim(mode.value);
let running = false;
let frame = 0;
let lastTick;

function setMeter(index, value, label) {
    const [meter, text] = meters[index];
    meter.value = value;
    if (text.textContent !== label) text.textContent = label;
}

function render() {
    pool.style.setProperty('--progress', `${state.distance / LENGTH * 100}%`);
    pool.dataset.submerged = String(state.submerged);
    pool.dataset.splashing = String(state.splashing);
    setMeter(0, state.distance, `${state.distance.toFixed(1)} / ${LENGTH} m`);
    setMeter(1, state.air, `${Math.round(state.air)}%`);
    setMeter(2, state.water, `${Math.round(state.water)}%`);
    mode.disabled = running || (state.seconds > 0 && !state.finished);
    play.disabled = state.finished;
    play.textContent = running ? '일시정지' : state.seconds > 0 ? '이어 재생' : '재생';
    depth.disabled = !running;
    depth.textContent = state.submerged ? '수면 (↑)' : '잠수 (↓)';
    restart.disabled = !state.seconds && !running;
    status.dataset.warning = String(state.splashing);
    const message = state.finished ? '25 m 완주. 아래에서 기록을 확인하세요.'
        : !running ? (state.seconds ? '일시정지됨' : '모드를 고르고 재생을 누르세요.')
        : state.splashing ? '물이 들어와 속도가 줄었습니다. 수면으로 돌아오세요.'
        : state.submerged ? '물속에서 이동 중'
        : '수면에서 호흡 회복 중';
    if (status.textContent !== message) status.textContent = message;
}

function tick(now) {
    if (!running) return;
    if (lastTick !== undefined) state = advanceSwim(state, (now - lastTick) / 1000);
    lastTick = now;
    if (state.finished) {
        running = false;
        byId(`${state.mode}-result`).textContent =
            `${state.seconds.toFixed(1)}초 · 물 유입 ${state.gasps}회 · 수면 복귀 ${state.surfaceReturns}회 · 자동 복귀 ${state.assists}회`;
        restart.focus();
    } else {
        frame = requestAnimationFrame(tick);
    }
    render();
}

function pause() {
    if (!running) return;
    running = false;
    cancelAnimationFrame(frame);
    render();
}

function start() {
    running = true;
    lastTick = undefined;
    frame = requestAnimationFrame(tick);
    render();
}

function reset() {
    pause();
    state = createSwim(mode.value);
    render();
}

function setDepth(submerged) {
    if (running && state.submerged !== submerged) {
        state = changeDepth(state);
        render();
    }
}

play.addEventListener('click', () => (running ? pause() : start()));
depth.addEventListener('click', () => setDepth(!state.submerged));
restart.addEventListener('click', () => { reset(); play.focus(); });
mode.addEventListener('change', reset);
window.addEventListener('blur', pause);
document.addEventListener('visibilitychange', () => { if (document.hidden) pause(); });
document.addEventListener('keydown', event => {
    if (!running || event.altKey || event.ctrlKey || event.metaKey ||
        (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
    event.preventDefault();
    if (!event.repeat) setDepth(event.key === 'ArrowDown');
});
render();
