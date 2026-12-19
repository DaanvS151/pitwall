"""Real-use test for a local engine (OpenAI-compatible), as Pitwall uses it. Run on WORKSTATION:
    python realuse_test.py --label NAME --url http://127.0.0.1:8890/v1 --model ID --think-off kwargs|effort [--key-file F]

1. Chat A, first message: an ~18K-token document + a question (cold read).
2. A title request in between (what Open WebUI sends after the first reply).
3. Chat A, follow-up  <- the case that suffers when the engine forgets chat A.
3b. Chat A again with nothing in between (a single chat).
4. Chat B, first message: a different ~10K-token document (another user / another chat).
5. Back to chat A (another follow-up), 6. back to chat B.
7. A picture question (vision), answer checked.
Prints time-to-first-token (TTFT) for each step; answers are checked against the documents.
Results to results/<label>-realuse.json."""
import argparse, base64, json, os, random, time, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
a = argparse.ArgumentParser()
a.add_argument("--label", required=True); a.add_argument("--url", required=True); a.add_argument("--model")
a.add_argument("--think-off", choices=["kwargs", "effort"], default="kwargs"); a.add_argument("--key-file")
a.add_argument("--image", default=os.path.join(HERE, "vision-test.png"))
args = a.parse_args()
KEY = open(args.key_file).read().strip() if args.key_file and os.path.exists(args.key_file) else None


def doc(seed, n):
    r = random.Random(seed)
    cities = ["Pretoria", "Durban", "Polokwane", "Kimberley", "Mbombela", "Gqeberha", "Bloemfontein", "George"]
    fruit = ["marula", "mango", "litchi", "avocado", "orange", "guava", "pear", "plum"]
    rows = [f"Line {i}: the {r.choice(cities)} depot holds {r.randint(10, 999)} crates of {r.choice(fruit)}, "
            f"checked by inspector {r.choice(['Mokoena', 'Naidoo', 'van Wyk', 'Dlamini', 'Botha'])} on {r.randint(1, 28)} November."
            for i in range(1, n + 1)]
    return rows


def chat(messages, max_tokens=60):
    body = {"model": args.model or "local", "messages": messages, "max_tokens": max_tokens, "stream": True,
            "temperature": 0.2}
    if args.think_off == "effort":
        body["reasoning_effort"] = "off"
    body["chat_template_kwargs"] = {"enable_thinking": False}
    req = urllib.request.Request(args.url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          **({"Authorization": f"Bearer {KEY}"} if KEY else {})})
    t0 = time.time(); first = None; text = ""
    with urllib.request.urlopen(req, timeout=900) as resp:
        for raw in resp:
            line = raw.decode("utf-8", "replace").strip()
            if not line.startswith("data:") or line == "data: [DONE]":
                continue
            try:
                d = json.loads(line[5:])
            except ValueError:
                continue
            for ch in d.get("choices") or []:
                piece = (ch.get("delta") or {}).get("content") or ""
                if piece and first is None:
                    first = time.time()
                text += piece
    return text.strip(), round((first or time.time()) - t0, 2), round(time.time() - t0, 2)


A, B = doc(7, 700), doc(11, 380)
sysmsg = {"role": "system", "content": "You answer questions about the document the user gives you. Quote the line asked for, nothing else."}
res = {"label": args.label, "steps": []}


def step(name, messages, expect=None, max_tokens=60):
    text, ttft, total = chat(messages, max_tokens)
    ok = None if expect is None else (expect.lower() in text.lower())
    res["steps"].append({"step": name, "ttft_s": ttft, "total_s": total, "ok": ok})
    print(f"  {name:38} TTFT {ttft:6.2f}s  total {total:6.2f}s" + ("" if ok is None else f"  answer {'OK' if ok else 'WRONG'}"), flush=True)
    return text


qa = [m for m in [sysmsg, {"role": "user", "content": "\n".join(A) + "\n\nWhat does line 17 say?"}]]
a1 = step("1 chat A, first message (cold)", qa, expect=A[16].split(": ", 1)[1][:25])
step("2 title request in between", [{"role": "user", "content": "Write a 3-5 word title for a chat that starts: "
                                     + A[0][:200]}], max_tokens=16)
qa += [{"role": "assistant", "content": a1}, {"role": "user", "content": "And line 18?"}]
a2 = step("3 chat A follow-up after the title", qa, expect=A[17].split(": ", 1)[1][:25])
qa += [{"role": "assistant", "content": a2}, {"role": "user", "content": "And line 19?"}]
a2 = step("3b chat A again, nothing in between", qa, expect=A[18].split(": ", 1)[1][:25])
qb = [sysmsg, {"role": "user", "content": "\n".join(B) + "\n\nWhat does line 5 say?"}]
b1 = step("4 chat B, first message (cold)", qb, expect=B[4].split(": ", 1)[1][:25])
qa += [{"role": "assistant", "content": a2}, {"role": "user", "content": "And line 16?"}]
step("5 back to chat A", qa, expect=A[15].split(": ", 1)[1][:25])
qb += [{"role": "assistant", "content": b1}, {"role": "user", "content": "And line 6?"}]
step("6 back to chat B", qb, expect=B[5].split(": ", 1)[1][:25])
if os.path.exists(args.image):
    img = base64.b64encode(open(args.image, "rb").read()).decode()
    step("7 picture question", [{"role": "user", "content": [
        {"type": "text", "text": "What amount is written in this picture, and what shape and colour is drawn? One line."},
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}}]}], expect="9,450", max_tokens=40)
os.makedirs(os.path.join(HERE, "results"), exist_ok=True)
json.dump(res, open(os.path.join(HERE, "results", f"{args.label}-realuse.json"), "w"), indent=1)
