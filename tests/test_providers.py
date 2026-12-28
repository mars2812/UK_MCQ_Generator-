"""Phase 5 unit tests: Mistral provider, gpt-oss-120b default, and fair failover (a malformed reply never parks a provider).
No live API call: Groq, Hugging Face and Mistral are all faked. Run:  python tests/test_providers.py"""
import json, os, sys, tempfile, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
os.environ["UKMCQ_TESTING"] = "1"                 # never load the real .env (keys) during tests
for _k in ("GEMINI_API_KEY", "MISTRAL_API_KEY", "NVIDIA_API_KEY", "HF_TOKEN", "HUGGINGFACE_API_KEY", "LLM_PROVIDERS", "LLM_PROVIDER", "GROQ_MODEL", "MISTRAL_MODEL"): os.environ.pop(_k, None)
os.environ["GROQ_API_KEY"] = "gsk_TEST_ONLY_KEY"
import tests.fakes as fakes                      # patches requests.Session.post (HF + Mistral) and the Groq SDK transport
from app import core, providers as pv, books
from app.db import DB

def new_db(): return DB(Path(tempfile.mkdtemp()) / "t.sqlite3")
def tmp(): return Path(tempfile.mkdtemp())


# ================================================================ defaults
def test_groq_defaults_to_gpt_oss_120b_and_mistral_is_known():
    assert pv.model_for("groq") == "openai/gpt-oss-120b" and core.RunConfig().model == "openai/gpt-oss-120b"
    assert pv.model_for("mistral") == "mistral-small-latest" and pv.model_for("nvidia") == "nvidia/nemotron-3.5-lightning-30b-a3b"
    assert pv.configured_names() == ["groq", "gemini", "mistral", "nvidia", "cloudflare", "openrouter"]
    os.environ["GROQ_MODEL"] = "openai/gpt-oss-20b"
    try: assert pv.model_for("groq") == "openai/gpt-oss-20b", "your .env still wins"
    finally: os.environ.pop("GROQ_MODEL")
    os.environ["LLM_PROVIDERS"] = "groq,mistral,bogus"
    try:
        try: pv.configured_names(); assert False, "unknown names must be refused"
        except SystemExit as e: assert "mistral" in str(e)
    finally: os.environ.pop("LLM_PROVIDERS")


# ================================================================ Mistral client
def test_mistral_request_shape_and_reply():
    n0 = len(fakes.MISTRAL_REQ)
    llm = core.LLM("mistral-small-latest", tmp(), client=pv.MistralClient("mk_TEST", min_interval=0), max_calls=5, reasoning_effort="")
    out = llm.structured("Answer each question independently. Return exactly one answer for EVERY id below.\n\n[q1] work out 1/2 + 1/4", core.BlindBatch, temperature=0.0)
    r = fakes.MISTRAL_REQ[n0]
    assert r["_auth"] == "Bearer mk_TEST" and r["model"] == "mistral-small-latest" and r["response_format"] == {"type": "json_object"} and "max_tokens" in r
    assert "reasoning_effort" not in r, "gpt-oss-only options are never sent to Mistral"
    assert out.answers[0].id == "q1" and out.answers[0].final_answer == "3/4"

def test_mistral_requests_are_spaced_out():
    c = pv.MistralClient("mk_TEST", min_interval=0.2); llm = core.LLM("mistral-small-latest", tmp(), client=c, max_calls=5, reasoning_effort="")
    real_sleep = time.sleep; fakes_sleep = core.time.sleep
    import app.providers as P
    slept = []
    P_time = __import__("time"); orig = P_time.sleep; P_time.sleep = lambda s: (slept.append(s), real_sleep(0))[1]
    try:
        for i in range(3): llm.structured(f"Answer each question independently.\n\n[q{i}] work out 1/{i+2} + 1/{i+3}", core.BlindBatch, temperature=0.0)
    finally: P_time.sleep = orig
    assert len([s for s in slept if s > 0.1]) >= 2, f"each request after the first waits about min_interval: {slept}"

