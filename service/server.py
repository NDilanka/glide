"""Serve bounded proposal streams over private inherited stdin/stdout pipes."""

import argparse
import asyncio
import json
import os
import secrets
import sys
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from language.planner import validate
from language.provider import parse_json_reply

MAX_FRAME = 8192
MAX_SESSIONS = 8
MAX_PENDING = 8
MAX_WORKERS = 2


class Clarify(ValueError):
    pass


async def model_steps(python, model, text):
    env = os.environ.copy()
    env.pop("GLIDE_OPENAI_API_KEY", None)
    # Shield spawn so a cancellation during process creation can still reap it.
    spawn = asyncio.create_task(
        asyncio.create_subprocess_exec(
            python,
            "-I",
            "-B",
            str(ROOT / "service" / "worker.py"),
            model,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            limit=MAX_FRAME,
            env=env,
        )
    )
    try:
        child = await asyncio.shield(spawn)
    except asyncio.CancelledError:
        child = await spawn
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
        await child.wait()
        raise
    try:
        child.stdin.write(json.dumps(text).encode("ascii") + b"\n")
        await child.stdin.drain()
        child.stdin.close()
        while raw := await child.stdout.readline():
            if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
                raise ValueError("Invalid worker frame")
            packet = parse_json_reply(raw.decode("utf-8"))
            if not isinstance(packet, dict) or len(packet) != 1:
                raise ValueError("Invalid worker event")
            if "action" in packet:
                yield packet["action"]
            elif "clarify" in packet and isinstance(packet["clarify"], str):
                raise Clarify(packet["clarify"])
            elif packet.get("done") is True:
                if await child.stdout.readline() or await child.wait() != 0:
                    raise ValueError("Invalid worker termination")
                return
            else:
                raise ValueError("Invalid worker event")
        raise ValueError("Missing worker completion")
    finally:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
        await child.wait()


@dataclass
class Session:
    sequence: int = 0
    queue: deque = field(default_factory=deque)
    active: int | None = None
    job: asyncio.Task | None = None
    runner: asyncio.Task | None = None
    terminal: bool = False


class Server:
    def __init__(self, produce, emit, timeout=120):
        self.produce = produce
        self.emit = emit
        self.timeout = timeout
        self.sessions = {}
        self.workers = asyncio.Semaphore(MAX_WORKERS)

    def command(self, packet):
        if packet == {"op": "open"}:
            if len(self.sessions) >= MAX_SESSIONS:
                raise ValueError("Session limit reached")
            token = secrets.token_hex(16)
            self.sessions[token] = Session()
            self.emit({"event": "opened", "session": token})
            return
        if not isinstance(packet, dict) or not isinstance(packet.get("session"), str):
            raise ValueError("Expected a session command")  # noqa: TRY004 - malformed wire data
        token = packet["session"]
        session = self.sessions.get(token)
        if session is None:
            raise ValueError("Unknown session")
        seq = packet.get("seq")
        if type(seq) is not int or seq != session.sequence + 1:
            raise ValueError("Expected the next sequence number")
        # Even a rejected command consumes its number once authenticated.
        session.sequence = seq
        keys = {"op", "seq", "session"}
        op = packet.get("op")
        if op == "plan" and set(packet) == keys | {"text"}:
            text = packet["text"]
            if (
                not isinstance(text, str)
                or not 1 <= len(text.strip()) <= 640
                or not text.isprintable()
            ):
                raise ValueError("Provide a short printable instruction")
            if len(session.queue) + (session.active is not None) >= MAX_PENDING:
                raise ValueError("Session queue is full")
            session.queue.append((seq, text))
            self.emit({"event": "queued", "session": token, "task": seq})
            if session.runner is None or session.runner.done():
                session.runner = asyncio.create_task(self.drain(token, session))
        elif op == "cancel" and set(packet) == keys | {"task"}:
            task = packet["task"]
            if type(task) is not int:
                raise ValueError("Invalid task")
            if task == session.active and session.job and not session.terminal:
                session.terminal = True
                session.job.cancel()
            else:
                queued = next((x for x in session.queue if x[0] == task), None)
                if queued is None:
                    raise ValueError("Task is no longer pending")
                session.queue.remove(queued)
            self.emit({"event": "cancelled", "session": token, "task": task})
        elif op == "close" and set(packet) == keys:
            if session.active is not None or session.queue:
                raise ValueError("Cancel or finish pending tasks before closing")
            del self.sessions[token]
            self.emit({"event": "closed", "session": token})
        else:
            raise ValueError("Unknown command or fields")

    async def drain(self, token, session):
        while session.queue:
            seq, text = session.queue.popleft()
            session.active = seq
            session.terminal = False
            session.job = asyncio.create_task(self.run_job(token, session, seq, text))
            try:
                await session.job
            except asyncio.CancelledError:
                if asyncio.current_task().cancelling():
                    raise
            finally:
                session.active = session.job = None

    async def run_job(self, token, session, seq, text):
        def send(event, **fields):
            if session.terminal:
                return
            if event in {"complete", "clarify", "failed"}:
                session.terminal = True
            self.emit({"event": event, "session": token, "task": seq, **fields})

        async with self.workers:
            send("started")
            stream = self.produce(text)
            try:
                async with asyncio.timeout(self.timeout):
                    actions = []
                    async for action in stream:
                        validate(action)
                        if action in actions or len(actions) >= 4:
                            raise ValueError("Invalid action sequence")
                        actions.append(action)
                        send("proposal", index=len(actions), action=action)
                    if not actions:
                        raise ValueError("Empty stream")
                    send("complete", count=len(actions))
            except Clarify as exc:
                send("clarify", reason=str(exc))
            except TimeoutError:
                send("failed", reason="Planner deadline expired")
            except (OSError, ValueError, RuntimeError):
                send("failed", reason="Invalid or unavailable local planner")
            finally:
                await stream.aclose()

    async def shutdown(self):
        runners = []
        for session in self.sessions.values():
            session.queue.clear()
            if session.runner and not session.runner.done():
                runners.append(session.runner)
                if session.job and not session.job.cancelling():
                    session.job.cancel()
        await asyncio.gather(*runners, return_exceptions=True)
        self.sessions.clear()


async def serve(args):
    def emit(packet):
        print(json.dumps(packet), flush=True)

    server = Server(
        lambda text: model_steps(args.planner_python, args.model, text), emit
    )
    try:
        while raw := await asyncio.to_thread(sys.stdin.buffer.readline, MAX_FRAME + 1):
            if len(raw) > MAX_FRAME or not raw.endswith(b"\n"):
                emit({"event": "error", "reason": "Invalid frame length or terminator"})
                break
            packet = None
            try:
                packet = parse_json_reply(raw.decode("utf-8"))
                server.command(packet)
            except (ValueError, RecursionError):
                error = {"event": "error", "reason": "Invalid or unavailable command"}
                if isinstance(packet, dict):
                    if (
                        isinstance(packet.get("session"), str)
                        and packet["session"] in server.sessions
                    ):
                        error["session"] = packet["session"]
                    if type(packet.get("seq")) is int:
                        error["seq"] = packet["seq"]
                emit(error)
    finally:
        await server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--planner-python", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    args.planner_python = args.planner_python.absolute()
    args.model = args.model.resolve()
    asyncio.run(serve(args))


if __name__ == "__main__":
    main()
