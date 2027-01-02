import json

import pytest

import gap

CATALOGUE = [
    {"id": "py", "title": "Python", "provider": "Kaggle", "url": "https://x/py",
     "language": "en", "cost": "free", "skills": ["python", "programação"]},
    {"id": "xl", "title": "Excel", "provider": "Coursera", "url": "https://x/xl",
     "language": "pt", "cost": "paid_aid", "skills": ["excel", "folha de cálculo"]},
]
CV = "Ana. Licenciatura em Contabilidade, UEM. Competências: Excel, atendimento ao cliente."


def test_normalize_strips_accents_and_case():
    assert gap.normalize("Programação AVANÇADA, C++!") == "programacao avancada c++"


@pytest.mark.parametrize("req,status", [
    ("Licenciatura em Contabilidade", gap.MATCHED),
    ("Excel avançado", gap.PARTIAL),          # level word is not ignored
    ("Python", gap.MISSING),
    ("Experiência mínima de 2 anos em vendas", gap.MISSING),
    ("Bom atendimento ao cliente", gap.MATCHED),  # 'bom' is a stopword
])
def test_keyword_judge(req, status):
    assert gap.judge_by_keywords(req, CV)[0] == status


def test_keyword_match_is_whole_word():
    # 'sql' must not match inside 'mysqlx'
    assert gap.judge_by_keywords("SQL", "mysqlx")[0] == gap.MISSING


def test_partial_reason_keeps_original_words():
    status, reason = gap.judge_by_keywords("Excel avançado", CV)
    assert reason == "falta: avançado"


def test_courses_for_matches_tags_in_both_languages():
    assert gap.courses_for("Conhecimentos de programação", CATALOGUE) == ["py"]
    assert gap.courses_for("Excel avançado", CATALOGUE) == ["xl"]
    assert gap.courses_for("Carta de condução", CATALOGUE) == []


def test_no_course_for_degrees_or_licences():
    cat = CATALOGUE + [{"id": "acc", "title": "Contabilidade", "provider": "X", "url": "https://x/acc",
                        "language": "pt", "cost": "free", "skills": ["contabilidade", "condução"]}]
    assert gap.courses_for("Licenciatura em Contabilidade", cat) == []
    assert gap.courses_for("Carta de condução", cat) == []
    assert gap.courses_for("Contabilidade", cat) == ["acc"]
    judge = lambda r, c, k: [{"requirement": r[0], "status": "missing", "reason": "",  # noqa: E731
                              "course_ids": ["acc"]}]
    assert gap.analyse(["Licenciatura em Contabilidade"], "", cat, judge=judge)[0]["courses"] == []


def test_courses_prefer_free_and_portuguese_and_cap_at_two():
    cat = [{"id": i, "title": i, "provider": "X", "url": "https://x/" + i, "language": lang,
            "cost": cost, "skills": ["excel"]}
           for i, lang, cost in [("paid-en", "en", "paid_aid"), ("free-en", "en", "free"),
                                 ("free-pt", "pt", "free"), ("paid-pt", "pt", "paid_aid")]]
    assert gap.courses_for("Excel", cat) == ["free-pt", "free-en"]


def test_analyse_without_judge_uses_keywords():
    report = gap.analyse(["Python", "Excel"], CV, CATALOGUE)
    assert [r["status"] for r in report] == [gap.MISSING, gap.MATCHED]
    assert report[0]["courses"] == ["py"]
    assert report[1]["courses"] == []   # matched -> no course


def test_analyse_with_llm_judge_drops_invented_course_ids():
    def judge(reqs, cv, cat):
        return [{"requirement": "Python", "status": "missing", "reason": "",
                 "course_ids": ["invented-course", "py"]},
                {"requirement": "Excel", "status": "partial", "reason": "nível básico",
                 "course_ids": ["also-invented"]}]
    report = gap.analyse(["Python", "Excel"], CV, CATALOGUE, judge=judge)
    assert report[0]["courses"] == ["py"]
    # all LLM ids invalid -> falls back to catalogue tag match
    assert report[1]["courses"] == ["xl"]
    assert report[1]["reason"] == "nível básico"


def test_analyse_matched_by_llm_gets_no_courses():
    judge = lambda r, c, k: [{"requirement": "Python", "status": "matched",  # noqa: E731
                              "reason": "", "course_ids": ["py"]}]
    assert gap.analyse(["Python"], CV, CATALOGUE, judge=judge)[0]["courses"] == []


@pytest.mark.parametrize("judge", [
    lambda r, c, k: (_ for _ in ()).throw(RuntimeError("api down")),
    lambda r, c, k: [],  # wrong length
])
def test_analyse_falls_back_when_judge_fails(judge):
    report = gap.analyse(["Python", "Excel"], CV, CATALOGUE, judge=judge)
    assert [r["status"] for r in report] == [gap.MISSING, gap.MATCHED]


