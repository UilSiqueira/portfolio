"""Judge calibration: the weighted agreement rates, the report over the committed sample,
and the labeling page staying blind (no model, stratum or judge verdict in it)."""

import json

from legal_chat.evals import judge_calibration as jc


def test_rates_are_weighted_by_stratum():
    # Two answers the author passes: the judge passes the heavy one and fails the light one.
    rows = [(True, True, 3.0), (True, False, 1.0), (False, False, 1.0), (False, True, 1.0)]
    rates = jc._rates(rows)
    assert rates["tpr"] == 0.75 and rates["tnr"] == 0.5
    assert (rates["human_pass"], rates["human_fail"], rates["agree"], rates["n"]) == (2, 2, 2, 4)


def test_no_author_fail_means_no_tnr():
    assert jc._rates([(True, True, 1.0)])["tnr"] is None


def test_the_committed_sample_has_its_strata_and_splits():
    items = jc.load_items()
    assert len(items) == 60
    assert {i["split"] for i in items} == {"train", "dev", "test"}
    assert sum(i["split"] == "test" for i in items) == 25
    assert {i["stratum"] for i in items} == set(jc.STRATA)
    assert all(set(i["judge"]) == set(jc.CRITERIA) for i in items)


def test_report_compares_labels_with_the_judge(tmp_path):
    items = jc.load_items()
    # The author agrees with the judge everywhere: every rate that exists is 1.
    labels = {i["item"]: dict(i["judge"]) for i in items}
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"labels": labels}), encoding="utf-8")
    result = jc.report(path)
    assert result["labeled"] == 60
    for c in jc.CRITERIA:
        assert result["all"][c]["agree"] == 60
        assert result["all"][c]["tpr"] in (1.0, None) and result["all"][c]["tnr"] in (1.0, None)


def test_the_page_is_blind(tmp_path):
    out = jc.page(out=tmp_path / "page.html")
    html = out.read_text(encoding="utf-8")
    data = json.loads(html.split('type="application/json">')[1].split("</script>")[0])
    assert len(data) == 60
    assert set(data[0]) == {"item", "question", "reference", "answer", "sources"}
    assert "deepseek" not in html and "mistral-large" not in html


def test_merge_keeps_the_authors_review_over_the_base(tmp_path):
    base = tmp_path / "base.json"
    base.write_text(json.dumps({"labeler": "claude", "labels": {
        "a01": {"correct": True, "faithful": True, "general": True},
        "a02": {"correct": True, "faithful": False, "general": True},
    }}), encoding="utf-8")  # fmt: skip
    review = tmp_path / "review.json"
    review.write_text(json.dumps({"labels": {
        "a02": {"correct": True, "faithful": True, "general": True, "note": "ok"},
        "a03": {"correct": True},  # incomplete: ignored
    }}), encoding="utf-8")  # fmt: skip
    merged = jc.merge(base, review, out=tmp_path / "labels.json")
    assert merged["labels"]["a01"]["by"] == "claude"
    assert merged["labels"]["a02"]["by"] == "author" and merged["labels"]["a02"]["faithful"]
    assert merged["labels"]["a02"]["base"]["faithful"] is False
    assert "a03" not in merged["labels"] and "re-labeled" in merged["labeler"]


def test_disagreements_and_the_filtered_page(tmp_path):
    items = jc.load_items()
    labels = {i["item"]: dict(i["judge"]) for i in items}
    first = items[0]["item"]
    labels[first]["general"] = not labels[first]["general"]
    path = tmp_path / "labels.json"
    path.write_text(json.dumps({"labels": labels}), encoding="utf-8")
    only = jc.disagreements(path)
    assert only == [first]
    html = jc.page(out=tmp_path / "page.html", only=only).read_text(encoding="utf-8")
    data = json.loads(html.split('type="application/json">')[1].split("</script>")[0])
    assert [d["item"] for d in data] == [first]


def test_rejudge_scores_a_prompt_against_the_labels(tmp_path):
    from types import SimpleNamespace

    prompt = tmp_path / "p.md"
    prompt.write_text("judge", encoding="utf-8")
    seen = []

    def generate(system, user):  # fails everything; no JSON for the first answer
        seen.append(user)
        if len(seen) == 1:
            return SimpleNamespace(text="sem json")
        return SimpleNamespace(text='{"claims": [], "faithful": false}')

    result = jc.rejudge(prompt, "dev", generate=generate)
    dev = [i for i in jc.load_items() if i["split"] == "dev"]
    assert len(result["rows"]) == len(dev) and len(result["unjudged"]) == 1
    assert result["new"]["tpr"] in (0.0, None)  # never passes
    assert result["new"]["tnr"] in (1.0, None)
    assert "<trechos_citados>" in seen[0] and "<resposta>" in seen[0]


def test_parse_verdict():
    assert jc.parse_verdict('x {"faithful": true, "claims": []} y', "faithful")[0] is True
    assert jc.parse_verdict('{"faithful": "sim"}', "faithful")[0] is None
    assert jc.parse_verdict("{broken", "faithful")[0] is None


def test_the_claims_decide_the_faithful_verdict():
    supported = '{"claims": [{"claim": "a", "supported": true}], "faithful": false}'
    unsupported = '{"claims": [{"claim": "a", "supported": false}], "faithful": true}'
    assert jc.parse_verdict(supported, "faithful")[0] is True
    assert jc.parse_verdict(unsupported, "faithful")[0] is False


def test_an_answer_with_the_no_basis_marker_is_not_faithful():
    assert jc.marked_no_basis("Depende do caso [cdc:art-49]. SEM_BASE")
    assert not jc.marked_no_basis("SEM_BASE")
    assert not jc.marked_no_basis("O prazo é de 7 dias [cdc:art-49].")


def test_the_judge_sees_the_scope_of_each_decree():
    chunks = {"dec-11034:art-13": {"text": "sete dias"}, "dec-11034:art-1": {"text": "SAC"}}
    item = {"cited": ["dec-11034:art-13"], "expected": [], "question": "q", "answer": "r"}
    text = jc.judge_input(item, chunks)
    assert "<ambito>\n[dec-11034:art-1] SAC\n</ambito>" in text
