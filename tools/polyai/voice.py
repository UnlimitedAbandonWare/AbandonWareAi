"""Bounded, full-duplex local microphone and speaker transport."""

import asyncio
from threading import Lock

from realtime import FRAME_SAMPLES, RATE, PolyError, append_audio, audio_delta, receive


def check_device_library():
    try:
        import sounddevice
    except (ImportError, OSError):
        raise PolyError("audio_dependency_missing") from None
    return sounddevice


def device_input_rate():
    device = check_device_library()
    try:
        default_input = device.query_devices(kind="input")
    except (device.PortAudioError, ValueError):
        raise PolyError("default_microphone_unavailable") from None
    try:
        device.check_output_settings(samplerate=RATE, channels=1, dtype="int16")
    except (device.PortAudioError, ValueError):
        raise PolyError("default_speaker_unsupported") from None

    for rate in dict.fromkeys((RATE, 16000, int(default_input["default_samplerate"]))):
        if rate < 8000 or rate % 50:
            continue
        try:
            device.check_input_settings(samplerate=rate, channels=1, dtype="int16")
        except (device.PortAudioError, ValueError):
            continue
        return rate
    raise PolyError("default_microphone_unsupported")


async def conversation(socket, seconds, input_rate):
    device = check_device_library()
    loop = asyncio.get_running_loop()
    captured = asyncio.Queue(maxsize=10)
    playback = bytearray()
    playback_lock = Lock()
    overflow = asyncio.Event()
    audio_bytes = input_frames = replies = interruptions = 0

    def offer(frame):
        if captured.full():
            overflow.set()
        else:
            captured.put_nowait(frame)

    def mic(data, _frames, _time, status):
        if status.input_overflow:
            loop.call_soon_threadsafe(overflow.set)
        loop.call_soon_threadsafe(offer, bytes(data))

    def speaker(data, _frames, _time, _status):
        nonlocal audio_bytes
        with playback_lock:
            count = min(len(data), len(playback))
            data[:count] = playback[:count]
            del playback[:count]
            audio_bytes += count
        data[count:] = bytes(len(data) - count)

    async def upstream():
        nonlocal input_frames
        while not overflow.is_set():
            await append_audio(socket, await captured.get())
            input_frames += 1
        raise PolyError("microphone_overrun")

    async def downstream():
        nonlocal replies, interruptions
        while True:
            event = await receive(socket)
            kind = event["type"]
            if kind == "response.output_audio.delta":
                pcm = audio_delta(event)
                with playback_lock:
                    if len(playback) + len(pcm) > RATE * 2:
                        raise PolyError("playback_overrun")
                    playback.extend(pcm)
            elif kind == "response.done":
                response = event.get("response")
                status = response.get("status") if isinstance(response, dict) else None
                if status == "completed":
                    replies += 1
                elif status == "cancelled":
                    with playback_lock:
                        playback.clear()
                    interruptions += 1
                else:
                    raise PolyError("response_not_completed")

    try:
        with device.RawInputStream(
            samplerate=input_rate, blocksize=input_rate // 50, channels=1, dtype="int16", callback=mic,
        ), device.RawOutputStream(
            samplerate=RATE, blocksize=FRAME_SAMPLES, channels=1, dtype="int16", callback=speaker,
        ):
            tasks = {asyncio.create_task(upstream()), asyncio.create_task(downstream())}
            try:
                done, _ = await asyncio.wait(tasks, timeout=seconds, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except (device.PortAudioError, OSError, ValueError):
        raise PolyError("audio_device_failed") from None
    if not input_frames or not replies or not audio_bytes:
        raise PolyError("voice_turn_not_observed")
    return {"status": "ok", "authenticated": True, "inputFrames": input_frames,
            "replies": replies, "audioBytes": audio_bytes, "interruptions": interruptions}
