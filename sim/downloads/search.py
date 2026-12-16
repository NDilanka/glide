"""Cancellable local search. A child can return only a candidate name index."""

import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from time import monotonic

ROOT = Path(__file__).resolve().parents[2]
if not __package__:
    sys.path.insert(0, str(ROOT))

from sim.downloads.meaning import accepted, choose


def worker():
    from language.planner import LocalModel

    query, names = json.loads(sys.stdin.buffer.read(16384))
    names = tuple(names)
    if not accepted(query, names):
        raise ValueError("Search unavailable")
    result = choose(LocalModel(sys.argv[1]),query,names)
    print(names.index(result) if result in names else -1)


def _infer(python, model, query, names, stop):
    if stop.is_set() or not accepted(query,names):
        return None
    payload=json.dumps([query,names],ensure_ascii=False).encode("utf8")
    environment = {k: v for k,v in os.environ.items()
        if k not in ("OPENAI_API_KEY","GLIDE_OPENAI_API_KEY")}
    command=[str(python),"-I","-B",str(Path(__file__).resolve()),str(model)]
    start=monotonic()
    with subprocess.Popen(command,cwd=ROOT,stdin=subprocess.PIPE,stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,env=environment,
            creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as child:
        try:
            while not stop.is_set() and monotonic()-start<30:
                try:
                    data,_=child.communicate(input=payload,timeout=0.1)
                except subprocess.TimeoutExpired:
                    payload=None
                    continue
                if child.returncode!=0:
                    raise ValueError("Local file search unavailable.")
                if not stop.is_set():
                    for index, name in enumerate(names):
                        if data.strip()==str(index).encode("ascii"):
                            return name
                return None
        finally:
            if child.poll() is None:
                child.kill()
                child.communicate()
    return None


class Search:
    """One revocable description at a time. No file bodies, paths or approvals."""

    def __init__(self, python, model, *, infer=_infer):
        self._python=python
        self._model=model
        self._infer=infer
        self._pool=ThreadPoolExecutor(max_workers=1, thread_name_prefix="glide-filename-search")
        self._job=None
        self._stop=Event()

    def cancel(self):
        self._stop.set()
        if self._job:
            self._job.cancel()
            self._job=None

    def close(self):
        self.cancel()
        self._pool.shutdown(wait=True,cancel_futures=True)

    @staticmethod
    def _binding(state, rows):
        return (state["g"], state["folder"], state["text"], tuple(sorted(rows,key=lambda r:r.key)))

    def tick(self, state, rows):
        if state["task"]=="describe":
            self.cancel()
            names=tuple(r.filename for r in rows)
            text=state["text"]
            if not accepted(text,names):
                raise ValueError("Describe one file by topic, without any other action.")
            self._reference=self._binding(state,rows)
            self._stop=Event()
            self._job=self._pool.submit(self._infer,self._python,self._model,text,names,self._stop)
        if not self._job:
            return None
        if state["stage"]!="reading" or self._binding(state,rows)!=self._reference:
            self.cancel()
            raise ValueError("Search changed. Describe the file again.")
        if not self._job.done():
            return None
        job,self._job=self._job,None
        try:
            name=job.result()
        except (OSError, ValueError, subprocess.SubprocessError):
            raise ValueError("Local search unavailable. Try using a file name.") from None
        matches=[row for row in rows if row.filename==name]
        if len(matches)!=1:
            raise ValueError("No single clear match. Try a different description or file name.")
        return matches[0]


if __name__=="__main__":
    worker()
