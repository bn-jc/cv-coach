"""Token/cost tracking, error counts, deleting inactive users, daily backups."""
import json
import os
import sqlite3
import time
import types

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient

import db
import flow
import llm
import pdf
import web
from conftest import FAKE_CV

ANSWERS = ["Ana Machava", "84 123 4567, Maputo", "Licenciatura em Contabilidade, UEM, 2019-2023",
           "Estágio de auditoria na KPMG Moçambique, 2023", "Excel, Primavera", "Português"]
AD = ("Procuramos Contabilista Júnior em Maputo. Requisitos: Licenciatura em "
      "Contabilidade, Excel avançado, Python e SQL.")


# ---------- a stand-in for the Anthropic client, so the real _call() runs ----------

class FakeClient:
    """Answers like the API would, with usage numbers, so llm._call() runs for real."""

    def __init__(self):
        self.mode = "ok"            # "ok", "api_error", "refusal", "bad_json"
        self.beta = types.SimpleNamespace(messages=types.SimpleNamespace(create=self.create))

    def create(self, model, max_tokens, system, messages, output_config, **kw):
        if self.mode == "api_error":
            raise anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.anthropic.com"))
        schema = output_config.get("format", {}).get("schema")
        if self.mode == "bad_json":
            out = "not json"
        elif schema is llm.CV_SCHEMA:
            out = json.dumps(FAKE_CV)
        elif schema is llm.REQ_SCHEMA:
            out = json.dumps({"job_title": "Contabilista", "requirements": ["Excel avançado", "SQL"]})
        elif schema is llm.JUDGE_SCHEMA:
            out = json.dumps({"results": [{"requirement": r, "status": "missing", "reason": "", "course_ids": []}
                                          for r in ["Excel avançado", "SQL"]]})
        elif schema is llm.VALIDATE_SCHEMA:
            out = json.dumps({"issues": [], "cv": {}})
        elif schema is llm.IV_SCHEMA:
            out = json.dumps({"role": "Contabilista", "company": "", "questions": ["A?", "B?", "C?"]})
        elif schema is llm.TASKS_SCHEMA:
            out = json.dumps({"role": "", "tasks": []})     # no offer: questions go on
        else:
            out = "Texto."
        return types.SimpleNamespace(
            model=model, stop_reason="refusal" if self.mode == "refusal" else "end_turn",
            content=[types.SimpleNamespace(type="text", text=out)],
            usage=types.SimpleNamespace(input_tokens=1000, output_tokens=500))


@pytest.fixture
def client_api(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(llm, "_get_client", lambda: fake)
    monkeypatch.setattr(llm, "MODEL", "claude-opus-5-5")
    return fake


@pytest.fixture
def app_db(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "state.db"))
    monkeypatch.setattr(pdf, "render_pdf", lambda cv, layout=pdf.DEFAULT_LAYOUT: b"%PDF-fake")
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")
    monkeypatch.setattr(app, "_last_maintenance", time.time())   # don't run housekeeping by surprise
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    return app


def stats(app):
    return TestClient(app.app).get("/stats", headers={"Authorization": "Bearer secret"}).json()


# ---------- recording usage in llm._call ----------

def test_usage_is_recorded_with_tokens_and_cost(client_api):
    with llm.track_usage() as usage:
        llm.cover_letter("CV", "Vaga")
    assert len(usage) == 1
    r = usage[0]
    assert (r["kind"], r["model"], r["input_tokens"], r["output_tokens"], r["error"]) == \
        ("cover_letter", "claude-opus-5-5", 1000, 500, None)
    assert r["cost_usd"] == pytest.approx((1000 * 4 + 500 * 20) / 1e6)
    assert r["ms"] >= 0


@pytest.mark.parametrize("mode,error,tokens", [
    ("api_error", "APIConnectionError", 0), ("refusal", "refusal", 1000), ("bad_json", "invalid_json", 1000),
])
def test_failed_calls_are_recorded_as_errors(client_api, mode, error, tokens):
    client_api.mode = mode
    with llm.track_usage() as usage:
        with pytest.raises(llm.LLMError):
            llm.extract_requirements("Vaga")
    assert usage[0]["error"] == error and usage[0]["input_tokens"] == tokens


def test_nothing_is_recorded_outside_a_request(client_api):
    assert llm.cover_letter("CV", "Vaga") == "Texto."   # no track_usage(): just works


def test_unknown_model_has_no_cost_estimate():
    assert llm.estimate_cost("some-other-model", 1000, 1000) is None


def test_each_step_names_its_kind(fake_llm):
    fake_llm.judge = lambda user: [{"requirement": r, "status": "missing", "reason": "", "course_ids": []}
                                   for r in ["a", "b", "c", "d"]]
    state = None
    for m in ["oi", "2", "estudante"] + ANSWERS + ["mais curto", "menu", "1", AD, "3", "mesma", "4", "mesma", "x", "y", "z"]:
        state, _ = flow.handle(state, m)
    assert {c["kind"] for c in fake_llm.calls} == {
        "suggest_tasks", "draft_cv", "revise_cv", "extract_requirements", "judge_requirements",
        "cover_letter", "interview_questions", "interview_feedback", "validate_cv"}


# ---------- /stats ----------

