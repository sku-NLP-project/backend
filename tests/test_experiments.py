import csv
import json

import pytest

from experiments import run as exp_run
from experiments.export_logs import export

SCENARIO = {
    "scenario_id": "test_multi",
    "dataset": "dev",
    "track": "multi_turn",
    "applicable_versions": ["v3", "v4"],
    "execution": {
        "target_roles": ["Planner", "Interviewer", "Critic", "Writer"],
        "auto_confirm_drafts": True,
        "auto_confirm_suggestions": True,
        "invoke_critic_after_confirm": True,
        "invoke_evaluator_on_complete": True,
        "invoke_writer_on_complete": True,
    },
    "ground_truth": {"missing_categories": ["SECRET_GROUND_TRUTH"]},
    "turns": [
        {"turn": 1, "action": "analyze", "user_input": "산책 동행 앱"},
        {"turn": 2, "action": "send_message", "user_input": "대형견이 무서워요"},
        {"turn": 3, "action": "send_message_and_update", "user_input": "MVP는 매칭만"},
    ],
}


@pytest.fixture
def scenarios(tmp_path):
    root = tmp_path / "scenarios"
    root.mkdir()
    (root / "test_multi.json").write_text(json.dumps(SCENARIO, ensure_ascii=False), "utf-8")
    single = {**SCENARIO, "scenario_id": "test_single", "track": "single_turn"}
    single.update(applicable_versions=["v1", "v2", "v3", "v4"], turns=SCENARIO["turns"][:1])
    (root / "test_single.json").write_text(json.dumps(single, ensure_ascii=False), "utf-8")
    return root


def read_logs(out_dir):
    return [
        json.loads(line) for line in (out_dir / "raw_logs.jsonl").read_text("utf-8").splitlines()
    ]


def test_v4_chain_and_log_fields(scenarios, tmp_path, fake):
    out = exp_run.main(
        ["--version", "v4", "--scenarios-dir", str(scenarios), "--repeat", "2",
         "--output-dir", str(tmp_path / "out")]
    )  # fmt: skip
    logs = read_logs(out)
    multi = [(r["turn"], r["role"]) for r in logs if r["scenario_id"] == "test_multi"]
    assert multi[: len(multi) // 2] == [
        (1, "Planner"), (2, "Interviewer"), (3, "Interviewer"), (3, "Critic"),
        (3, "Evaluator"), (3, "Writer"),
    ]  # fmt: skip
    for record in logs:
        assert "SECRET_GROUND_TRUTH" not in record["rendered_user_input"]
        for key in ("scenario_id", "dataset", "track", "repeat_index", "state_before",
                    "state_after", "generation_params", "reasoning_tokens"):  # fmt: skip
            assert key in record
    with (out / "summary.csv").open(encoding="utf-8-sig") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 4 and {r["repeat_index"] for r in rows} == {"1", "2"}
    assert export(out / "raw_logs.jsonl", tmp_path / "logs.csv") == len(logs)


def test_single_versions_skip_critic(scenarios, tmp_path, fake):
    out = exp_run.main(
        ["--version", "v3", "--scenarios-dir", str(scenarios), "--repeat", "1",
         "--output-dir", str(tmp_path / "out")]
    )  # fmt: skip
    roles = [r["role"] for r in read_logs(out) if r["scenario_id"] == "test_multi"]
    assert roles == ["Single", "Single", "Single", "Evaluator", "Writer"]
    v3_inputs = [r["rendered_user_input"] for r in read_logs(out) if r["role"] == "Single"]
    assert any("Turn 1 사용자: 산책 동행 앱" in text for text in v3_inputs)

    out = exp_run.main(
        ["--version", "v1", "--scenarios-dir", str(scenarios), "--repeat", "1",
         "--output-dir", str(tmp_path / "out1")]
    )  # fmt: skip
    logs = read_logs(out)
    assert [r["scenario_id"] for r in logs][0] == "test_single"  # v1 비적용 시나리오 제외
    assert logs[0]["rendered_user_input"] == "[사용자 메시지]\n산책 동행 앱"


def test_real_provider_requires_yes(scenarios, tmp_path, monkeypatch):
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "llm_provider", "openai")
    with pytest.raises(SystemExit):
        exp_run.main(["--version", "v4", "--scenarios-dir", str(scenarios)])
