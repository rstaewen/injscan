"""A judge worker that speaks the real protocol without a model. Behavior is picked by argv[1]:

    p=0.83      answer every request with that probability
    stall       answer the handshake, then never answer a request
    die         answer the handshake, then exit on the first request
    noready     never answer the handshake
    echo        answer with the request text in the reply (the client must not pass it on)
"""

import json
import sys
import time

from injscan import judge_worker

mode = sys.argv[1]

if mode == "noready":
    time.sleep(60)
elif mode.startswith("p="):
    judge_worker.serve(lambda text: float(mode[2:]), sys.stdin, sys.stdout)
elif mode.startswith("error="):
    err = type(mode[6:], (Exception,), {})

    def boom(text):
        raise err()

    judge_worker.serve(boom, sys.stdin, sys.stdout)
elif mode == "stall":
    judge_worker.serve(lambda text: time.sleep(60) or 0.0, sys.stdin, sys.stdout)
elif mode == "die":
    judge_worker.serve(lambda text: sys.exit(3), sys.stdin, sys.stdout)
elif mode == "echo":
    sys.stdout.write(json.dumps({"ready": True}) + "\n")
    sys.stdout.flush()
    for line in sys.stdin:
        sys.stdout.write(json.dumps({"p_yes": 0.1, "text": json.loads(line)["text"]}) + "\n")
        sys.stdout.flush()