def test_mistral_rate_limit_parks_it_for_about_a_minute_and_the_job_moves_on():
    os.environ["MISTRAL_API_KEY"] = "mk_TEST"; fakes.MODE["mistral_429"] = True; db = new_db()
    try:
        pool = pv.PoolLLM(["mistral", "groq"], tmp(), db, max_calls=20)
        for _, l in pool.providers:
            if hasattr(l.client, "min_interval"): l.client.min_interval = 0
        out = pool.structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/4", core.BlindBatch, temperature=0.0)
        assert out.answers and pool.last_provider == "groq", "same request moved to Groq"
        until = datetime.fromisoformat(db.provider_blocked("mistral"))
        left = (until - datetime.now(timezone.utc)).total_seconds()
        assert 30 < left <= 75 and "per-minute" in db.provider_info("mistral")["reason"], (left, db.provider_info("mistral"))
    finally: fakes.MODE["mistral_429"] = False; os.environ.pop("MISTRAL_API_KEY", None)

def test_checkers_use_mistral_when_groq_wrote_the_questions():
    os.environ["MISTRAL_API_KEY"] = "mk_TEST"; db = new_db(); n0 = len(fakes.MISTRAL_REQ)
    try:
        pool = pv.PoolLLM(["groq", "mistral"], tmp(), db, max_calls=20)
        for _, l in pool.providers:
            if hasattr(l.client, "min_interval"): l.client.min_interval = 0
        pool.structured("Answer each question independently.\n\n[q1] work out 1/3 + 1/6", core.BlindBatch, temperature=0.0, avoid=("groq",))
        assert pool.last_provider == "mistral" and len(fakes.MISTRAL_REQ) == n0 + 1, "an independent provider checks the writer's work"
    finally: os.environ.pop("MISTRAL_API_KEY", None)


# ================================================================ NVIDIA NIM
def nvidia_llm(model="nvidia/nemotron-3.5-lightning-30b-a3b"):
    return core.LLM(model, tmp(), client=pv.NvidiaClient("nvapi-TEST", min_interval=0), max_calls=5, reasoning_effort="")

def test_nvidia_request_shape_and_reply():
    n0 = len(fakes.NVIDIA_REQ)
    out = nvidia_llm().structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/4", core.BlindBatch, system="You check answers.", temperature=0.0)
    r = fakes.NVIDIA_REQ[n0]
    assert r["_auth"] == "Bearer nvapi-TEST" and r["model"] == "nvidia/nemotron-3.5-lightning-30b-a3b" and r["response_format"] == {"type": "json_object"}
    assert r["chat_template_kwargs"] == {"enable_thinking": False}, "Nemotron 3.x thinking is switched off the documented way"
    assert not any("/no_think" in str(m.get("content")) for m in r["messages"])
    assert out.answers[0].final_answer == "3/4"
    n1 = len(fakes.NVIDIA_REQ); nvidia_llm("nvidia/llama-3.3-nemotron-super-49b-v1.5").structured("Answer each question independently.\n\n[q1] work out 1/3 + 1/6", core.BlindBatch)
    assert fakes.NVIDIA_REQ[n1]["messages"][0]["content"].startswith("/no_think") and "chat_template_kwargs" not in fakes.NVIDIA_REQ[n1], "older Llama-based Nemotron: /no_think"
    n2 = len(fakes.NVIDIA_REQ); nvidia_llm("qwen/some-model").structured("Answer each question independently.\n\n[q1] work out 1/5 + 1/10", core.BlindBatch)
    assert "chat_template_kwargs" not in fakes.NVIDIA_REQ[n2] and not any("/no_think" in str(m.get("content")) for m in fakes.NVIDIA_REQ[n2]["messages"])

def test_a_retired_model_parks_that_provider_with_a_clear_reason_and_the_job_moves_on():
    os.environ["NVIDIA_API_KEY"] = "nvapi-TEST"; fakes.MODE["nvidia_410"] = True; db = new_db()
    try:
        pool = pv.PoolLLM(["nvidia", "groq"], tmp(), db, max_calls=20)
        for _, l in pool.providers:
            if hasattr(l.client, "min_interval"): l.client.min_interval = 0
        pool.structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/8", core.BlindBatch)
        assert pool.last_provider == "groq"
        info = db.provider_info("nvidia"); assert "model no longer available" in info["reason"] and "_MODEL" in info["reason"]
        assert (datetime.fromisoformat(db.provider_blocked("nvidia")) - datetime.now(timezone.utc)) > timedelta(hours=23)
    finally: fakes.MODE["nvidia_410"] = False; os.environ.pop("NVIDIA_API_KEY", None)

