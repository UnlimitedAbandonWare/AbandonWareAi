(() => {
  'use strict';
  const maxBytes = 320000; // 10 s of the shared 16 kHz mono signed PCM worklet.
  const minFrame = 640;

  function supported() {
    return !!(window.DisplayVoice?.createCapture && window.isSecureContext &&
      navigator.mediaDevices?.getUserMedia && window.AudioContext && window.AudioWorkletNode);
  }

  async function transcribe(pcm, signal) {
    const response = await fetch('/api/chat/transcribe', {
      method: 'POST', mode: 'same-origin', credentials: 'same-origin', redirect: 'error',
      cache: 'no-store', referrerPolicy: 'no-referrer', signal,
      headers: {'Content-Type': 'application/octet-stream', Accept: 'application/json'}, body: pcm
    });
    if (!response.ok) {
      throw Error([401, 403].includes(response.status) ? 'denied' : response.status === 429 ? 'limited' : 'unavailable');
    }
    const data = await response.json().catch(() => null);
    const text = typeof data?.transcript === 'string' ? data.transcript.trim() : '';
    if (!text || text.length > 2000) throw Error('no-transcript');
    return text;
  }

  function create(onChange) {
    // Adapt the existing DisplayVoice transport seam to one short utterance,
    // with no Meta session, polling, or generation request.
    const state = {audioAvailable: true, audioFinished: false};
    const pcm = new Uint8Array(maxBytes);
    const controller = new AbortController();
    let bytes = 0, text = '', failure = '', stopped = false, finishPending = null;
    let startPending = null, settleStart = null;
    const client = {
      state,
      async beginVoice() { state.audioFinished = false; },
      async voiceChunk(_sequence, value) {
        if (stopped) return;
        const frame = atob(value);
        if (!frame.length || frame.length % minFrame || bytes + frame.length > maxBytes) {
          failure = 'audio-limit';
          throw Error('audio_format_invalid');
        }
        for (let i = 0; i < frame.length; i++) pcm[bytes++] = frame.charCodeAt(i);
      },
      async endVoice({finish} = {}) {
        if (!finish || stopped) { pcm.fill(0); return; }
        if (!bytes) { failure = 'no-transcript'; throw Error(failure); }
        const timeout = setTimeout(() => controller.abort(), 12000);
        try {
          text = await transcribe(pcm.subarray(0, bytes), controller.signal);
          if (!stopped && !controller.signal.aborted) state.audioFinished = true;
        } catch (error) {
          failure = controller.signal.aborted ? 'timeout' : error.message;
          throw error;
        } finally {
          clearTimeout(timeout);
          pcm.fill(0);
        }
      }
    };
    const capture = window.DisplayVoice.createCapture({client, onChange(state) {
      if (state.phase === 'ERROR') settleStart?.(false);
      onChange?.(state);
    }});
    async function cancel() {
      stopped = true;
      settleStart?.(false);
      controller.abort();
      pcm.fill(0);
      text = '';
      await capture.stop();
    }
    function start() {
      if (stopped) return Promise.resolve(false);
      if (startPending) return startPending;
      const unavailable = new Promise(resolve => { settleStart = resolve; });
      const timeout = setTimeout(() => settleStart?.(false), 12000);
      // Permission may stay pending after the UI has been cancelled or timed out.
      startPending = Promise.race([Promise.resolve().then(() => capture.start()), unavailable])
        .catch(() => false).then(started => {
          if (started && !stopped) return true;
          void cancel().catch(() => {});
          return false;
        }).finally(() => { clearTimeout(timeout); settleStart = null; startPending = null; });
      return startPending;
    }
    return {
      start,
      finish() {
        if (finishPending) return finishPending;
        finishPending = Promise.resolve().then(async () => {
          try {
            await capture.finish();
            if (!state.audioFinished || stopped) throw Error(failure || 'unavailable');
            return text;
          } finally { pcm.fill(0); text = ''; finishPending = null; }
        });
        return finishPending;
      },
      cancel
    };
  }
  window.DabarkVoiceInput = {create, supported};
})();
