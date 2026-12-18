# SpecGuard：面向 Python 开发助手的测试审查与反馈修复

SpecGuard 是一个 Python 函数开发助手，支持代码生成、测试生成、规格审查、隔离执行和反馈修复。项目比较四种策略，研究在相同推理预算上限下，测试审查对误修率和最终代码正确率的影响。

本次课程报告（v0.2）新增了 [MBPP 公开断言对照实验](#mbpp-公开断言对照实验)。CLI、Web 和离线 replay 流程已验证，真实模型与 GPU 实验尚未开展。

## 快速开始

核心模块使用 Python 3.9+ 标准库，推荐 Python 3.11。以下命令在项目根目录执行：

```bash
python -m unittest discover -s tests -v
python -m specguard smoke --out runs/my-smoke
python -m specguard web --backend replay --port 7860
```

打开 <http://127.0.0.1:7860>，选择“加法函数”或“回文判断”，查看初始代码、测试审查和修复结果。`replay` 使用预设响应和模拟 token 计数，无需模型服务。每次 smoke 使用新的输出目录。

## MBPP 公开断言对照实验

在 MBPP 验证集的 90 道题中，每题取第一条公开断言。`static_test_check` 接受了 88 条，拒绝了两条：MBPP/533 将类型对象 `int` 作为参数，MBPP/596 用 `sys.getsizeof(...)` 计算期望值。

对通过检查的 88 条断言，保持函数调用和参数不变，只改等号右侧。换成同类型的另一个值时，88 条仍全部通过；换成左侧函数调用时，88 条全部被拒绝。例如，`find_Min_Sum(12) == 7` 和 `find_Min_Sum(12) == 8` 都符合结构要求。要判断哪一个答案符合题意，还需要核对需求。

复现报告第 3.3 节的 266 次检查只需 Python 3.9+。已有验证集时可跳过第一行。最后一行用来和仓库中的结果比对，一致时没有输出。

```bash
python3 scripts/prepare_data.py mbpp --split validation --output data/prepared/mbpp-dev
python3 scripts/audit_mbpp_assertions.py
cmp runs/mbpp-assertion-audit.json reports/mbpp-assertion-audit.json
```

[实验脚本](scripts/audit_mbpp_assertions.py)先对照[数据清单](reports/mbpp-dev-manifest.json)校验公开输入的 SHA256，再解析断言，无需运行题目代码或调用模型。[逐题结果](reports/mbpp-assertion-audit.json)记录了各组计数和每条断言的检查结果。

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
| `gated` | 对生成测试先做 AST 结构检查，再由独立会话按需求审查，然后修复 |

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

原始验证日期为 2026-11-11，环境为 macOS arm64、Python 3.9.6，记录见 [validation.json](reports/validation.json)。

| 检查 | 实际结果 | 证据 |
|---|---|---|
| 单元测试 | 35 项通过，0 失败、0 错误、0 跳过 | [测试日志](reports/unit-tests.txt) |
| 离线 CLI 与事后评估 | 四种策略 × 两个内置任务，共 8 条 replay 轨迹 | [结果数据](reports/offline-smoke/summary/summary.csv) |
| Web 交互 | 加法和回文案例已在浏览器运行，控制台无错误 | [加法截图](submissions/SX2624010-assets/demo-add.jpg)、[回文截图](submissions/SX2624010-assets/demo-palindrome.jpg) |
| MBPP 数据准备 | 下载官方 974 条，抽取 validation 90 条 | [manifest](reports/mbpp-dev-manifest.json) |
| 真实模型、GPU、Docker 集成 | 未运行 | 无真实模型性能结论 |

replay 的模拟 token 和本机执行时间用于工程检查。真实模型代码通过 Docker 执行，可信本地执行器仅用于内置样例和开发测试；Docker 集成、模型加载及推理资源消耗尚待目标机器验证。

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
