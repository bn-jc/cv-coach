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
