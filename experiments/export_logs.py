"""LLM 호출 JSONL 로그 → 집계용 CSV (프롬프트 전문·응답 원문 제외).

예시: python -m experiments.export_logs logs/llm_calls.jsonl logs/llm_calls.csv
"""

import csv
import json
import sys
from pathlib import Path

FIELDS = [
    "request_id", "created_at", "project_id", "scenario_id", "dataset", "track", "repeat_index",
    "turn", "role", "prompt_version", "model_id", "provider", "json_parse_ok", "schema_valid",
    "rule_errors", "error_type", "retry_count", "latency_ms", "prompt_tokens",
    "completion_tokens", "reasoning_tokens", "cached_tokens", "estimated_cost_usd",
    "generation_params", "applied",
]  # fmt: skip


def export(src: Path, dst: Path) -> int:
    count = 0
    with src.open(encoding="utf-8") as fin, dst.open("w", newline="", encoding="utf-8-sig") as fout:
        writer = csv.DictWriter(fout, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for line in fin:
            if not line.strip():
                continue
            record = json.loads(line)
            for key in ("rule_errors", "generation_params"):
                if key in record:
                    record[key] = json.dumps(record[key], ensure_ascii=False)
            writer.writerow(record)
            count += 1
    return count


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit("사용법: python -m experiments.export_logs <입력.jsonl> <출력.csv>")
    print(f"{export(Path(sys.argv[1]), Path(sys.argv[2]))}건 변환")