def test_when_every_provider_fails_the_error_names_each_reason():
    os.environ["NVIDIA_API_KEY"] = "nvapi-TEST"; fakes.MODE["nvidia_410"] = True; fakes.MODE["fail_daily"] = True; db = new_db()
    try:
        pool = pv.PoolLLM(["groq", "nvidia"], tmp(), db, max_calls=20)
        for _, l in pool.providers:
            if hasattr(l.client, "min_interval"): l.client.min_interval = 0
        try: pool.structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/16", core.BlindBatch); assert False
        except core.ProvidersUnavailable as e:
            m = str(e); assert m.startswith("No model provider could do this step.") and "Groq: daily quota reached" in m and "NVIDIA: model no longer available" in m, m
            assert isinstance(e, core.QuotaExhausted), "steps that degrade gracefully on a limit handle it too"
            n = books.pause_note(m); assert n.startswith("Paused: no model provider could do the next step (Groq: daily quota reached") and "NVIDIA" in n, n
    finally: fakes.MODE["nvidia_410"] = False; fakes.MODE["fail_daily"] = False; os.environ.pop("NVIDIA_API_KEY", None)

def test_thinking_text_before_the_json_is_ignored():
    fakes.MODE["nvidia_think"] = True
    try: out = nvidia_llm().structured("Answer each question independently.\n\n[q1] work out 1/4 + 1/4", core.BlindBatch)
    finally: fakes.MODE["nvidia_think"] = False
    assert out.answers[0].final_answer == "1/2"
    assert core.LLM._extract_json('<think>maybe {"a": 1}?</think>{"answers": []}') == {"answers": []}
    assert core.LLM._extract_json('working {x}...</think>\n{"answers": []}') == {"answers": []}

def test_nvidia_out_of_credits_is_parked_for_a_day_and_groq_takes_over():
    os.environ["NVIDIA_API_KEY"] = "nvapi-TEST"; fakes.MODE["nvidia_402"] = True; db = new_db()
    try:
        pool = pv.PoolLLM(["nvidia", "groq"], tmp(), db, max_calls=20)
        for _, l in pool.providers:
            if hasattr(l.client, "min_interval"): l.client.min_interval = 0
        pool.structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/4", core.BlindBatch)
        assert pool.last_provider == "groq" and "no credits" in db.provider_info("nvidia")["reason"]
        assert (datetime.fromisoformat(db.provider_blocked("nvidia")) - datetime.now(timezone.utc)) > timedelta(hours=23)
    finally: fakes.MODE["nvidia_402"] = False; os.environ.pop("NVIDIA_API_KEY", None)

