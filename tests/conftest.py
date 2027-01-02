import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import llm  # noqa: E402

FAKE_CV = {
    "name": "Ana Machava", "contact": "84 123 4567, Maputo",
    "summary": "Contabilista recém-formada.",
    "experience": [{"title": "Estagiária de auditoria", "org": "KPMG Moçambique",
                    "dates": "2023", "details": ["Apoiei auditorias"]}],
    "education": [{"title": "Licenciatura em Contabilidade", "org": "UEM",
                   "dates": "2019-2023", "details": []}],
    "skills": ["Excel", "Primavera"], "languages": ["Português"], "extras": [],
}

REQS = ["Licenciatura em Contabilidade", "Excel avançado", "Python", "SQL"]


class FakeLLM:
    """Stands in for llm._call. Records calls; answers by schema."""

    def __init__(self):
        self.calls = []
        self.judge = None   # optional: function(user_prompt) -> results list
        self.tasks = None   # optional: {"role", "tasks"} offered after the experience answer
        self.refine = None  # optional: questions for "Refinar CV"
        self.verdict = None  # optional: {"answer_ok", "clarify"} for the Smart answer check
        self.validate = None   # optional: the validator's reply ({"issues": [...], "cv": {...}})
        self.next_qs = None  # optional: Smart interview questions, as (topic, question); then done
        self.fail = False
        self.proof = None    # optional: personal "where did you use it?" questions

    def __call__(self, system, user, schema=None, max_tokens=4000, kind="other"):
        self.calls.append({"system": system, "user": user, "schema": schema, "kind": kind})
        if self.fail:
            raise llm.LLMError("boom")
        if schema is llm.CV_SCHEMA:
            cv = json.loads(json.dumps(FAKE_CV))
            if "Pedido:" in user:
                cv["summary"] = "Revisto: " + user.split("Pedido: ")[1]
            return cv
        if schema is llm.REQ_SCHEMA:
            return {"job_title": "Contabilista Júnior", "requirements": list(REQS)}
        if schema is llm.JUDGE_SCHEMA:
            if self.judge:
                return {"results": self.judge(user)}
            raise llm.LLMError("no judge configured")
        if schema is llm.NEXT_Q_SCHEMA:
            if self.verdict and "Última resposta" in user:
                return {**self.verdict, "done": False, "topic": "extras", "question": ""}
            qs = self.next_qs or []
            asked = sum(c["schema"] is llm.NEXT_Q_SCHEMA for c in self.calls) - 1
            if asked < len(qs):
                return {"done": False, "topic": qs[asked][0], "question": qs[asked][1]}
            return {"done": True, "topic": "extras", "question": ""}
        if schema is llm.REFINE_SCHEMA:
            return {"questions": list(self.refine or [])}
        if schema is llm.TASKS_SCHEMA:
            return self.tasks or {"role": "", "tasks": []}
        if schema is llm.PROOF_SCHEMA:
            return {"questions": list(self.proof or [])}
        if schema is llm.VALIDATE_SCHEMA:   # default: nothing wrong; tests set .validate to a reply
            return self.validate if self.validate is not None else {"issues": [], "cv": {}}
        if schema is llm.IV_SCHEMA:
            return {"role": "Contabilista", "company": "", "questions": ["Fale de si.", "Porquê esta vaga?", "Um defeito?"]}
        return "Texto gerado."

    def count(self, schema):
        return sum(c["schema"] is schema for c in self.calls)


@pytest.fixture
def fake_llm(monkeypatch):
    fake = FakeLLM()
    monkeypatch.setattr(llm, "_call", fake)
    return fake


WA_SECRET = "test-app-secret"


def wa_on(monkeypatch):
    """Turn WhatsApp on in app.py, as a deploy with all four settings would."""
    import app
    monkeypatch.setattr(app, "WA_TOKEN", "token")
    monkeypatch.setattr(app, "WA_PHONE_ID", "123")
    monkeypatch.setattr(app, "APP_SECRET", WA_SECRET)


def wa_post(client, payload, secret=WA_SECRET):
    """POST a webhook payload signed the way Meta signs it."""
    import hashlib
    import hmac
    import json
    raw = json.dumps(payload).encode()
    sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post("/webhook", content=raw,
                       headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig})


@pytest.fixture(autouse=True)
def plain_interview(monkeypatch):
    """Most tests walk the plain 6 questions. The AI interview by default
    (payments off) and the follow-ups have their own tests, which switch
    these back on."""
    import flow
    monkeypatch.setattr(flow, "AI_INTERVIEW_WHEN_FREE", False)
    monkeypatch.setattr(flow, "ASK_FOLLOW_UPS", False)


@pytest.fixture(autouse=True)
def _no_gap_questions(monkeypatch):
    """Most tests go straight from the draft to the review; tests of the gap
    questions turn them on with monkeypatch.setattr(flow, "FILL_GAPS", True)."""
    import flow
    monkeypatch.setattr(flow, "FILL_GAPS", False)