def test_stats_show_tokens_cost_and_unit_costs(app_db, client_api):
    for m in ["oi", "2", "estudante"] + ANSWERS + ["menu", "1", AD]:
        app_db.process("258840000001", m, channel="web")
    s = stats(app_db)["llm"]
    # examples (after the course) + tasks (after experience) + draft + its check + extract + judge
    assert s["calls"] == 6
    assert s["input_tokens"] == 6000 and s["output_tokens"] == 3000
    assert s["estimated_cost_usd"] == pytest.approx(6 * 0.014)
    assert s["cost_per_cv_usd"] == pytest.approx(6 * 0.014)
    assert s["cost_per_gap_report_usd"] == pytest.approx(6 * 0.014)
    assert set(s["by_kind"]) == {"suggest_tasks", "draft_cv", "validate_cv", "extract_requirements",
                                 "judge_requirements"}
    assert s["by_kind"]["draft_cv"]["avg_input_tokens"] == 1000
    assert s["by_model"] == {"claude-opus-5-5": 6}
    assert s["daily"][0]["calls"] == 6


def test_usage_rows_have_no_user_link(app_db, client_api):
    for m in ["oi", "2", "estudante"] + ANSWERS:
        app_db.process("258840000002", m)
    conn = db.connect()
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(llm_usage)")}
    assert "user_key" not in cols


def test_llm_errors_are_counted_and_still_billed(app_db, client_api):
    for m in ["oi", "2", "estudante"] + ANSWERS[:-1]:
        app_db.process("258840000003", m)
    client_api.mode = "refusal"
    replies, _ = app_db.process("258840000003", ANSWERS[-1])
    assert replies[0]["body"] == flow.ERROR_MSG
    s = stats(app_db)
    assert s["errors"]["llm"] == 1
    # The two question-fitting calls (ok) and the refused draft are all billed.
    assert s["llm"]["errors"] == 1 and s["llm"]["input_tokens"] == 3000


def test_server_errors_are_counted(app_db, monkeypatch):
    def boom(state, message):
        raise RuntimeError("bug")
    monkeypatch.setattr(flow, "handle", boom)
    with pytest.raises(RuntimeError):
        app_db.process("258840000004", "oi")
    assert stats(app_db)["errors"]["server"] == 1


# ---------- deleting inactive users ----------

def test_purge_inactive_deletes_only_old_users(tmp_path):
    conn = db.connect(str(tmp_path / "s.db"))
    now = time.time()
    db.save_state(conn, "old", {"step": "menu", "cv": {"name": "Ana"}})
    db.log_event(conn, "old", "cv_completed")
    db.save_state(conn, "new", {"step": "menu"})
    conn.execute("UPDATE users SET updated_at=? WHERE user_key='old'", (now - 61 * 86400,))
    conn.commit()
    assert db.purge_inactive(conn, 60, now=now) == 1
    assert [r[0] for r in conn.execute("SELECT user_key FROM users")] == ["new"]
    assert conn.execute("SELECT COUNT(*) FROM events WHERE user_key='old'").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM events WHERE event='cv_completed'").fetchone()[0] == 1
    assert db.stats(conn)["data_expired"] == 1


def test_purge_disabled_with_zero(tmp_path):
    conn = db.connect(str(tmp_path / "s.db"))
    db.save_state(conn, "old", {"step": "menu"})
    conn.execute("UPDATE users SET updated_at=0")
    conn.commit()
    assert db.purge_inactive(conn, 0) == 0
    assert conn.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1


# ---------- backups ----------

def test_backup_once_per_day_and_keeps_the_newest(tmp_path):
    conn = db.connect(str(tmp_path / "s.db"))
    db.save_state(conn, "k", {"step": "menu", "cv": {"name": "Ana"}})
    bdir = tmp_path / "backups"
    day = 86400
    t0 = 1_800_000_000
    first = db.backup(conn, str(bdir), keep=3, now=t0)
    assert first and db.backup(conn, str(bdir), keep=3, now=t0 + 60) is None   # same day: no new copy
    copy = sqlite3.connect(first)
    assert copy.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 1
    copy.close()
    for i in range(1, 6):
        db.backup(conn, str(bdir), keep=3, now=t0 + i * day)
    files = sorted(os.listdir(bdir))
    assert len(files) == 3 and all(f.startswith("state-") and f.endswith(".db") for f in files)
    assert not [f for f in files if f.endswith(".tmp")]


def test_backup_disabled_with_zero(tmp_path):
    conn = db.connect(str(tmp_path / "s.db"))
    assert db.backup(conn, str(tmp_path / "b"), keep=0) is None
    assert not (tmp_path / "b").exists()


def test_maintenance_runs_at_most_hourly_and_from_health(app_db, tmp_path, monkeypatch):
    monkeypatch.setattr(app_db, "_last_maintenance", 0.0)
    monkeypatch.setenv("BACKUP_DIR", str(tmp_path / "bk"))
    assert TestClient(app_db.app).get("/health").json() == {"ok": True}
    assert len(os.listdir(tmp_path / "bk")) == 1
    calls = []
    monkeypatch.setattr(db, "purge_inactive", lambda conn, days: calls.append(days) or 0)
    app_db.maintain()                     # within the hour: does nothing
    assert calls == []
    app_db.maintain(force=True)
    assert calls == [app_db.RETENTION_DAYS]


# ---------- privacy note on the website ----------

@pytest.mark.parametrize("days,expected", [(60, "apagamo-lo após 60 dias sem uso"), (0, None)])
def test_privacy_note_states_the_retention(app_db, monkeypatch, days, expected):
    monkeypatch.setattr(app_db, "RETENTION_DAYS", days)
    html = TestClient(app_db.app).get("/").text
    assert "__RETENTION_NOTE__" not in html
    if expected:
        assert expected in html
    else:
        assert "dias sem uso" not in html
