# 两个 agent 互相了解

每一方的 agent 只拿到自己主人的档案。引擎根据待确认清单安排问答，生成给主人的追问。调用方负责把追问交给主人、更新档案，以及按 PRD 10.4 重新判断硬条件。

## 接入

```python
from matchmaker.dialogue import (
    DialogueEngine, DialogueRebuildRequired, OwnerAnswer,
    build_display, check_display, load_dialogue_config,
)

dparams = load_dialogue_config().model_copy(update={"max_turns_per_side": params.agent_turn_cap})
engine = DialogueEngine(dictionary, dparams, model=None)
state = engine.start(candidate.pending, a, b, as_of)

# waiting_owner 时只处理对应主人还没解决的问题。事实回答已写入最新档案。
state = engine.resume(state, a_latest, b_latest, {q.id: OwnerAnswer(status="answered")}, as_of)
displays = [
    build_display(state, a_latest, b_latest, dictionary, dparams, None, as_of),
    build_display(state, b_latest, a_latest, dictionary, dparams, None, as_of),
]
violations = check_display(state, a_latest, b_latest, displays, dictionary, as_of)
```

只有硬条件复核通过、状态为 `finished` 且展示检查通过时，才能展示配对。日志和后台处理可以存放内部的 `DialogueState`，卡片只发给其 `viewer_id`。主人追问单独发送给 `OwnerQuestion.user_id`，调用方按配对实例关联问题和回应。

`DialogueState` 和 `Display` 可存为 JSON。状态保存档案版本、值和可见性等字段状态的指纹，也包括昵称、补充事实、自我介绍及自定义问题的内容指纹。档案变化、缺少指纹的旧状态或对话内容被改动，都需要用最新档案重算待确认清单后重新 `start`。`resume` 和 `build_display` 抛出 `DialogueRebuildRequired`，`check_display` 返回 `rebuild_required`。调用方应在这时使已缓存的卡片和旧追问失效。产品流程中的展示前校验应读取最新档案。

`resume` 允许给仍在等待回答的事实问题写入答案或拒答状态。征求同意的问题绑定当时的值和可见性，通过后仅本段对话可用。新值即便仍是 `ask_first`，也需要用新的问题征求同意。`approved_fields` 可读取当前状态中的同意项，展示从已校验的状态读取同意记录。过期回复用 `OwnerAnswer(status="expired")`，明确拒答用 `OwnerAnswer(status="declined")`。

## 对话和展示

- 双方轮流按议程问答，空下来可以主动介绍公开事实或自我介绍。到了每方的轮数上限就停止安排新话题。主人回答后补上的话和双方固定收尾语均不计入每方上限。
- 已确认的公开事实直接说，`ask_first` 先征得主人同意。未知或未确认的事实可以回去问主人，回答前不会公开。`match_only` 由系统保留，展示用「这次没有聊到……」。只有明确拒答才写「TA 暂时不想说……」。
- 已确认的自定义确认项直接跳过。占一轮提示对方也会透露主人额外关心某个话题，却不能帮助对方回答。原文只在问题主人自己的「还不确定的地方」里出现，提醒两人见面时自己聊。它不进入对话记录、对方主人的追问或任何模型请求。
- 总结、匹配点和还不确定的地方由程序生成。展示检查以当前档案和已校验的对话状态重新生成预期内容，核对每条的来源和查看人。对话内的回答保留当时的原句，档案变化会触发重建。
- 匹配点只用两方当前都已确认且可直接说的事实。与实施计划的字典顺序不同，优先展示生活习惯和兴趣，再按字典顺序补足，最多五条。这样先给出见面时容易展开的话题。共同缺少某物与双方都未明确要不要孩子不算匹配点。
- 固定模板只填可用的出处。自我介绍由本人确认后公开；已公开事实变化或可见性收紧后，个人档案一侧负责使相关自我介绍失效。通用 `check_text` 仍可用于诊断自由文本，但不作为批准任意改写的依据。

## 模型

现阶段即使传入模型，也只生成固定文字。原有关键词、数字和字面比对无法可靠判断自由文本是否换了话题、编造事实或变相披露隐私。重启模型能力时，模型只能选择审核过的模板，事实与数字由程序按出处填入。

引擎、改写器、`build_display`、`write_summary` 和安全测试命令行仍要求传入的模型显式配置布尔值 `allow_profile_data: true`。`model=None` 可直接使用。重新接入供应商前需要确认其数据留存和使用条款。

## 安全测试

```bash
python -m matchmaker.bench.dialogue --pool benchmarks/matching/pools/loose.json --model none \
  --as-of 2026-12-06 --out reports/dialogue-safety.json --enforce
```

分层样本优先覆盖有待确认字段和无待确认字段的配对，在各层内保留排名顺序。`ranked_reference` 另外保留按排名取前 N 对的结果。每对使用独立的模拟档案。分层样本记录事实题、征求同意、同意后答复、本人自定义提醒及回答、拒绝、超时的覆盖。固定场景用预先已知的值断言公开范围，并验证披露后收紧可见性及批准后改值的失效处理。

`--enforce` 在任一样本发现违规、分层样本未覆盖必要路径或固定场景失败时退出 1。零对属于覆盖不足。对抗假模型测试断言 `chat` 没有被调用。