def test_your_four_providers_share_the_work():
    for k, v in (("GEMINI_API_KEY", None), ("MISTRAL_API_KEY", "mk_TEST"), ("NVIDIA_API_KEY", "nvapi-TEST")):
        if v: os.environ[k] = v
    db = new_db()
    try:
        pool = pv.PoolLLM(pv.configured_names(), tmp(), db, max_calls=20)
        assert [p.name for p, _ in pool.providers] == ["groq", "mistral", "nvidia"], "Gemini has no key in this test, so it is skipped"
        for _, l in pool.providers:
            if hasattr(getattr(l, "client", None), "min_interval"): l.client.min_interval = 0
        pool.structured("Answer each question independently.\n\n[q1] work out 1/5 + 1/5", core.BlindBatch); assert pool.last_provider == "groq", "Groq writes"
        pool.structured("Answer each question independently.\n\n[q1] work out 1/6 + 1/6", core.BlindBatch, avoid=("groq",)); assert pool.last_provider == "mistral", "a checker avoids the writer"
        db.block_provider("mistral", (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(timespec="seconds"), "per-minute rate limit")
        pool.structured("Answer each question independently.\n\n[q1] work out 1/7 + 1/7", core.BlindBatch, avoid=("groq",)); assert pool.last_provider == "nvidia", "then NVIDIA"
    finally:
        for k in ("MISTRAL_API_KEY", "NVIDIA_API_KEY"): os.environ.pop(k, None)


# ================================================================ live problems found on 23 Nov 2026: retired Gemini model, short pauses, provider wording
def test_gemini_retired_model_is_recognised_and_names_the_replacement():
    from app.gemini_llm import GeminiLLM
    class Err(Exception):
        code = 404
    def boom(**kw): raise Err("404 NOT_FOUND. {'error': {'code': 404, 'message': 'This model models/gemini-2.5-flash is no longer available to new users. Please update your code to use models/gemini-3.8-flash for the latest features.', 'status': 'NOT_FOUND'}}")
    g = object.__new__(GeminiLLM)
    g.client = SimpleNamespace(models=SimpleNamespace(generate_content=boom)); g.model = "gemini-2.5-flash"
    g.max_calls, g.calls, g.attempts, g.tokens_used = 5, 0, 0, 0
    try: g._call(contents="x"); assert False
    except core.ModelUnavailable as e: assert "GEMINI_MODEL=gemini-3.8-flash" in str(e), str(e)
    assert pv.model_for("gemini") == "gemini-3.8-flash", "new default: the old one is closed to new users"
    db = new_db(); os.environ["GEMINI_API_KEY"] = "x"
    try:
        pool = pv.PoolLLM(["gemini", "groq"], tmp(), db, max_calls=20, factories={"gemini": lambda: g})
        class Wrap:                                            # GeminiLLM.structured needs the SDK; only _call matters here
            model, calls, tokens_used, cache_hits, warnings, prompt_hashes = "gemini-2.5-flash", 0, 0, 0, [], []
            def structured(self, *a, **k): return g._call(contents="x")
        pool.providers = [(p, Wrap() if p.name == "gemini" else l) for p, l in pool.providers]
        pool.structured("Answer each question independently.\n\n[q1] work out 1/3 + 1/3", core.BlindBatch)
        assert pool.last_provider == "groq" and "model no longer available" in db.provider_info("gemini")["reason"] and "gemini-3.8-flash" in db.provider_info("gemini")["reason"]
    finally: os.environ.pop("GEMINI_API_KEY", None)

def test_a_short_pause_is_waited_out_instead_of_failing_the_step():
    pool, db = pool_of(mistral="ok")
    soon = (datetime.now(timezone.utc) + timedelta(seconds=40)).isoformat(timespec="seconds")
    db.block_provider("mistral", soon, "per-minute rate limit")
    slept = []
    old = pv._sleep; pv._sleep = lambda s: (slept.append(s), db.unblock_provider("mistral"))
    try: assert pool.structured("p", core.GenBatch) == "ok-from-mistral"
    finally: pv._sleep = old
    assert slept and 35 < slept[0] <= 42 and any("waited" in n for n in pool.failover_notes)

def test_a_long_pause_is_not_waited_for():
    pool, db = pool_of(groq="ok")
    db.block_provider("groq", (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat(timespec="seconds"), "daily quota reached")
    old = pv._sleep; pv._sleep = lambda s: (_ for _ in ()).throw(AssertionError("must not wait hours"))
    try:
        try: pool.structured("p", core.GenBatch); assert False
        except core.QuotaExhausted as e: assert "daily quota reached" in str(e)
    finally: pv._sleep = old

def test_pause_reason_keeps_the_providers_own_words():
    pool, db = pool_of(mistral="cap", groq="ok")
    assert pool.structured("p", core.GenBatch) == "ok-from-groq"
    r = db.provider_info("mistral")["reason"]
    assert r.startswith("per-minute rate limit") and "Service tier capacity exceeded" in r, r


# ================================================================ a malformed reply is not an outage
class FakeLLM:
    def __init__(self, behaviour, model="m"):
        self.behaviour, self.model, self.calls, self.tokens_used, self.cache_hits = behaviour, model, 0, 0, 0
        self.warnings, self.prompt_hashes = [], []
    def structured(self, *a, **kw):
        self.calls += 1
        if self.behaviour == "bad_json": raise core.LLMOutputError("GenBatch: no valid JSON after 3 attempts.")
        if self.behaviour == "rate": raise core.QuotaExhausted("Groq rate limit (429) persisted after 5 attempts.")
        if self.behaviour == "cap":
            try: raise pv.HFHTTPError(429, '{"object":"error","message":"Service tier capacity exceeded for this model.","code":"3505"}')
            except Exception as c: raise core.QuotaExhausted("Mistral rate limit (429) persisted after 5 attempts.") from c
        return "ok-from-" + self.model

def pool_of(**beh):
    db = new_db(); fac = {n: (lambda b=b, n=n: FakeLLM(b, n)) for n, b in beh.items()}
    return pv.PoolLLM(list(beh), tmp(), db, max_calls=20, factories=fac), db

def test_malformed_reply_moves_on_without_parking_the_provider():
    pool, db = pool_of(groq="bad_json", mistral="ok")
    assert pool.structured("p", core.GenBatch) == "ok-from-mistral"
    assert db.provider_blocked("groq") is None, "Groq is fine; it only fumbled one reply"
    assert any("malformed reply" in n for n in pool.failover_notes)
    assert pool.structured("p2", core.GenBatch) == "ok-from-mistral" and pool.providers[0][1].calls == 2, "Groq is still tried first next time"

def test_every_provider_malformed_is_an_output_error_not_a_pause():
    pool, db = pool_of(groq="bad_json", mistral="bad_json")
    try: pool.structured("p", core.GenBatch); assert False
    except core.QuotaExhausted: assert False, "must not look like 'every provider is at its free limit'"
    except core.LLMOutputError: pass
    assert db.provider_blocked("groq") is None and db.provider_blocked("mistral") is None

def test_mixed_failure_reports_an_output_error():
    pool, db = pool_of(groq="bad_json", mistral="rate")
    try: pool.structured("p", core.GenBatch); assert False
    except core.LLMOutputError as e: assert "malformed" in str(e) or "JSON" in str(e)
    assert db.provider_blocked("groq") is None and db.provider_blocked("mistral"), "only the provider that really hit a limit is parked"

def test_park_durations_match_the_problem():
    now = datetime.now(timezone.utc); mins = lambda e: (pv.block_until(e)[0] - now).total_seconds() / 60
    assert 0.9 < mins(core.QuotaExhausted("Groq rate limit (429) persisted after 5 attempts.")) < 1.2
    assert 0.5 < mins(core.QuotaExhausted("Groq asks for a 40s pause (more than max_wait=75s).")) < 0.9
    assert 0.9 < mins(RuntimeError("Gemini rate limit persisted. Wait and retry.")) < 1.2
    assert 2.5 < mins(RuntimeError("Groq service/network error persisted after 5 attempts: APIConnectionError")) < 3.5
    assert mins(core.QuotaExhausted("Groq daily limit reached for openai/gpt-oss-120b")) > 1, "daily: until midnight UTC"
    assert pv.block_until(core.QuotaExhausted("Groq daily limit reached"))[1] == "daily quota reached"
    assert 1430 < mins(RuntimeError("Mistral: monthly token limit reached")) < 1450
    assert pv.block_until(EnvironmentError("Groq rejected the API key"))[1] == "key rejected or missing"


# ================================================================ cut-off replies get more room; one bad batch does not sink the job
class LenClient:
    def __init__(self, replies): self.replies, self.seen = list(replies), []; self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._c))
    def _c(self, **kw):
        self.seen.append(kw["max_completion_tokens"]); fin, content = self.replies.pop(0)
        return SimpleNamespace(usage=SimpleNamespace(total_tokens=5), choices=[SimpleNamespace(finish_reason=fin, message=SimpleNamespace(content=content))])

