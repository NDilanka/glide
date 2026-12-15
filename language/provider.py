"""Text-only model transport and strict JSON decoding for Glide planners."""

import errno
import http.client
import ipaddress
import json
import math
import queue
import re
import socket
import threading
import time
from contextlib import closing, suppress
from urllib.parse import urlsplit

_MAX_REPLY = 16_384
_MAX_STREAM = 262_144
_TRANSIENT_NETWORK_ERRORS = {errno.ENETDOWN, errno.ENETUNREACH, errno.EHOSTUNREACH}


class Refuse(ValueError):
    pass


class TransportUnavailable(Refuse):
    """A connection failure before receiving any response bytes."""


def check_stop(stop):
    if stop is not None and stop.is_set():
        raise InterruptedError("Stopped")


def parse_json_reply(raw):
    def unique_members(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON member")
            result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError("Invalid JSON constant")

    def finite_number(value):
        result = float(value)
        if not math.isfinite(result):
            raise ValueError("Invalid JSON number")
        return result

    try:
        if not isinstance(raw, (str, bytes)) or len(raw) > _MAX_REPLY:
            raise ValueError("Invalid reply size")
        return json.loads(
            raw,
            object_pairs_hook=unique_members,
            parse_constant=invalid_constant,
            parse_float=finite_number,
        )
    except (ValueError, RecursionError) as error:
        raise Refuse("Invalid JSON model reply") from error


def _endpoint(base_url, allow_hosted):
    try:
        if not base_url.isascii() or re.search(r"[\s\\]|[^ -~]", base_url):
            raise ValueError
        url = urlsplit(base_url)
        host, port = url.hostname, url.port
        if (
            not host
            or url.username is not None
            or "?" in base_url
            or "#" in base_url
            or not re.fullmatch(r"(?:/[\w.~-]+)*/?", url.path, re.ASCII)
            or any(part in {".", ".."} for part in url.path.split("/"))
            or port == 0
        ):
            raise ValueError
    except (AttributeError, ValueError):
        raise ValueError("Use a valid chat API base URL without credentials or a query") from None

    with suppress(ValueError):
        address = ipaddress.ip_address(host)
        if address.is_loopback and url.scheme in {"http", "https"}:
            return url.scheme, host, port, url.path.rstrip("/") + "/chat/completions"
    if url.scheme != "https" or not allow_hosted:
        raise ValueError("Use a numeric loopback address or explicitly enable hosted HTTPS")
    return url.scheme, host, port, url.path.rstrip("/") + "/chat/completions"


def _events(response):
    data = []
    read_bytes = 0
    while line := response.readline(_MAX_REPLY + 1):
        read_bytes += len(line)
        if len(line) > _MAX_REPLY or read_bytes > _MAX_STREAM:
            raise Refuse("Model response exceeded its size limit")
        line = line.rstrip(b"\r\n")
        if not line:
            if data:
                yield b"\n".join(data)
                data.clear()
            continue
        field, separator, value = line.partition(b":")
        if field == b"event" and value.strip() == b"error":
            raise Refuse("Model provider reported an error")
        if field == b"data" and separator:
            data.append(value.removeprefix(b" "))


def _reply(response):
    parts = []
    size = 0
    finished = False
    for raw in _events(response):
        if raw == b"[DONE]":
            if finished and parts and (text := "".join(parts).strip()):
                return text
            break
        try:
            event = parse_json_reply(raw.decode("utf-8"))
        except UnicodeError:
            raise Refuse("Invalid model stream encoding") from None
        if not isinstance(event, dict) or "error" in event:
            raise Refuse("Model provider reported an error")
        choices = event.get("choices")
        if choices == [] and finished and isinstance(event.get("usage"), dict):
            continue
        if finished or not isinstance(choices, list) or len(choices) != 1:
            raise Refuse("Unexpected model stream choices")
        choice = choices[0]
        if (
            not isinstance(choice, dict)
            or type(choice.get("index")) is not int
            or choice["index"] != 0
            or not isinstance(delta := choice.get("delta"), dict)
            or delta.get("role") not in (None, "assistant")
            or any(delta.get(key) is not None for key in ("tool_calls", "function_call", "refusal", "audio"))
        ):
            raise Refuse("Expected a text-only model response")
        content = delta.get("content")
        if content is not None:
            if not isinstance(content, str):
                raise Refuse("Expected a text-only model response")
            try:
                size += len(content.encode("utf-8"))
            except UnicodeError:
                raise Refuse("Invalid model stream encoding") from None
            if size > _MAX_REPLY:
                raise Refuse("Model reply exceeded its size limit")
            parts.append(content)
        reason = choice.get("finish_reason")
        if reason is not None and reason != "stop":
            raise Refuse("Incomplete model reply")
        finished = reason == "stop"
    raise Refuse("Incomplete model stream")


class OpenAIChatModel:
    """OpenAI-compatible chat over direct HTTP, with no tool definitions."""

    def __init__(self, base_url, model, *, allow_hosted=False, api_key=None, timeout=45):
        self.endpoint = _endpoint(base_url, allow_hosted)
        if not isinstance(model, str) or not model.strip() or not model.isprintable() or len(model) > 256:
            raise ValueError("Provide a chat model identifier")
        if api_key is not None and not re.fullmatch(r"[!-~]{1,4096}", api_key):
            raise ValueError("Invalid model API key format")
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("Provide a positive model timeout")
        self.model = model
        self._api_key = api_key
        self.timeout = timeout

    def infer(self, system, request, grammar, limit, *, stop=None):
        return self._chat(system, request, limit, stop)

    def generate_json(self, system, request, *, grammar, limit=256, stop=None):
        raw = self._chat(system + "\nReturn a single JSON object.", request, limit, stop, json_object=True)
        result = parse_json_reply(raw)
        check_stop(stop)
        if not isinstance(result, dict):
            raise Refuse("Expected a JSON model object")
        return result

    def _chat(self, system, request, limit, stop, *, json_object=False):
        check_stop(stop)
        if type(limit) is not int or not 1 <= limit <= 1024:
            raise Refuse("Invalid model token limit")
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": request},
            ],
            "max_tokens": limit,
            "temperature": 0,
            "stream": True,
        }
        if json_object:
            payload["response_format"] = {"type": "json_object"}
        body = json.dumps(payload, ensure_ascii=True).encode("ascii")
        if len(body) > 49_152:
            raise Refuse("Model request exceeded its size limit")
        headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
        if self._api_key is not None:
            headers["Authorization"] = "Bearer " + self._api_key
        scheme, host, port, path = self.endpoint
        connect = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
        result = queue.Queue(maxsize=1)
        abandon = threading.Event()
        response_started = threading.Event()
        # Retain the socket after HTTPResponse takes ownership of the stream.
        sockets = []

        class ObservedResponse(http.client.HTTPResponse):
            def begin(self):
                # Once any response arrives, a timeout could hide a refusal or
                # malformed response. Keep it ineligible for local fallback.
                if self.fp.peek(1):
                    response_started.set()
                super().begin()

        def run():
            try:
                with closing(connect(host, port, timeout=self.timeout)) as connection:
                    connection.response_class = ObservedResponse
                    connection.connect()
                    sockets.append(connection.sock)
                    if abandon.is_set():
                        return
                    connection.request("POST", path, body, headers)
                    with connection.getresponse() as response:
                        if response.status != 200:
                            raise Refuse(f"Model endpoint returned HTTP {response.status}")
                        if response.headers.get_content_type() != "text/event-stream":
                            raise Refuse("Expected a streaming model response")
                        answer = _reply(response)
            except Refuse as error:
                answer = error
            except OSError as error:
                transient = isinstance(error, (ConnectionError, TimeoutError)) or (
                    error.errno in _TRANSIENT_NETWORK_ERRORS
                )
                failure = (
                    TransportUnavailable
                    if transient and not response_started.is_set()
                    else Refuse
                )
                answer = failure("Model connection failed or timed out")
            except (http.client.HTTPException, ValueError):
                answer = Refuse("Invalid model HTTP response")
            result.put(answer)

        deadline = time.monotonic() + self.timeout
        threading.Thread(target=run, daemon=True).start()
        try:
            while True:
                check_stop(stop)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    try:
                        answer = result.get_nowait()
                    except queue.Empty:
                        failure = Refuse if response_started.is_set() else TransportUnavailable
                        raise failure("Model request timed out") from None
                    check_stop(stop)
                    if isinstance(answer, Refuse):
                        raise answer
                    raise Refuse("Model request timed out")
                try:
                    answer = result.get(timeout=min(0.05, remaining))
                except queue.Empty:
                    continue
                check_stop(stop)
                if isinstance(answer, Refuse):
                    raise answer
                return answer
        finally:
            abandon.set()
            if sockets:
                with suppress(OSError):
                    sockets[0].shutdown(socket.SHUT_RDWR)
