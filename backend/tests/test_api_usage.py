"""The OSS self-host usage view: GET /usage (INSTANCE-LEVEL, TOKEN-based).

The engine now RECORDS token usage into `usage_events` (the default local sink), so this self-host view
is token-based — the SAME data + SAME price map (`stoa.pricing`) the managed account meter reads, so a
free→paid conversion changes nothing about how usage/cost are computed.

INSTANCE-LEVEL, not per-brain: the engine stamps only `model_id` at the provider boundary (`brain_id` is
None on a chat rec), so a brain-scoped SUM would always be empty; summing all `usage_events` this period
mirrors managed's account-level view. Owner-gated (`require_owner`): none-mode's implicit owner passes →
byte-identical for a solo self-hoster; a team self-host restricts the instance cost view to the owner.
"""
from datetime import datetime, timedelta, timezone


def _month_start() -> datetime:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def _seed_usage(client_db):
    """Seed usage_events (2 chat questions w/ tokens+known model, 1 rerank, 1 embed) + 2 ingested + 1
    pending Source, all this period. The view is instance-level, so no brain scoping is asserted."""
    from stoa.models import Brain, Source
    from stoa.usage_models import UsageEvent

    s = client_db._stoa_session_factory()
    b = Brain(name="research")
    s.add(b)
    s.commit()
    bid = b.id
    now = datetime.now(timezone.utc)
    # 2 chat questions (units=1 each), real tokens + a KNOWN model (openai/gpt-4o = (2.5, 10.0)/Mtok).
    s.add(UsageEvent(task="chat", input_tokens=1000, output_tokens=200, model_id="openai/gpt-4o", units=1))
    s.add(UsageEvent(task="chat", input_tokens=2000, output_tokens=500, model_id="openai/gpt-4o", units=1))
    # A hosted rerank (units = doc-count) + an embed (units = 0) — metered, NOT counted as questions.
    s.add(UsageEvent(task="rerank", input_tokens=8, output_tokens=0, model_id="bedrock/cohere.rerank", units=8))
    s.add(UsageEvent(task="embed", input_tokens=500, output_tokens=0,
                     model_id="bedrock/amazon.titan-embed-text-v2:0", units=0))
    # 2 ingested sources this period + 1 pending (not counted).
    for i in range(2):
        s.add(Source(brain_id=bid, title=f"doc-{i}", storage_uri=f"mem://{i}",
                     status="ingested", ingested_at=now))
    s.add(Source(brain_id=bid, title="pending", storage_uri="mem://p", status="pending"))
    s.commit()
    s.close()


def test_usage_token_based_questions_documents_and_real_estimate(client_db):
    _seed_usage(client_db)
    r = client_db.get("/usage")
    assert r.status_code == 200, r.text
    body = r.json()
    # questions = SUM(units) for the CHAT task this period = 2 (rerank/embed units don't count).
    assert body["questions"] == 2
    assert body["documents"] == 2
    assert body["period"] == "month"
    # A REAL token-based estimate via the shared price map (NOT a count-derived hedged guess).
    # Chat rows: (1000,200)+(2000,500) = 3000 in, 700 out on gpt-4o → 3000/1e6*2.5 + 700/1e6*10
    # = 0.0075 + 0.007 = 0.0145 (known model → low == high, a tight point).
    assert body["estimate_usd_low"] == body["estimate_usd_high"] == 0.0145
    assert "not a bill" in body["estimate_label"].lower()
    # Unified with managed's token-precise meter — no "hedged"/"rough guess" framing on this payload.
    assert "hedged" not in body


def test_usage_excludes_prior_period(client_db):
    from stoa.usage_models import UsageEvent

    s = client_db._stoa_session_factory()
    last = _month_start() - timedelta(days=2)
    s.add(UsageEvent(task="chat", input_tokens=9, output_tokens=1, model_id="openai/gpt-4o",
                     units=1, created_at=last))
    s.commit()
    s.close()
    r = client_db.get("/usage")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["questions"] == 0
    assert body["estimate_usd_low"] == 0 and body["estimate_usd_high"] == 0


def test_usage_empty_instance_is_all_zeroes(client_db):
    r = client_db.get("/usage")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["questions"] == 0 and body["documents"] == 0
    assert body["estimate_usd_low"] == 0 and body["estimate_usd_high"] == 0
    assert "not a bill" in body["estimate_label"].lower()


def test_usage_unknown_model_widens_the_estimate_band(client_db):
    # A question on an UNKNOWN model widens the band honestly (fallback low < high), never vanishes.
    from stoa.usage_models import UsageEvent

    s = client_db._stoa_session_factory()
    s.add(UsageEvent(task="chat", input_tokens=1_000_000, output_tokens=0,
                     model_id="mystery/model", units=1))
    s.commit()
    s.close()
    r = client_db.get("/usage")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["questions"] == 1
    assert body["estimate_usd_low"] < body["estimate_usd_high"]
