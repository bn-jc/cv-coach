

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