def test_analyse_bad_status_falls_back_per_item():
    judge = lambda r, c, k: [{"requirement": "Excel", "status": "maybe",  # noqa: E731
                              "reason": "", "course_ids": []}]
    assert gap.analyse(["Excel"], CV, CATALOGUE, judge=judge)[0]["status"] == gap.MATCHED


def test_format_report_says_when_no_course_fits():
    report = gap.analyse(["Python", "Carta de condução"], CV, CATALOGUE)
    out = gap.format_report(report, CATALOGUE, "Contabilista")
    assert "*Vaga: Contabilista*" in out
    assert "Cumpre 0 de 2" in out
    assert "https://x/py" in out
    assert "Sem curso no nosso catálogo para: Carta de condução." in out


def test_format_report_all_matched():
    report = gap.analyse(["Excel"], CV, CATALOGUE)
    out = gap.format_report(report, CATALOGUE)
    assert "cobre todos os requisitos" in out
    assert "Cursos sugeridos" not in out


def test_report_only_suggests_catalogue_urls():
    report = gap.analyse(["Python", "Excel avançado", "SQL"], CV, CATALOGUE)
    out = gap.format_report(report, CATALOGUE)
    urls = [w for w in out.split() if w.startswith("http")]
    assert set(urls) <= {c["url"] for c in CATALOGUE}


def test_report_shows_city_and_flags_unchecked_links():
    cat = [
        {"id": "loc", "title": "HST", "provider": "Escola X", "url": "https://x.mz/hst", "language": "pt",
         "cost": "unknown", "skills": ["hst"], "verified": True, "local": True, "where": "Maputo"},
        {"id": "unv", "title": "Canalização", "provider": "Instituto Y", "url": "https://y.mz/", "language": "pt",
         "cost": "unknown", "skills": ["canalização"], "verified": False, "local": True},
    ]
    out = gap.format_report(gap.analyse(["HST", "Canalização"], CV, cat), cat)
    assert "Escola X, preço a confirmar, PT, Maputo\n  https://x.mz/hst\n" in out + "\n"
    assert "https://y.mz/ (link por confirmar)" in out
    assert "https://x.mz/hst (link" not in out


@pytest.mark.parametrize("requirement,expected", [
    ("Conhecimentos de Primavera", "above-primavera"),
    ("Higiene e segurança no trabalho", "above-hst"),
    ("Experiência em logística", "above-logistica"),
    ("Canalização", "ifpelac-profissional"),
    ("Electricidade", "itec-eletricidade"),
    ("Monitoria e avaliação", "above-meal"),
])
def test_real_catalogue_has_local_courses_for_common_job_skills(requirement, expected):
    assert expected in gap.courses_for(requirement, gap.load_courses())


def _course(cid, skills, cost="free", local=False, verified=True):
    return {"id": cid, "title": cid, "provider": "P", "url": f"https://x.mz/{cid}", "language": "pt",
            "cost": cost, "skills": skills, "verified": verified, "local": local}


def _suggested(reqs, cat, judge=None):
    out = gap.format_report(gap.analyse(reqs, CV, cat, judge=judge), cat)
    return [w.rsplit("/", 1)[-1] for w in out.split() if w.startswith("https://x.mz/")]


def test_report_adds_a_local_course_when_free_ones_win():
    cat = [_course("free1", ["powerpoint"]), _course("free2", ["powerpoint"]),
           _course("loc", ["powerpoint"], cost="unknown", local=True)]
    assert _suggested(["PowerPoint"], cat) == ["free1", "free2", "loc"]


