"""Fake Groq server + fake GOV.UK / web fetches, shared by the tests and the demo server. No live API call is ever made."""
import os, sys, json, re, time
from fractions import Fraction as F
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import httpx, groq, requests
from app import core

REQ = []                                       # every request the fake Groq server received
HF_REQ = []                                    # every request the fake Hugging Face router received
MISTRAL_REQ = []                               # every request the fake Mistral API received
NVIDIA_REQ = []                                # every request the fake NVIDIA NIM API received
MODE = {"fail_daily": False, "hf_fail": False, "hf_402": False}
def groq_handler(req: httpx.Request):
    b = json.loads(req.content); REQ.append(b)
    if MODE["fail_daily"]: return httpx.Response(429, json={"error": {"message": "Rate limit reached ... on tokens per day (TPD): Limit 200000", "type": "x"}})
    return httpx.Response(200, json=answer(b))

def answer(b):
    """Shared brain of the fake model: returns a chat-completions payload."""
    user = b["messages"][-1]["content"]
    def ok(content): return {"id": "x", "object": "chat.completion", "created": 0, "model": b["model"], "usage": {"total_tokens": 120},
                             "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}]}
    if "tools" in b: return ok("Findings.\nSOURCE: NCETM | https://www.ncetm.org.uk/fractions\nSOURCE: Oak | https://www.thenational.academy/y8")
    if "original MCQs" in user:
        sid = re.search(r"(?:Curriculum statement id|Objective id): (\S+)", user).group(1); n = int(re.search(r"Write (\d+)", user).group(1)); maths = "Year group:" in user
        bt = re.search(r"Batch (\d+) of", user); off = int(bt.group(1)) * 10 if bt else 0
        qs = []
        for k in range(n):
            a = 2 + k + off + (sum(map(ord, sid)) % 7) * 6; bb = a + 1; good = str(F(1, a) + F(1, bb))
            if maths:
                opts = [good, f"1/{a*bb+1}", f"2/{a+bb}", f"3/{a*bb+5}"]
                if k % 3 == 2: opts[0], opts[1] = opts[1], opts[0]                    # every 3rd question has a WRONG key on purpose
                qs.append({"stem": f"{sid} q{k+off}: work out 1/{a} + 1/{bb} \u2011 non\u2011breaking hyphen", "options": [{"text": t, "rationale": "why"} for t in opts], "computation": f"1/{a} + 1/{bb}",
                           "explanation": f"1/{a} + 1/{bb} = {opts[0]}", "curriculum_statement_id": sid, "evidence_chunk_ids": [], "difficulty": "Medium"})
            else:
                w = ["mitochondria","chloroplast","enzyme","membrane","glucose","oxygen","nucleus","ribosome","vacuole","cytoplasm","osmosis","diffusion","protein","carbon","stomata","xylem","phloem","lipid","starch","chlorophyll"][(k + off) % 20]
                qs.append({"stem": f"What does the {w} do in a re\u2011usable living cell, for question {k+off}?" + (" <img src=x onerror=window.__xss=1><script>window.__xss=2</script>" if k == 0 else ""), "options": [{"text": f"Correct fact {k+off}", "rationale": "right"}, {"text": f"Wrong idea {k+off} a", "rationale": "m1"},
                           {"text": f"Wrong idea {k+off} b", "rationale": "m2"}, {"text": f"Wrong idea {k+off} c", "rationale": "m3"}], "computation": None,
                           "explanation": f"Because. Correct fact {k+off}", "curriculum_statement_id": sid, "evidence_chunk_ids": [], "difficulty": "Medium"})
        return ok(json.dumps({"questions": qs}))
    if "Review these questions" in user:                                        # second reviewer: s1 fails, s2 is doubtful, s3 passes with an INVENTED quote, the rest pass
        items = json.loads(user[user.index("ITEMS (options[0] is the marked key):") + 37:user.index("\n\nSOURCES")])
        m = re.search(r"<source id=\"[^\"]+\">(.+?)</source>", user, re.S); first = (m.group(1).split(". ")[0] + ".") if m else ""
        ops = []
        for it in items:
            i = int(it["id"][1:]) % 8
            if i == 1: ops.append({"id": it["id"], "label": "fail", "reason": "The marked key is wrong.", "quote": ""})
            elif i == 2: ops.append({"id": it["id"], "label": "doubtful", "reason": "Two options could be defended.", "quote": ""})
            elif i == 3: ops.append({"id": it["id"], "label": "pass", "reason": "Looks right.", "quote": "This sentence was invented by the reviewer and is not in the source."})
            else: ops.append({"id": it["id"], "label": "pass", "reason": "Correct.", "quote": first})
        return ok(json.dumps({"opinions": ops}))
    if "Answer each question independently" in user:
        ans = []
        for i, stem in re.findall(r"\[(q\w+)\] (.*)", user):
            m = re.search(r"1/(\d+) \+ 1/(\d+)", stem); ans.append({"id": i, "final_answer": str(F(1, int(m[1])) + F(1, int(m[2]))) if m else "unknown"})
        return ok(json.dumps({"answers": ans}))
    if "Choose the single best option" in user:
        ch = []
        for i, block in re.findall(r"\[(q\w+)\] (.*?)(?=\n\n\[q|\Z)", user, re.S):
            opts = re.findall(r"^([A-D])\) (.*)$", block, re.M)
            pick = next((L for L, t in opts if t.startswith("Correct fact")), None)
            m = re.search(r"1/(\d+) \+ 1/(\d+)", block)
            if m: pick = next((L for L, t in opts if t.strip() == str(F(1, int(m[1])) + F(1, int(m[2])))), pick)
            if MODE.get("choose_wrong"): pick = next(L for L, t in opts if t.startswith("Wrong"))
            ch.append({"id": i, "letter": (f"Option {pick}" if MODE.get("letter_words") else pick) or "A"})
        return ok(json.dumps({"choices": ch}))
    if "strict reviewer" in user:
        items = json.loads(user[user.index("["):])
        return ok(json.dumps({"verdicts": [{"id": it["id"], "exactly_one_correct_option": True, "explanation_supports_key": True, "statement_match": True, "year_group_fit": MODE.get("fit_text", "appropriate"), "ambiguity_or_other_issues": []} for it in items]}))
    return ok("unexpected prompt")

class _Resp:
    def __init__(self, status, payload): self.status_code, self._p, self.headers = status, payload, {}; self.text = json.dumps(payload)
    def json(self): return self._p
def hf_post(self, url, headers=None, json=None, timeout=None):                # replaces requests.Session.post for the Hugging Face router only
    if "integrate.api.nvidia.com" in url:
        NVIDIA_REQ.append({**dict(json), "_auth": (headers or {}).get("Authorization", "")})
        if MODE.get("nvidia_402"): return _Resp(402, {"detail": "Your inference credits are exhausted. Payment required."})
        if MODE.get("nvidia_410"): return _Resp(410, {"type": "about:blank", "title": "Gone", "status": 410, "detail": f"The model '{json['model']}' has reached its end of life on 2026-08-26T09:00:00Z and is no longer available."})
        out = answer({**json, "model": json["model"]})
        if MODE.get("nvidia_think"): out["choices"][0]["message"]["content"] = "<think>Let me work out {the answers}...</think>\n" + out["choices"][0]["message"]["content"]
        return _Resp(200, out)
    if "api.mistral.ai" in url:
        MISTRAL_REQ.append({**dict(json), "_auth": (headers or {}).get("Authorization", "")})
        if MODE.get("mistral_429"): return _Resp(429, {"message": "Requests rate limit exceeded"})
        return _Resp(200, answer({**json, "model": json["model"]}))
    if "huggingface.co" not in url: raise AssertionError(f"unexpected live request to {url}")
    HF_REQ.append(dict(json))                                                  # copy: the client mutates its body on retry
    if MODE["hf_402"]: return _Resp(402, {"error": "Purchase pre-paid credits to continue using Inference Providers. Alternatively, subscribe to PRO to get monthly included credits."})
    if MODE["hf_fail"]: return _Resp(429, {"error": "Rate limit exceeded: monthly included credits depleted"})
    if "response_format" in json and MODE.get("hf_no_json_mode"): return _Resp(400, {"error": "response_format is not supported by this provider"})
    return _Resp(200, answer({**json, "model": json["model"]}))
requests.Session.post = hf_post
_Real = groq.Groq
groq.Groq = lambda **kw: _Real(http_client=httpx.Client(transport=httpx.MockTransport(groq_handler)), **kw)
from app import curriculum as _cur
core.fetch_official_text = lambda: " ".join([s.text for s in core.SEED_STATEMENTS] + [s["text"] for s in _cur.STATEMENTS if s["id"] != "Y6-FRAC-DIV"])
def fake_acquire(cands, cfg):
    rec = core.SourceRecord(source_id="SRC_web", title="NCETM", grounding_url=cands[0]["uri"], resolved_url=cands[0]["uri"], domain="ncetm.org.uk", tier=1, role="teaching_reference",
                            fetched=True, http_status=200, sha256="abc", retrieved_at="now")
    return [rec], [core.EvidenceChunk(chunk_id="SRC_web#c0", source_id="SRC_web", text="Common misconception: adding numerators and denominators separately.")]
core.acquire_sources = fake_acquire
time.sleep = (lambda real: (lambda s: real(min(s, 0.01))))(time.sleep)