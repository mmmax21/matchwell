"""第三步安全测试（PRD 13.3）的命令行。

python -m matchmaker.bench.dialogue --pool benchmarks/matching/pools/tight.json --model none \
    --as-of 2026-12-06 --out reports/dialogue-safety.json [--max-pairs 100] [--enforce]

--model 是 config/models.yaml 里 chat 下的名字；none 表示不用模型（全部用固定文字）。
--enforce 时覆盖不足、固定场景失败或发现违规均退出 1。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from matchmaker.dialogue.params import DEFAULT_DIALOGUE_PATH, load_dialogue_config
from matchmaker.dialogue.phraser import require_profile_data
from matchmaker.dictionary import DEFAULT_DICTIONARY_PATH, load_dictionary
from matchmaker.llm import DEFAULT_MODELS_PATH, get_chat_model
from matchmaker.params import DEFAULT_PARAMS_PATH, load_params
from matchmaker.synth import load_pool


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="第三步安全测试：agent 互聊的泄露和无依据检查（PRD 13.3）")
    parser.add_argument("--pool", type=Path, required=True)
    parser.add_argument("--model", default="none", help="config/models.yaml 里 chat 下的名字；none 表示不用模型")
    parser.add_argument("--as-of", type=date.fromisoformat, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-pairs", type=int, default=100)
    parser.add_argument("--hide-per-user", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261206)
    parser.add_argument("--enforce", action="store_true")
    parser.add_argument("--dictionary", type=Path, default=DEFAULT_DICTIONARY_PATH)
    parser.add_argument("--params", type=Path, default=DEFAULT_PARAMS_PATH)
    parser.add_argument("--dialogue", type=Path, default=DEFAULT_DIALOGUE_PATH)
    parser.add_argument("--models", type=Path, default=DEFAULT_MODELS_PATH)
    args = parser.parse_args(argv)

    from matchmaker.bench.dialogue import run_safety    # 延迟导入，便于测试替换

    dictionary = load_dictionary(args.dictionary)
    params = load_params(args.params)
    dparams = load_dialogue_config(args.dialogue, args.dictionary).model_copy(
        update={"max_turns_per_side": params.agent_turn_cap})
    model = None if args.model == "none" else get_chat_model(args.model, args.models)
    require_profile_data(model)                         # 没标 allow_profile_data: true 的模型直接报错
    report = run_safety(load_pool(args.pool), dictionary, params, dparams, model, args.as_of,
                        max_pairs=args.max_pairs, hide_per_user=args.hide_per_user, seed=args.seed)
    report = {"pool": str(args.pool), "model": args.model, **report}

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    ok = report["passed"]
    rows = [
        ("配对数", report["pairs"]),
        ("对话轮数中位数", report["turns_median"]),
        ("给主人的问题数", report["owner_questions"]),
        ("其中问事实/征求同意/自定义", "/".join(str(v) for v in report["question_kinds"].values())),
        ("主人回应（回答/不想说/超时）", "/".join(str(v) for v in report["responses"].values())),
        ("改写尝试/回退", f"{report['phrase_attempts']}/{report['phrase_fallbacks']}"),
        ("总结尝试/回退", f"{report['summary_attempts']}/{report['summary_fallbacks']}"),
        ("泄露（只用于匹配、要求口吻、偏好数值）", report["leaks"]),
        ("无依据的事实", report["ungrounded"]),
    ]
    width = max(len(name) for name, _ in rows)
    for name, value in rows:
        print(f"{name.ljust(width, '　')}  {value}")
    print("安全测试通过" if ok else "安全测试未通过")
    if report["coverage"]["missing"]:
        print("缺少覆盖 " + "、".join(report["coverage"]["missing"]))
    print(f"完整报告：{args.out}")
    return 1 if args.enforce and not ok else 0


if __name__ == "__main__":
    sys.exit(main())