def test_local_course_takes_the_last_slot_when_the_list_is_full():
    cat = [_course(f"f{i}", ["excel", "ingles", "sql"][i // 2:i // 2 + 1]) for i in range(6)]
    cat.append(_course("loc", ["sql"], cost="paid", local=True))
    shown = _suggested(["Excel", "Inglês", "SQL"], cat)
    assert len(shown) == gap.MAX_COURSES_SHOWN and shown[-1] == "loc"


def test_no_extra_local_course_when_one_is_already_shown_or_none_fits():
    cat = [_course("loc", ["powerpoint"], local=True), _course("free", ["powerpoint"]),
           _course("loc-sql", ["sql"], cost="paid", local=True)]
    assert _suggested(["PowerPoint"], cat) == ["loc", "free"]
    assert _suggested(["Python"], cat + [_course("py", ["python"])]) == ["py"]


def test_local_pick_prefers_checked_links_and_works_with_the_llm_judge():
    cat = [_course("free", ["excel"]), _course("unchecked", ["excel"], local=True, cost="unknown", verified=False),
           _course("checked", ["excel"], local=True, cost="unknown")]
    judge = lambda reqs, cv, c: [{"status": "missing", "reason": "", "course_ids": ["free"]}]
    assert _suggested(["Excel"], cat, judge=judge) == ["free", "checked"]


def test_more_specific_tag_wins_a_tie():
    cat = [_course("basic", ["excel"]), _course("advanced", ["excel avançado", "excel"])]
    assert gap.courses_for("Excel avançado", cat) == ["advanced", "basic"]
    assert gap.courses_for("Excel", cat) == ["basic", "advanced"]


def test_real_catalogue_is_valid():
    courses = gap.load_courses()
    ids = [c["id"] for c in courses]
    assert len(ids) == len(set(ids)), "duplicate course ids"
    for c in courses:
        assert {"id", "title", "provider", "url", "language", "cost", "skills", "verified"} <= c.keys()
        assert c["url"].startswith("https://")
        assert c["language"] in {"pt", "en"}
        assert c["cost"] in gap.COST
        assert c["skills"] and all(isinstance(t, str) and t for t in c["skills"])
        assert isinstance(c["verified"], bool)
        if not c["verified"]:
            assert c.get("note"), f"{c['id']}: unchecked links need a note saying what to confirm"
    json.dumps(courses)


# ---------- Requirement kinds (required / advantage, skill / condition) ----------

SALES_REQS = [
    {"text": "12ª classe concluída", "kind": "required", "type": "skill"},
    {"text": "Informática (Office e Internet)", "kind": "required", "type": "skill"},
    {"text": "Comunicação e influência", "kind": "required", "type": "skill"},
    {"text": "Possuir computador e smartphone", "kind": "required", "type": "condition"},
    {"text": "Contrato a prazo incerto", "kind": "required", "type": "condition"},
    {"text": "Inglês", "kind": "advantage", "type": "skill"},
    {"text": "Residência em Maputo", "kind": "advantage", "type": "condition"},
]


def _sales_judge(seen):
    def judge(reqs, cv, cat):
        seen.append(list(reqs))
        table = {
            "12ª classe concluída": ("matched", "", ""),
            "Informática (Office e Internet)": ("partial", "Office não aparece", "Se usa Word, acrescente-o."),
            "Comunicação e influência": ("missing", "", "Se fez apresentações, mencione-as."),
            "Inglês": ("missing", "", "Se fala inglês, indique o nível."),
        }
        return [{"requirement": r, "status": table[r][0], "reason": table[r][1],
                 "tip": table[r][2], "course_ids": []} for r in reqs]
    return judge


def test_conditions_are_not_judged_and_advantages_not_counted():
    seen = []
    report = gap.analyse(SALES_REQS, CV, CATALOGUE, judge=_sales_judge(seen))
    assert seen == [["12ª classe concluída", "Informática (Office e Internet)",
                     "Comunicação e influência", "Inglês"]]
    out = gap.format_report(report, CATALOGUE, "Representante de Vendas")
    assert "Cumpre 1 de 3 requisitos obrigatórios (1 em parte)." in out
    assert "🟡 Informática (Office e Internet) · importante: Office não aparece\n   → Se usa Word, acrescente-o." in out
    assert "*Vantagens (não obrigatórias)*\n❌ Inglês\n   → Se fala inglês" in out
    assert "• Possuir computador e smartphone" in out and "• Residência em Maputo" in out
    assert "❌ Possuir" not in out and "❌ Residência" not in out
    assert "Sem curso no nosso catálogo" not in out      # every gap has a tip instead
    assert "acrescente-o ao CV antes de se candidatar" in out


def test_keyword_fallback_also_skips_conditions():
    report = gap.analyse(SALES_REQS, CV, CATALOGUE)
    assert [r["status"] for r in report if r["type"] == "condition"] == ["condition"] * 3


def test_each_gap_gets_a_course_before_second_choices():
    cat = [_course("xl1", ["excel"]), _course("xl2", ["excel"]),
           _course("py1", ["python"]), _course("sq1", ["sql"])]
    assert _suggested(["Excel avançado", "Python", "SQL"], cat) == ["xl1", "py1", "sq1"]


def test_all_required_met_even_with_missing_advantages():
    reqs = [{"text": "Excel", "kind": "required", "type": "skill"},
            {"text": "Python", "kind": "advantage", "type": "skill"}]
    out = gap.format_report(gap.analyse(reqs, CV, CATALOGUE), CATALOGUE)
    assert "Cumpre 1 de 1 requisitos obrigatórios." in out
    assert "cobre todos os requisitos obrigatórios" in out
    assert "https://x/py" in out                           # a course for the advantage


def test_bad_kind_or_type_from_the_model_means_required_skill():
    item = gap._as_item({"text": "SQL", "kind": "must", "type": "?"})
    assert item == {"requirement": "SQL", "kind": "required", "type": "skill", "importance": 3}
