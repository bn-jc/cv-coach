"""scripts/live_check.py, run in-process against the app with the LLM mocked."""
import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import flow
import llm
import pdf
import web
from conftest import FAKE_CV

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import live_check  # noqa: E402

LETTER = ("Exmos. Senhores,\n\nVenho candidatar-me à vaga de Contabilista Júnior. Sou licenciada em "
          "Contabilidade pela UEM e fiz estágio de auditoria na KPMG Moçambique em 2023, onde revi "
          "contas de clientes. Trabalho com Excel e Primavera e tenho bom domínio do português e do "
          "inglês. Gostaria de contribuir para a vossa equipa com rigor e organização.\n\n"
          "Agradeço a atenção e fico disponível para uma entrevista.\n\nAna Machava")
FEEDBACK = ("Ponto forte: falou da formação e do estágio na KPMG. A melhorar: diga o que procura "
            "agora e dê um exemplo concreto de um resultado do seu trabalho.")


@pytest.fixture
def site(tmp_path, monkeypatch, fake_llm):
    import db
    monkeypatch.setattr(db, "DB_PATH", str(tmp_path / "t.db"))
    monkeypatch.setattr(web, "limiter", web.RateLimiter())
    monkeypatch.setattr(web, "RATE_SESSION_PER_MIN", 1000)   # the test sends without pauses
    web._pdfs.clear()
    import app
    monkeypatch.setattr(app, "STATS_TOKEN", "secret")

    def judge(user):
        return [{"requirement": r, "status": "missing", "reason": "", "course_ids": []}
                for r in json.loads(json.dumps(fake_llm_reqs))]
    fake_llm_reqs = ["Excel avançado", "SQL", "Higiene e Segurança no Trabalho", "Primavera"]
    fake_llm.judge = judge
    fake_llm.tasks = {"role": "Estagiária de auditoria na KPMG",
                      "tasks": ["Revi contas de clientes", "Preparei relatórios"]}

    def call(system, user, schema=None, max_tokens=4000, kind="other"):
        if kind == "extract_requirements":
            fake_llm(system, user, schema, max_tokens, kind)
            return {"job_title": "Contabilista Júnior", "requirements": list(fake_llm_reqs)}
        if kind == "cover_letter":
            return LETTER
        if kind == "interview_feedback":
            return FEEDBACK
        return fake_llm(system, user, schema, max_tokens, kind)
    monkeypatch.setattr(llm, "_call", call)
    client = TestClient(app.app, base_url="https://testserver")
    return client, fake_llm


def test_a_good_run_has_no_failures(site):
    client, _ = site
    lines = []
    rep = live_check.run(client, "https://testserver", stats_token="secret", out=lines.append, min_gap=0)
    assert rep.failed == [], "\n".join(lines)
    checks = {r[1] for r in rep.rows}
    assert {"PDF is one page", "data deleted", "course links all come from courses.json",
            "report includes a Mozambican course"} <= checks
    assert any(r[0] == "INFO" and "calls" in r[2] for r in rep.rows)


def test_invented_details_are_caught(site, monkeypatch):
    client, fake = site
    invented = dict(FAKE_CV, contact="84 123 4567 · ana@gmail.com · Maputo",
                    summary="Contabilista com 5 anos de experience and skills.")
    real_call = llm._call

    def lying(system, user, schema=None, max_tokens=4000, kind="other"):
        if schema is llm.CV_SCHEMA:
            fake(system, user, schema, max_tokens, kind)
            return json.loads(json.dumps(invented))
        return real_call(system, user, schema, max_tokens, kind)
    monkeypatch.setattr(llm, "_call", lying)
    rep = live_check.run(client, "https://testserver", out=lambda _: None, min_gap=0)
    failed = {r[1] for r in rep.failed}
    assert "draft has no invented e-mail" in failed


def test_page_count_on_real_pdfs():
    one = pdf.render_pdf(FAKE_CV)
    assert live_check.page_count(one) == 1
    assert live_check.page_count(b"%PDF /Type /Pages /Type /Page x /Type /Page y") == 2


def test_invented_numbers_ignore_what_the_student_typed():
    assert live_check.invented_numbers("84 123 4567 · +258 · 2019-2023") == []
    assert live_check.invented_numbers("Contabilista desde 2015, 5 anos") == ["2015"]


def test_a_run_with_payments_on_pays_as_a_test(site, monkeypatch):
    import payments
    monkeypatch.setattr(payments, "MPESA", "84 111 2222")
    client, _ = site
    lines = []
    rep = live_check.run(client, "https://testserver", stats_token="secret", out=lines.append, min_gap=0)
    assert rep.failed == [], "\n".join(lines)
    assert any(r[1] == "test payment unlocked by the owner" and r[0] == "PASS" for r in rep.rows)
    stats = client.get("/stats", headers={"Authorization": "Bearer secret"}).json()
    assert stats["payments"]["revenue_mt"] == 0             # a test payment is not revenue


def test_a_run_with_payments_on_needs_the_token(site, monkeypatch):
    import payments
    monkeypatch.setattr(payments, "MPESA", "84 111 2222")
    client, _ = site
    rep = live_check.run(client, "https://testserver", out=lambda _: None, min_gap=0)
    assert [r[1] for r in rep.failed] == ["payments are on"]


@pytest.mark.parametrize("ai_default,follow_ups", [(True, False), (False, True)])
def test_a_run_handles_the_ai_interview_and_the_follow_ups(site, monkeypatch, ai_default, follow_ups):
    client, fake = site
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", ai_default)
    monkeypatch.setattr(flow, "ASK_FOLLOW_UPS", follow_ups)
    fake.next_qs = [("formacao", "O que estudou? Ex.: Contabilidade, UEM"),
                    ("experiencia", "Fez algum estágio? Ex.: Estágio na KPMG"),
                    ("competencias", "Que ferramentas usa? Ex.: Excel"),
                    ("linguas", "Que línguas fala? Ex.: inglês")]
    lines = []
    rep = live_check.run(client, "https://testserver", stats_token="secret", out=lines.append, min_gap=0)
    assert rep.failed == [], "\n".join(lines)
    assert any(r[1] == "the interview reached a draft" and r[0] == "PASS" for r in rep.rows)