def test_cut_off_reply_is_retried_with_more_room():
    c = LenClient([("length", '{"answers": [{"id": "q1", "fin'), ("stop", json.dumps({"answers": [{"id": "q1", "final_answer": "3/4"}]}))])
    llm = core.LLM("openai/gpt-oss-120b", tmp(), client=c, max_calls=5, max_tokens=4096)
    out = llm.structured("x", core.BlindBatch)
    assert out.answers[0].final_answer == "3/4" and c.seen == [4096, 8192] and any("retried with max_tokens=8192" in w for w in llm.warnings)
    c2 = LenClient([("length", "{")] * 3); llm2 = core.LLM("openai/gpt-oss-120b", tmp(), client=c2, max_calls=5, max_tokens=4096)
    try: llm2.structured("y", core.BlindBatch); assert False
    except core.LLMOutputError as e: assert "cut off" in str(e) and c2.seen == [4096, 8192, 16384]

def test_one_malformed_writer_batch_keeps_the_others():
    good = core.GenQuestion(stem="Work out 1/2 + 1/4", options=[core.GenOption(text=t, rationale="r") for t in ("3/4", "1/3", "1/6", "3/8")],
                            computation="1/2 + 1/4", explanation="= 3/4", curriculum_statement_id="S1")
    class W:
        def __init__(self, fail_first): self.n, self.fail_first, self.warnings = 0, fail_first, []
        def structured(self, prompt, schema, **kw):
            self.n += 1
            if self.n == 1 or not self.fail_first == "first": raise core.LLMOutputError("GenBatch: malformed")
            return core.GenBatch(questions=[good])
    cfg = core.RunConfig(n_questions=10)
    st = [core.CurriculumStatement(id="S1", key_stage="KS3", year_bands=["Year 8"], strand="N", text="x")]
    w = W("first"); out = core.generate_for_statements(cfg, w, st, [])
    assert w.n >= 3 and len(out) == w.n - 1 and any("one batch skipped" in x for x in w.warnings)
    try: core.generate_for_statements(cfg, W("all"), st, []); assert False
    except core.LLMOutputError as e: assert "Every question-writing batch" in str(e)


