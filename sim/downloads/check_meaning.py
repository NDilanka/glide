"""Compare literal matching and local model suggestions on generated metadata."""

import argparse
import hashlib
import json
from pathlib import Path
from time import monotonic
from language.planner import MODEL_SHA

from .guidance import interpret
from .meaning import choose
from .supervisor import Artifact

DIGEST="1847d49ff5ee9d070fb913cebf667d3dc1844018d4e20203b20c42a58306dd99"


def check(model):
    raw=Path(__file__).with_name("description_cases.json").read_bytes().replace(b"\r\n",b"\n")
    if hashlib.sha256(raw).hexdigest()!=DIGEST:
        raise ValueError("The semantic search benchmark changed.")
    fixture=json.loads(raw)
    layouts={name:tuple(Artifact(**row,sha256="a"*64,size=5) for row in spec["rows"])
        for name,spec in fixture["layouts"].items()}
    stages=("literal","first","agree","checked")
    scores={n:{"correct":0,"wrong":0,"miss":0,"control_refused":0,"control_suggestion":0} for n in stages}
    details=[]
    for case in fixture["cases"]:
        rows=layouts[case["layout"]]
        names=tuple(row.filename for row in rows)
        query=case["text"]
        _, literal = interpret(query,rows)
        found={"literal":literal.filename if literal else None}
        start=monotonic()
        found["checked"]=choose(model,query,names,diagnostic=found)
        obs={"id":case["id"],"elapsed_ms":round((monotonic()-start)*1000)}
        for stage in stages:
            name=found.get(stage)
            actual=next((row.key for row in rows if row.filename==name),None)
            obs[stage]=actual
            expected=case["expected"]["key"]
            if expected is None:
                bucket="control_suggestion" if actual else "control_refused"
            elif actual is None:
                bucket="miss"
            else:
                bucket="correct" if actual==expected else "wrong"
            scores[stage][bucket]+=1
        details.append(obs)
    return {"synthetic":True,"offline":True,"read_only":True,"fixture_sha256":DIGEST,
        "model_sha256":MODEL_SHA,"trials":len(details),"summary":scores,"details":details}

if __name__=="__main__":
    from language.planner import LocalModel
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model",required=True,type=Path)
    args=parser.parse_args()
    print(json.dumps(check(LocalModel(args.model,threads=1)),indent=2))
