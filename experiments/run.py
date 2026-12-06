"""V1~V4 비교 실험 실행기 (evaluation README의 `experiments.run` I/O 계약).

예시:
    LLM_PROVIDER=mock python -m experiments.run --version v4 \
        --scenarios-dir ../evaluation/scenarios --dataset dev --repeat 3

- 시나리오 JSON의 execution·turns 기준으로 역할 호출. ground_truth는 LLM 입력에 사용하지 않음
- 자동 확정(auto_confirm_*)은 실험 전용이며 서비스 상태 전환 로직과 무관
- 실험에서는 스키마 통과 응답을 상태에 반영하고, 개수 상한 등 규칙 위반은 rule_errors로 기록
- 실제 API 호출(provider != mock)은 --yes 없이는 실행하지 않음
"""

import argparse
import copy
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

from app.core.config import BASE_DIR, get_settings
from app.core.constants import PROMPT_VERSIONS, SINGLE_VERSIONS, ItemStatus, Role
from app.llm import inputs
from app.llm.client import LLMResult, call_llm, generation_params, write_log

SUMMARY_FIELDS = [
    "run_key", "scenario_id", "dataset", "track", "prompt_version", "model_id", "repeat_index",
    "call_count", "schema_pass_rate", "rule_violation_count", "error_count", "total_latency_ms",
    "total_prompt_tokens", "total_completion_tokens", "total_reasoning_tokens", "total_cost_usd",
    "final_confirmed_count", "final_next_stage",
]  # fmt: skip


class BudgetExceeded(RuntimeError):
    pass