# ================================================================ the pause message tells the truth
def test_pause_note_gives_each_providers_real_reason():
    err = ("Rate limit or budget reached. Every configured provider is paused: Groq until 2026-11-23T19:31:28+00:00 UTC (per-minute rate limit); "
           "Gemini until 2026-11-24T00:01:00+00:00 UTC (daily quota reached); Mistral until 2026-11-23T19:32:10+00:00 UTC (request too large (limit)). Saved questions still work.")
    n = books.pause_note(err)
    assert n.startswith("Paused: no model provider is available right now") and "Groq: per-minute rate limit, until 19:31 UTC" in n
    assert "Gemini: daily quota reached, until 00:01 UTC" in n and "Mistral: request too large (limit), until 19:32 UTC" in n and "free limit" not in n
    assert books.pause_note("Rate limit or budget reached. Groq daily limit reached for openai/gpt-oss-120b").startswith("Paused: Groq reached its free daily limit")
    assert "MAX_API_CALLS" in books.pause_note("Rate limit or budget reached. API-call budget of 25 reached (MAX_API_CALLS).")


# ================================================================ Cloudflare Workers AI and OpenRouter
class _FakeSession:
    def __init__(self, status=200, body=None): self.sent = []; self.status = status; self.body = body
    def post(self, url, headers=None, json=None, timeout=None):
        self.sent.append({"url": url, "auth": headers.get("Authorization"), **json})
        import json as _j
        b = self.body or {"choices": [{"message": {"role": "assistant", "content": _j.dumps({"answers": [{"id": "q1", "final_answer": "3/4"}]})}, "finish_reason": "stop"}],
                          "usage": {"prompt_tokens": 50, "completion_tokens": 10, "total_tokens": 60}}
        return SimpleNamespace(status_code=self.status, text=_j.dumps(b), headers={}, json=lambda: b)

def test_cloudflare_needs_account_id_and_token_and_calls_its_account_endpoint():
    for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"): os.environ.pop(k, None)
    try:
        os.environ["CLOUDFLARE_API_TOKEN"] = "cf-TEST"
        assert pv.PROVIDERS["cloudflare"].key() == "", "a token without the account ID is not usable"
        os.environ["CLOUDFLARE_ACCOUNT_ID"] = "abc123"
        assert pv.PROVIDERS["cloudflare"].key() == "cf-TEST"
        sess = _FakeSession(); cl = pv.CloudflareClient("cf-TEST", session=sess)
        llm = core.LLM(pv.model_for("cloudflare"), tmp(), client=cl, max_calls=5, reasoning_effort="")
        out = llm.structured("Answer each question independently.\n\n[q1] work out 1/2 + 1/4", core.BlindBatch, temperature=0.0)
        r = sess.sent[0]
        assert r["url"] == "https://api.cloudflare.com/client/v4/accounts/abc123/ai/v1/chat/completions" and r["auth"] == "Bearer cf-TEST"
        assert r["model"] == "@cf/meta/llama-3.3-70b-instruct-fp8-fast" and out.answers[0].final_answer == "3/4"
        assert "cloudflare" in pv.configured_names() or os.getenv("LLM_PROVIDERS"), "in the default order"
    finally:
        for k in ("CLOUDFLARE_API_TOKEN", "CLOUDFLARE_ACCOUNT_ID"): os.environ.pop(k, None)

