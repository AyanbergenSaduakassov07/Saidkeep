"""Low-latency live captions with Google Cloud Speech-to-Text v2."""

from __future__ import annotations

import asyncio
import logging
import os
import string
from collections.abc import AsyncIterator
from dataclasses import dataclass

from ..ai.router import enforce_installation
from ..meetings.egress_log import CallRecord, logged_call
from .asr import _END, BYTES_PER_MS, SAMPLE_RATE, _QueueASR
from .languages import codes
from .types import AsrEvent

logger = logging.getLogger(__name__)

MODEL = "chirp_3"
STREAM_SECONDS = 290  # Leave time to drain final results before Google's five-minute limit.
STREAM_AUDIO_BYTES = STREAM_SECONDS * 1000 * BYTES_PER_MS
OVERLAP_BYTES = 1000 * BYTES_PER_MS
REQUEST_BYTES = 12_800  # Keep audio messages below the API's 15 KB limit.
MAX_PENDING_CHUNKS = 128
OVERLAP_WORDS = 32
IDLE_SECONDS = 5  # Google ends a stream that gets no audio for ~10 s; half-close first, reopen on next audio.


def _google_client(endpoint: str) -> tuple:
    try:
        from google.api_core import exceptions
        from google.auth.exceptions import DefaultCredentialsError
        from google.cloud import speech_v2
    except ImportError as exc:
        raise RuntimeError("Google Chirp 3 live ASR requires google-cloud-speech") from exc

    try:
        client = speech_v2.SpeechAsyncClient(client_options={"api_endpoint": endpoint})
    except DefaultCredentialsError as exc:
        raise RuntimeError("Could not load Google credentials from GOOGLE_APPLICATION_CREDENTIALS") from exc
    return (
        client,
        speech_v2.StreamingRecognizeRequest,
        (ConnectionError, exceptions.ServiceUnavailable, exceptions.DeadlineExceeded, exceptions.InternalServerError),
    )


def _fold(word: str) -> str:
    return word.casefold().strip(string.punctuation)


@dataclass
class _Stream:
    origin_bytes: int
    end_bytes: int
    result_start_ms: int
    dropped_bytes: int = 0
    accepting: bool = True
    input_finished: bool = False