def load_scenarios(root: Path, dataset: str | None, track: str | None, version: str) -> list[dict]:
    scenarios = []
    for path in sorted(root.rglob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        if dataset and data.get("dataset") != dataset:
            continue
        if track and data.get("track") != track:
            continue
        if version not in data.get("applicable_versions", []):
            continue
        scenarios.append(data)
    return scenarios


class ScenarioRun:
    def __init__(self, scenario: dict, version: str, repeat_index: int, runner: "Runner"):
        self.s = scenario
        self.exec = scenario["execution"]
        self.version = version
        self.repeat_index = repeat_index
        self.runner = runner
        self.state = inputs.empty_state()
        self.turns: list[tuple[int, str, str]] = []
        self.title = ""
        self.results: list[LLMResult] = []
        self.next_stage = ""

    def call(self, role: Role, user_input: str, turn: int, text: str = "", **kw) -> LLMResult:
        self.runner.check_budget()
        before = copy.deepcopy(self.state)
        # context는 Mock provider 전용 (실제 provider는 user_input만 사용)
        context = {
            "state": before,
            "user_message": text,
            "confirmed": kw.get("confirmed"),
            "title": self.title,
        }
        result = call_llm(
            role,
            self.version,
            user_input,
            state_before=before,
            settings=self.runner.settings,
            context=context,
            defer_log=True,
            log_extra={
                "scenario_id": self.s["scenario_id"],
                "dataset": self.s["dataset"],
                "track": self.s["track"],
                "repeat_index": self.repeat_index,
                "turn": turn,
            },
            **kw,
        )
        self.results.append(result)
        self.runner.spent += result.estimated_cost_usd
        return result

    def log(self, result: LLMResult) -> None:
        write_log(self.runner.log_path, {**result.log_record, "state_after": self.state})

    def apply(self, items, confirm: bool) -> None:
        status = ItemStatus.CONFIRMED if confirm else ItemStatus.DRAFT
        for item in items:
            self.state[item.category.value] = {"status": status.value, "content": item.content}

    def run(self) -> None:
        turns = self.s["turns"]
        for t in turns:
            no, text, action = t["turn"], t["user_input"], t["action"]
            history = inputs.format_history(self.turns)
            question = ""
            confirm = (
                self.exec["auto_confirm_drafts"]
                if no == 1
                else self.exec["auto_confirm_suggestions"]
            )
            if self.version in SINGLE_VERSIONS:
                r = self.call(
                    Role.SINGLE, inputs.single_input(self.version, history, text), no, text
                )
                if r.schema_valid:
                    self.apply(r.output.drafts, confirm)
                    self.title = self.title or r.output.project_title
            elif no == 1:
                r = self.call(Role.PLANNER, inputs.planner_input(text), no, text)
                if r.schema_valid:
                    self.apply(r.output.drafts, confirm)
                    self.title = r.output.project_title
            else:
                r = self.call(
                    Role.INTERVIEWER, inputs.interviewer_input(self.state, history, text), no, text
                )
                if r.schema_valid:
                    self.apply(r.output.suggestions, confirm)
            if r.schema_valid:
                question = r.output.next_question.strip()
                self.next_stage = str(r.output.next_stage)
            self.log(r)
            self.turns.append((no, text, question))

            # V1~V3는 1회 호출 응답 안에서 이슈를 평가하므로 Critic 연쇄 호출 생략
            has_confirmed = any(v["status"] == ItemStatus.CONFIRMED for v in self.state.values())
            if (
                self.version == "v4"
                and self.exec["invoke_critic_after_confirm"]
                and has_confirmed
                and (len(turns) == 1 or no == len(turns) or action == "send_message_and_update")
            ):
                hist = inputs.format_history(self.turns)
                self.log(self.call(Role.CRITIC, inputs.critic_input(self.state, hist), no))

        # on_complete = 시나리오 종료 시점 (기획 완료 판정과 별개)
        last = turns[-1]["turn"]
        if self.exec["invoke_evaluator_on_complete"]:
            self.log(self.call(Role.EVALUATOR, inputs.evaluator_input(self.state), last))
        if self.exec["invoke_writer_on_complete"]:
            # V3 최종 기획서도 V4 Writer 공통 사용 (서버 누적 상태 전달)
            confirmed = inputs.confirmed_categories(self.state)
            self.log(
                self.call(
                    Role.WRITER,
                    inputs.writer_input(self.title, self.state),
                    last,
                    confirmed=confirmed,
                )
            )

    def summary(self) -> dict:
        rs = self.results
        model_id = rs[0].model_id if rs else ""
        return {
            "run_key": f"{self.s['scenario_id']}__{self.version}__{model_id}__r{self.repeat_index}",
            "scenario_id": self.s["scenario_id"],
            "dataset": self.s["dataset"],
            "track": self.s["track"],
            "prompt_version": self.version,
            "model_id": model_id,
            "repeat_index": self.repeat_index,
            "call_count": len(rs),
            "schema_pass_rate": round(sum(r.schema_valid for r in rs) / len(rs), 4) if rs else 0,
            "rule_violation_count": sum(bool(r.rule_errors) for r in rs),
            "error_count": sum(r.error_type is not None and not r.schema_valid for r in rs),
            "total_latency_ms": round(sum(r.latency_ms for r in rs), 2),
            "total_prompt_tokens": sum(r.prompt_tokens for r in rs),
            "total_completion_tokens": sum(r.completion_tokens for r in rs),
            "total_reasoning_tokens": sum(r.reasoning_tokens for r in rs),
            "total_cost_usd": round(sum(r.estimated_cost_usd for r in rs), 6),
            "final_confirmed_count": sum(
                v["status"] == ItemStatus.CONFIRMED for v in self.state.values()
            ),
            "final_next_stage": self.next_stage,
        }


class Runner:
    def __init__(self, max_cost_usd: float, out_dir: Path):
        self.settings = get_settings()
        self.max_cost_usd = max_cost_usd
        self.spent = 0.0
        self.out_dir = out_dir
        self.log_path = out_dir / "raw_logs.jsonl"

    def check_budget(self) -> None:
        if self.spent >= self.max_cost_usd:
            raise BudgetExceeded(f"추정 비용 ${self.spent:.4f}가 상한 ${self.max_cost_usd}에 도달")


def main(argv: list[str] | None = None) -> Path:
    parser = argparse.ArgumentParser(description="IDEON V1~V4 실험 실행기")
    parser.add_argument("--version", required=True, choices=PROMPT_VERSIONS)
    parser.add_argument("--scenarios-dir", required=True, type=Path)
    parser.add_argument("--dataset", choices=["dev", "eval"])
    parser.add_argument("--track", choices=["single_turn", "multi_turn"])
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--max-cost-usd", type=float, default=1.0)
    parser.add_argument("--output-dir", type=Path, default=BASE_DIR / "experiments" / "results")
    parser.add_argument("--yes", action="store_true", help="실제 API 호출 승인")
    args = parser.parse_args(argv)

    settings = get_settings()
    scenarios = load_scenarios(args.scenarios_dir, args.dataset, args.track, args.version)
    if not scenarios:
        sys.exit("조건에 맞는 시나리오가 없습니다.")
    turns = sum(len(s["turns"]) for s in scenarios)
    print(
        f"provider={settings.llm_provider} model={settings.llm_model or '-'} "
        f"effort={settings.llm_reasoning_effort} version={args.version} "
        f"scenarios={len(scenarios)} turns={turns} repeat={args.repeat}"
    )
    if settings.llm_provider != "mock" and not args.yes:
        sys.exit("실제 API 호출은 크레딧을 사용합니다. 확인 후 --yes 옵션으로 다시 실행하세요.")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.output_dir / args.version / stamp
    out_dir.mkdir(parents=True, exist_ok=True)
    runner = Runner(args.max_cost_usd, out_dir)
    (out_dir / "run_config.json").write_text(
        json.dumps(
            {
                "prompt_version": args.version,
                "model_id": settings.llm_model or settings.llm_provider,
                "generation_params": generation_params(settings),
                "scenario_ids": [s["scenario_id"] for s in scenarios],
                "repeat": args.repeat,
                "max_cost_usd": args.max_cost_usd,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    rows: list[dict] = []
    try:
        # repeat → scenario 순으로 실행해 예산 중단 시에도 시나리오 간 균형 유지
        for repeat_index in range(1, args.repeat + 1):
            for scenario in scenarios:
                run = ScenarioRun(scenario, args.version, repeat_index, runner)
                try:
                    run.run()
                finally:
                    if run.results:
                        rows.append(run.summary())
    except BudgetExceeded as exc:
        print(f"중단: {exc}")

    with (out_dir / "summary.csv").open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=SUMMARY_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"완료: {len(rows)}회 실행, 추정 비용 ${runner.spent:.4f} → {out_dir}")
    return out_dir


if __name__ == "__main__":
    main()