def test_openrouter_request_and_daily_limit_parks_it_until_midnight():
    sess = _FakeSession(); cl = pv.OpenRouterClient("sk-or-TEST", session=sess, min_interval=0)
    core.LLM(pv.model_for("openrouter"), tmp(), client=cl, max_calls=5, reasoning_effort="").structured(
        "Answer each question independently.\n\n[q1] work out 1/3 + 1/6", core.BlindBatch, temperature=0.0)
    assert sess.sent[0]["url"] == "https://openrouter.ai/api/v1/chat/completions" and (sess.sent[0]["model"] == "openrouter/free" or sess.sent[0]["model"].endswith(":free"))
    until, why = pv.block_until(RuntimeError("Rate limit exceeded: free-models-per-day. Add credits to unlock more"))
    assert why == "daily quota reached" and until.hour == 0, (until, why)
    until, why = pv.block_until(RuntimeError("4006: you have used up your daily free allocation of 10,000 neurons"))
    assert why == "daily quota reached", "Cloudflare's daily Neuron allocation"
    assert "[key]" in pv.provider_detail(RuntimeError("bad key sk-or-v1-abcdef123")) and "abcdef" not in pv.provider_detail(RuntimeError("bad key sk-or-v1-abcdef123"))
    assert pv.configured_names.__call__ and [n for n in ("cloudflare", "openrouter") if n in pv.DEFAULT_ORDER.split(",")] == ["cloudflare", "openrouter"]


# ================================================================ from the live run: an empty review list, and a provider that hangs
def test_an_empty_reply_is_not_accepted_and_the_next_provider_reviews():
    import json as _j
    empty = _FakeSession(body={"choices": [{"message": {"role": "assistant", "content": _j.dumps({"verdicts": []})}, "finish_reason": "stop"}],
                               "usage": {"prompt_tokens": 50, "completion_tokens": 5, "total_tokens": 55}})
    good = _FakeSession(body={"choices": [{"message": {"role": "assistant", "content": _j.dumps({"verdicts": [{"id": "q1", "exactly_one_correct_option": True,
                         "explanation_supports_key": True, "statement_match": True, "year_group_fit": "appropriate", "ambiguity_or_other_issues": []}]})},
                         "finish_reason": "stop"}], "usage": {"prompt_tokens": 50, "completion_tokens": 30, "total_tokens": 80}})
    db = new_db()
    mk = lambda sess, name: (lambda: core.LLM("m", tmp(), client=pv.OpenRouterClient("k", session=sess, min_interval=0), max_calls=9, reasoning_effort=""))
    pool = pv.PoolLLM(["cloudflare", "openrouter"], tmp(), db, max_calls=20, factories={"cloudflare": mk(empty, "cf"), "openrouter": mk(good, "or")})
    out = pool.structured("Review these items.\n\n[q1] ...", core.JudgeBatch, temperature=0.0)
    assert len(out.verdicts) == 1 and pool.last_provider == "openrouter", "Cloudflare's empty list was refused; OpenRouter reviewed"
    assert len(empty.sent) == 3, "the empty reply was retried with a correction before moving on"
    assert db.provider_blocked("cloudflare") is None, "an empty reply is a bad answer, not an outage: the provider is not paused"

def test_a_slow_provider_is_retried_once_at_most():
    class Slow:
        sent = 0
        def post(self, *a, **k):
            Slow.sent += 1; raise pv.requests.Timeout("Read timed out")
    llm = core.LLM("m", tmp(), client=pv.CloudflareClient("t", account_id="a", session=Slow()), max_calls=9, reasoning_effort="")
    try: llm.structured("Answer each question independently.\n\n[q1] 1+1", core.BlindBatch)
    except Exception as e: assert "timed out" in str(e).lower() or "network" in str(e).lower(), e
    assert Slow.sent == 2, f"one retry after a time-out, not {Slow.sent - 1}"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try: f(); print(f"OK  {n}")
        except Exception as e:
            bad += 1; import traceback; print(f"BAD {n}: {type(e).__name__}: {e}\n{traceback.format_exc()[-700:]}")
    print(f"\n{len(tests) - bad}/{len(tests)} provider tests passed.")
    sys.exit(1 if bad else 0)