class GoogleChirpASR(_QueueASR):
    name = "google"

    def __init__(self) -> None:
        super().__init__()
        self._audio: asyncio.Queue[bytes] = asyncio.Queue(maxsize=MAX_PENDING_CHUNKS)
        self._ready = asyncio.Event()
        self._history = bytearray()
        self._sent_bytes = 0
        self._final_ms = 0
        self._final_words: list[str] = []
        self._dropped_bytes = 0
        self._dropping = False
        self._closed = False
        self._worker: asyncio.Task | None = None
        self._failure: Exception | None = None

    async def start(self, *, language: str | None) -> None:
        project = os.environ.get("GOOGLE_CLOUD_PROJECT")
        if not project:
            raise RuntimeError("GOOGLE_CLOUD_PROJECT is required for Google Chirp 3 live ASR")
        if not os.environ.get("GOOGLE_APPLICATION_CREDENTIALS"):
            raise RuntimeError("GOOGLE_APPLICATION_CREDENTIALS is required for Google Chirp 3 live ASR")
        await super().start(language=language)
        location = os.environ.get("SAIDKEEP_LIVE_GOOGLE_LOCATION") or "us"
        recognizer = os.environ.get("SAIDKEEP_LIVE_GOOGLE_RECOGNIZER") or "_"
        self._endpoint = "speech.googleapis.com" if location == "global" else f"{location}-speech.googleapis.com"
        enforce_installation(self._endpoint)  # Google credential discovery can use the network.
        self._client, self._request, self._transient = _google_client(self._endpoint)
        self._config = self._request(
            recognizer=f"projects/{project}/locations/{location}/recognizers/{recognizer}",
            streaming_config={
                "config": {
                    "model": MODEL,
                    "language_codes": [language or "auto"],
                    "explicit_decoding_config": {
                        "encoding": "LINEAR16",
                        "sample_rate_hertz": SAMPLE_RATE,
                        "audio_channel_count": 1,
                    },
                },
                "streaming_features": {"interim_results": True},
            },
        )
        self._worker = asyncio.create_task(self._run())

    async def send(self, pcm16: bytes) -> None:
        if self._closed:
            return
        chunks = (len(pcm16) + REQUEST_BYTES - 1) // REQUEST_BYTES
        if chunks > self._audio.maxsize - self._audio.qsize():
            if not self._dropping:
                logger.warning("live: Google recognizer is behind, dropping audio")
            self._dropping = True
            self._dropped_bytes += len(pcm16)  # keeps later timestamps aligned with the real audio
            return
        self._dropping = False
        for offset in range(0, len(pcm16), REQUEST_BYTES):
            self._audio.put_nowait(pcm16[offset : offset + REQUEST_BYTES])
        self._ready.set()

    async def close(self) -> None:
        self._closed = True
        self._ready.set()
        if self._worker is None:
            self._events.put_nowait(_END)

    def abort(self) -> None:
        if self._worker is not None:
            self._worker.cancel()

    async def events(self) -> AsyncIterator[AsrEvent]:
        async for event in super().events():
            yield event
        if self._failure is not None:
            raise RuntimeError("Google Chirp 3 live recognition failed") from self._failure

    async def _wait_for_audio(self) -> bool:
        while self._audio.empty() and not self._closed:
            self._ready.clear()
            await self._ready.wait()
        return not self._audio.empty()

    async def _requests(self, stream: _Stream, replay: bytes, audit: CallRecord) -> AsyncIterator:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + STREAM_SECONDS
        yield self._config
        for offset in range(0, len(replay), REQUEST_BYTES):
            chunk = replay[offset : offset + REQUEST_BYTES]
            stream.end_bytes += len(chunk)
            audit.items_sent += 1
            yield self._request(audio=chunk)

        cycle_start = self._sent_bytes
        while stream.accepting and self._sent_bytes - cycle_start < STREAM_AUDIO_BYTES and loop.time() < deadline:
            try:
                async with asyncio.timeout_at(min(deadline, loop.time() + IDLE_SECONDS)):
                    available = await self._wait_for_audio()
            except TimeoutError:
                break
            if not available or not stream.accepting:
                break
            chunk = self._audio.get_nowait()
            self._sent_bytes += len(chunk)
            stream.end_bytes += len(chunk)
            self._history.extend(chunk)
            del self._history[:-OVERLAP_BYTES]
            audit.items_sent += 1
            yield self._request(audio=chunk)
        stream.input_finished = True

    def _emit(self, result, stream: _Stream, prior_final_ms: int) -> None:
        if not result.alternatives or not (text := result.alternatives[0].transcript.strip()):
            return
        result_start_ms = stream.result_start_ms
        if "result_end_offset" in result:
            gap_ms = (self._dropped_bytes - stream.dropped_bytes) // BYTES_PER_MS
            end_ms = (
                stream.origin_bytes // BYTES_PER_MS + round(result.result_end_offset.total_seconds() * 1000) + gap_ms
            )
        else:
            end_ms = stream.end_bytes // BYTES_PER_MS
        if result.is_final:
            stream.result_start_ms = max(result_start_ms, end_ms)
        if result_start_ms < prior_final_ms:
            if end_ms <= prior_final_ms:
                return  # This result only covers audio already finalized by the previous stream.
            text = self._trim_overlap(text)
            if not text:
                return
        start_ms = max(result_start_ms, self._final_ms)
        end_ms = max(start_ms, end_ms)
        if result.is_final:
            self._final_ms = end_ms
            self._final_words = (self._final_words + [_fold(w) for w in text.split()])[-OVERLAP_WORDS:]
        language = result.language_code or self.language
        if language and language not in codes() and (base := language.split("-", 1)[0]) in codes():
            language = base
        self._events.put_nowait(AsrEvent("final" if result.is_final else "partial", text, start_ms, end_ms, language))

    def _trim_overlap(self, text: str) -> str:
        words = text.split()
        folded = [_fold(w) for w in words]
        for count in range(min(len(words), len(self._final_words)), 0, -1):
            if self._final_words[-count:] == folded[:count]:
                return " ".join(words[count:])
        return text

    async def _stream(self) -> None:
        replay = bytes(self._history)
        origin = self._sent_bytes + self._dropped_bytes - len(replay)
        stream = _Stream(origin, origin, origin // BYTES_PER_MS, self._dropped_bytes)
        prior_final_ms = self._final_ms
        with logged_call(
            self.name, "streaming_recognize", model=MODEL, endpoint_host=self._endpoint, task="live_asr"
        ) as audit:
            audit.redaction_enabled = False  # Raw PCM is sent as captured.
            responses = None
            try:
                responses = await self._client.streaming_recognize(
                    requests=self._requests(stream, replay, audit), retry=None, timeout=300
                )
                async for response in responses:
                    for result in response.results:
                        self._emit(result, stream, prior_final_ms)
                if not stream.input_finished:
                    raise ConnectionError("Google Chirp 3 closed the stream before the audio input ended")
            except asyncio.CancelledError:
                audit.succeeded = False
                audit.error = "CancelledError"
                raise
            finally:
                stream.accepting = False
                if cancel := getattr(responses, "cancel", None):
                    cancel()

    async def _run(self) -> None:
        retrying = False
        try:
            while retrying or await self._wait_for_audio():
                try:
                    await self._stream()
                except self._transient:
                    if retrying:
                        raise
                    logger.warning("live: Google Chirp 3 stream interrupted, reconnecting once")
                    retrying = True
                else:
                    retrying = False
        except Exception as exc:  # Deliver worker failures through the session's caption consumer.
            self._failure = exc
            logger.exception("live: Google Chirp 3 transcription failed")
        finally:
            self._closed = True
            try:
                await self._client.transport.close()
            finally:
                self._events.put_nowait(_END)
