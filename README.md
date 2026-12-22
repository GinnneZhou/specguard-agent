# SpecGuard：面向 Python 开发助手的测试审查与反馈修复

SpecGuard 是一个 Python 函数开发助手，支持代码生成、测试生成、规格审查、隔离执行和反馈修复。项目比较四种策略，研究在相同推理预算上限下，测试审查对误修率和最终代码正确率的影响。

v0.3 在模型评审前增加了[公开样例冲突检查](#mbpp-公开断言对照实验)，并用 Qwen2.5-0.5B 测量交换答案顺序对判断的影响。7B 模型的代码生成与修复实验尚未开展。

## 快速开始

核心模块使用 Python 3.9+ 标准库，推荐 Python 3.11。以下命令在项目根目录执行：

```bash
python -m unittest discover -s tests -v
python -m specguard smoke --out runs/my-smoke
python -m specguard web --backend replay --port 7860
```

打开 <http://127.0.0.1:7860>，选择“加法函数”或“回文判断”，查看初始代码、测试审查和修复结果。`replay` 使用预设响应和模拟 token 计数，无需模型服务。每次 smoke 使用新的输出目录。

## MBPP 公开断言对照实验

以 MBPP/511 为例，公开样例是 `assert find_Min_Sum(12) == 7`。生成测试把 `7` 写成 `8` 时，单看语法，这两条断言都合法。现在 `gated` 会先比对函数调用的语法树。如果与公开样例的调用相同，期望值却不相等，就记录 `public_expected_conflict`，跳过这条测试的模型评审和执行。其余通过静态检查的测试仍需评审。

在 MBPP 验证集各题的第一条公开测试上比较两种规则：

| 输入 | 仅检查结构：通过数 | 加入公开样例检查：通过数 |
|---|---:|---:|
| 原始断言 | 88/90 | 88/90 |
| 保留调用，改成同类型的不同期望值 | 88/88 | 0/88 |
| 把结果与函数调用自身比较 | 0/88 | 0/88 |

MBPP/533 使用类型对象作参数，MBPP/596 使用计算表达式作期望值，均不符合字面量要求。只对其余 88 题构造变体。新规则只处理同一调用的冲突，例如不能据此推算 `find_Min_Sum(13)` 的正确结果。

[复现脚本](scripts/audit_mbpp_assertions.py)会核对[公开输入的 SHA256](reports/mbpp-dev-manifest.json)。已有数据时跳过第一行。两次运行分别对应[结构检查](reports/mbpp-assertion-audit.json)和[公开样例检查](reports/mbpp-public-audit.json)，每次 266 条，不调用模型或执行题目代码。

```bash
python3 scripts/prepare_data.py mbpp --split validation --output data/prepared/mbpp-dev
python3 scripts/audit_mbpp_assertions.py
python3 scripts/audit_mbpp_assertions.py --check-public
cmp runs/mbpp-assertion-audit.json reports/mbpp-assertion-audit.json
cmp runs/mbpp-public-audit.json reports/mbpp-public-audit.json
```

### 交换选项后，模型还选同一个值吗？

在同一批 88 道题上，用 [Qwen2.5-0.5B 基座模型](https://huggingface.co/Qwen/Qwen2.5-0.5B)对原值和改动值做二选一，每题交换一次选项顺序。只给需求时选中原值 88/176 次，附上公开样例后为 89/176 次。两组均有 85/88 题始终选 A，只有 1/88 题在两种顺序下都选对。这个实验测量特定提示下的选项偏好，未运行 7B 编程助手或评估代码修复成功率。

![按题比较交换顺序前后的分数差](submissions/SX2624010-assets/mbpp-choice-order.png)

[打分脚本](scripts/probe_mbpp_choices.py)使用独立的 CPU 环境（本次为 Python 3.10.20，FP32，4 线程）。首次运行下载固定版本权重；已缓存时可加 `--offline`。

```bash
python3.10 -m venv .venv-probe
source .venv-probe/bin/activate
python -m pip install torch==2.9.1 transformers==4.57.1
python scripts/probe_mbpp_choices.py
```

结果写入 `runs/mbpp-choices.json`。[本次记录](reports/mbpp-choices.json)包含模型版本、汇总和逐题分数。数组内依次为原值放在 A、B 时的分数差 `logit(" A") − logit(" B")`。正值选 A，负值选 B。比较不同环境的结果时留意接近零的分数，计时也随硬件变化。

## 模型运行

模型配置为 [Qwen2.5-Coder-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct)，运行环境为 Linux/WSL2、NVIDIA GPU、Python 3.11 和 Docker。`configs/single_24gb.json` 是单卡 24GB 的起始配置，实际显存需求尚待测量。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-gpu.txt
docker build -t specguard-sandbox:py311 -f docker/Dockerfile .
python -m specguard doctor
bash scripts/start_model.sh
```

另开终端，激活同一环境：

```bash
python scripts/prepare_data.py mbpp --split validation --output data/prepared/mbpp-dev
python -m specguard run --tasks data/prepared/mbpp-dev/tasks.jsonl --method gated --limit 5 --out runs/gpu-smoke
python -m specguard evaluate --results runs/gpu-smoke/results.jsonl --hidden data/prepared/mbpp-dev/evaluator/hidden.jsonl --references data/prepared/mbpp-dev/evaluator/references.jsonl --out runs/gpu-smoke/evaluated.jsonl
python -m specguard web --backend http --port 7860
```

模型服务使用兼容 Chat Completions 的 HTTP 接口，默认连接本机。需要认证时，通过环境变量 `SPECGUARD_API_KEY` 设置密钥。

首次运行先检查 5 个任务的 HTTP/Docker 状态，并保存 `nvidia-smi`、`python -m pip freeze` 和原始日志。默认上下文长度为 8192、单并发、显存利用率 0.85；显存不足时可缩短上下文。各实验条件使用相同的模型和服务配置。`MODEL_PATH` 指定本地模型路径，模型 revision 和 vLLM 版本分别记录到 `model_revision`、`server_version`。

## 实验方法

| 参数 | 行为 |
|---|---|
| `oneshot` | 一次生成，作为低成本参照 |
| `feedback` | 仅基于公开测试执行反馈修复 |
| `unfiltered` | 从需求生成测试，不做质量审查，按执行反馈修复 |
| `gated` | 检查生成测试的结构和公开样例冲突，再由独立会话按需求审查，然后修复 |

每个任务最多 3 次修复、8 次调用、8192 个总输出 tokens，包含测试生成和审查。各方法使用相同的初始提示与 seed，另行记录实际输入/输出 tokens 和耗时。测试生成和审查只读取需求与公开示例，独立于候选实现。当前支持 `assert 函数(字面量参数) == 字面量期望值`，暂不覆盖异常测试和浮点容差断言。

```bash
python scripts/run_matrix.py --tasks data/prepared/mbpp-dev/tasks.jsonl --output runs/dev --seeds 42
```

对各组分别执行 `specguard evaluate`，随后汇总对应 `evaluated.jsonl`：

```bash
python scripts/summarize.py runs/dev/*/evaluated.jsonl --output reports/dev-results
```

脚本不自动执行隐藏评估，确保修复轨迹先冻结。中断后同命令加 `--resume`；基础设施失败任务会保存至 `failed_attempts.jsonl` 后重试，最终每任务保留一条结果。变更模型、代码、数据、预算或执行配置时使用新输出目录。

## HumanEval+ 评估

MBPP 官方 train/validation（374/90 题）用于开发与配置选择。配置冻结后，使用全部 164 道 HumanEval+ 进行最终评估，保留原始英文 prompt。适配器可从 69 题静态抽取公开样例，另 95 题没有可执行公开样例；汇总同时报告总体及两个子组的结果。

```bash
python -m pip install -r requirements-eval.txt
python scripts/prepare_data.py humaneval --output data/prepared/humaneval
python scripts/run_matrix.py --tasks data/prepared/humaneval/tasks.jsonl --output runs/final --seeds 42 43 44
python scripts/evaluate_evalplus.py runs/final/gated-seed42/results.jsonl --output runs/evalplus-gated42 --execute
python scripts/summarize.py runs/evalplus-gated42/evaluated.jsonl --output reports/final-results
```

最后两行以一组 method/seed 为例，其余组分别评估后汇总。`evaluate_evalplus.py` 不带 `--execute` 时生成样本和 Docker 脚本；`--import-only` 读取已完成的结果。评估使用 Docker 中的 EvalPlus 0.3.1 / HumanEval+ v0.1.10，指标为初始成功率和有限轮修复后的最终轨迹成功率。

推理阶段只读取 `tasks.jsonl`；`evaluator/` 中的官方测试、参考实现和原始记录仅用于事后评估，与 Agent 的输入、元数据及运行挂载目录隔离。数据清洗信息和 SHA256 保存在 manifest 中。

MBPP 来自 [Google Research 官方仓库](https://github.com/google-research/google-research/tree/master/mbpp)，遵循上游 CC BY 4.0，保留来源与归属。开发使用 train IDs 601–974、validation IDs 511–600，不使用 test IDs 11–510 调参。HumanEval+ 来自 [EvalPlus](https://github.com/evalplus/evalplus)，原 HumanEval 来自 [openai/human-eval](https://github.com/openai/human-eval)；使用时遵循上游许可并引用原工作。下载后的数据默认不提交 Git。公开基准可能已被模型训练见过，任务 ID 去重不能证明没有训练污染。

## 中文自定义任务集

SpecGuard-12 包含 12 个中文字符串、列表和字典任务，公开样例、隐藏测试及参考实现分开存放。该任务集用于配置冻结后的补充评测，结果与 HumanEval+ 分别汇总。目前已验证参考实现与测试的一致性，尚无真实模型成绩。

```bash
python scripts/run_matrix.py --tasks data/custom/tasks.jsonl --output runs/custom --seeds 42
python -m specguard evaluate --results runs/custom/gated-seed42/results.jsonl --hidden data/custom/evaluator/hidden.jsonl --references data/custom/evaluator/references.jsonl --out runs/custom/gated-seed42/evaluated.jsonl
```

最后一行为一组的示例，其余三种方法分别评估。该任务集由项目自行设计，规模较小，评测范围限于这些函数任务。

`data/custom/tasks.jsonl` 是 Agent 的唯一输入；`evaluator/hidden.jsonl` 和 `evaluator/references.jsonl` 仅用于事后评估与审计。每题有 2 条公开测试程序、4 条隐藏测试程序；版本和文件哈希见 `data/custom/manifest.json`。参考实现已通过 72 个测试程序、87 个断言，证据在 `data/custom/validation.json`，该记录不是模型成绩。

## 已完成的验证

v0.3 通过了 38 项单元测试，并重新跑通四种策略共 8 条离线轨迹。加法案例的错误断言现在由公开样例检查直接拦下。

下表保留初版验证结果。原始验证日期为 2026-11-11，环境为 macOS arm64、Python 3.9.6，记录见 [validation.json](reports/validation.json)。

| 检查 | 实际结果 | 证据 |
|---|---|---|
| 单元测试 | 35 项通过，0 失败、0 错误、0 跳过 | [测试日志](reports/unit-tests.txt) |
| 离线 CLI 与事后评估 | 四种策略 × 两个内置任务，共 8 条 replay 轨迹 | [结果数据](reports/offline-smoke/summary/summary.csv) |
| Web 交互 | 加法和回文案例已在浏览器运行，控制台无错误 | [加法截图](submissions/SX2624010-assets/demo-add.jpg)、[回文截图](submissions/SX2624010-assets/demo-palindrome.jpg) |
| MBPP 数据准备 | 下载官方 974 条，抽取 validation 90 条 | [manifest](reports/mbpp-dev-manifest.json) |
| 7B 模型、GPU、Docker 集成 | 未运行 | 无真实模型性能结论 |

replay 的模拟 token 和本机执行时间用于工程检查。真实模型代码通过 Docker 执行，可信本地执行器仅用于内置样例和开发测试；Docker 集成、7B 模型加载及推理资源消耗尚待目标机器验证。

## 文件布局与结果

```text
specguard/       Agent、HTTP后端、沙箱、CLI、Web、数据与统计
configs/         单卡24GB起始参数
scripts/         数据准备、断言检查、模型启动、实验矩阵、EvalPlus、汇总
tests/           预算、防泄漏、回退、故障恢复和评估检查
submissions/     Markdown 课程报告与插图
reports/         测试日志、数据清单和离线评估记录
data/            自定义任务与数据；下载后的data/prepared默认不进Git
runs/            每题原始轨迹与评估；默认不进Git
```

## 项目报告

成员：周金毅（SX2624010）、樊佳佳（BX2616901）、杨余松（SX2616071）。

[项目报告](submissions/SX2624010-周金毅-05-Software-Engineering.md)与插图保存在 `submissions/`。每次提交课程 PR 时，先将对应的代码、复现实验所需的脚本、结果和报告同步到本仓库的 `main`，再从课程仓库的 `main` 新建分支，提交同一版报告和插图。

## 参考

- [MBPP](https://github.com/google-research/google-research/tree/master/mbpp) · [EvalPlus](https://github.com/evalplus/evalplus)
- [Self-Debugging](https://arxiv.org/abs/2304.05128) · [Self-Generated Tests 的偏差研究](https://arxiv.org/abs/2501.12793)
