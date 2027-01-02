

def test_notes_to_the_person_never_stay_in_the_cv():
    import llm
    """Reported: 'Nota: retirei algumas frases… diga-me…' landed in Outros."""
    cv = {"name": "B", "contact": "", "summary": "Vendedor na TMcel. Nota: retirei frases que não foram ditas.",
          "experience": [{"title": "Vendedor", "org": "TMcel", "dates": "", "details": ["Vendi telemóveis."]}],
          "education": [], "projects": [],
          "skills": ["Vendas: telemóveis", "Carta de condução", "Línguas: inglês"], "certifications": [],
          "languages": ["Inglês"],
          "extras": ["Nota: retirei algumas frases do CV anterior. Para o alongar sem inventar, diga-me: as datas."]}
    out = llm.tidy_sections(cv)
    assert out["extras"] == [] and out["summary"] == "Vendedor na TMcel."
    assert out["skills"] == ["Vendas: telemóveis"] and out["certifications"] == ["Carta de condução"]
    assert "Num CV, nunca escrevas notas" in llm.BASE_RULES


def test_the_validator_fixes_what_it_finds_and_keeps_a_clean_cv(fake_llm):
    import llm
    from conftest import FAKE_CV
    # nothing wrong: the CV stays as written, word for word
    cv = llm.draft_cv({"nome": "Ana Machava", "experiencia": "Estágio na KPMG, 2023"})
    assert cv["name"] == FAKE_CV["name"]
    check = [c for c in fake_llm.calls if c["kind"] == "validate_cv"][-1]
    assert "Dados da pessoa:" in check["user"] and "inventado" in check["system"]
    # an invented bullet: the corrected CV replaces it
    fixed = dict(FAKE_CV, summary="Estagiária de auditoria.")
    fake_llm.validate = {"issues": [{"problem": "inventado", "text": "Liderei uma equipa de 10"}], "cv": fixed}
    cv = llm.draft_cv({"nome": "Ana Machava"})
    assert cv["summary"] == "Estagiária de auditoria."
    # the check fails: the CV stands
    fake_llm.validate = "not a dict"
    assert llm.draft_cv({"nome": "Ana Machava"})["name"] == FAKE_CV["name"]


def test_every_revision_is_validated_too(fake_llm):
    import llm
    from conftest import FAKE_CV
    llm.revise_cv(dict(FAKE_CV), "Versão LONGA", {"nome": "Ana"})
    check = [c for c in fake_llm.calls if c["kind"] == "validate_cv"][-1]
    assert "Último pedido (um pedido de estilo" in check["user"]
