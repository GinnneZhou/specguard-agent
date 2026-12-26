# SpecGuard：面向 Python 开发助手的测试审查与反馈修复

SpecGuard 是一个 Python 函数开发助手，支持代码生成、测试生成、规格审查、隔离执行和反馈修复。项目比较四种策略，研究在相同推理预算上限下，测试审查对误修率和最终代码正确率的影响。

v0.4 在 MBPP 验证集上完成了 90 题的四组实验。两组使用生成测试的策略通过了同样的 64 道题。规格审查额外过滤了 39 条测试，每题平均增加约 3 秒。[实验报告](submissions/SX2624010-周金毅-05-Software-Engineering.md)第 3.6–3.8 节给出逐题对照、参考实现复查和运行成本，第 4 节展示了修复与误修案例。

## 快速开始

核心模块使用 Python 3.9+ 标准库，推荐 Python 3.11。以下命令在项目根目录执行：

```bash
python -m unittest discover -s tests -v
python -m specguard smoke --out runs/my-smoke
python -m specguard web --backend replay --port 7860
```

打开 <http://127.0.0.1:7860>，选择“加法函数”或“回文判断”，查看初始代码、测试审查和修复结果。`replay` 使用预设响应和模拟 token 计数，无需模型服务。每次 smoke 使用新的输出目录。

## MBPP 代码生成与修复

每题向模型提供第一条测试，剩余两条只用于事后评估。四组使用相同的模型和随机种子 42，分别评估 90 题。测试采纳率按测试条数计算，代码通过率按通过全部隐藏测试的题数计算。

| 策略 | 最终通过 | 通过率 | 救回 / 误修 | 采纳 / 生成测试 | 平均每题耗时 |
|---|---:|---:|---:|---:|---:|
| oneshot | 63 / 90 | 70.00% | — | — | 1.41 秒 |
| feedback | 62 / 90 | 68.89% | 0 / 1 | — | 2.16 秒 |
| unfiltered | 64 / 90 | 71.11% | 1 / 0 | 538 / 540 | 14.98 秒 |
| gated | 64 / 90 | 71.11% | 1 / 0 | 499 / 540 | 17.98 秒 |

四组在每道题上的初始代码相同。`feedback` 在 [MBPP/563](submissions/SX2624010-assets/mbpp-563.png) 上为适应公开样例的空格，改坏了两条隐藏测试，误修率为 1/63。两组生成测试策略都救回了 [MBPP/545](submissions/SX2624010-assets/mbpp-545.png)，救回率为 1/27，误修率为 0/63。

两组生成的 540 条测试逐条一致。增加审查后，采纳的测试在参考实现上的通过比例由 374/538（69.52%）升至 356/499（71.34%）。在额外过滤的 39 条测试中，有 18 条能通过参考实现，21 条未通过。

[四组汇总](reports/mbpp-awq-seed42.csv) · [90 题逐题对照](reports/mbpp-awq-seed42-pairs.csv) · [过滤原因分布](submissions/SX2624010-assets/mbpp-filtered.svg)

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

MBPP 采用 [Qwen2.5-Coder-7B-Instruct-AWQ](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-AWQ)。模型权重使用 4 位 AWQ 量化，计算精度为 FP16。服务和客户端共用 `configs/single_24gb.json`，固定模型版本、8192 个 token 的上下文窗口和单并发。vLLM 使用 eager 模式，显存预算为整卡的 40%。本次在 24 GiB 的 RTX 3090 上每 5 秒采样，推理阶段整卡显存占用最高为 9868 MiB。

运行环境为 Linux、NVIDIA GPU 和 Python 3.11。默认使用 WASI 沙箱。将 [Wasmtime 51.0.0](https://github.com/bytecodealliance/wasmtime/releases/tag/v51.0.0) 中的可执行文件 `wasmtime` 和 [Python 3.11.3 WASI](https://github.com/vmware-archive/webassembly-language-runtimes/releases/download/python/3.11.3%2B20230428-7d1b259/python-3.11.3.wasm) 放到 `runs/wasi/`。每条测试在独立进程中执行，线性内存上限为 256 MiB，不挂载主机目录，不传入主机环境变量，不开放网络。当前支持 Linux x86-64 和 macOS arm64 的运行时。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-gpu.txt
python -m specguard doctor
bash scripts/start_model.sh
```

另开终端，激活同一环境并运行 5 道题。

```bash
python scripts/prepare_data.py mbpp --split validation --output data/prepared/mbpp-dev
python -m specguard run --tasks data/prepared/mbpp-dev/tasks.jsonl --method gated --limit 5 --out runs/gpu-smoke
python -m specguard evaluate --results runs/gpu-smoke/results.jsonl --hidden data/prepared/mbpp-dev/evaluator/hidden.jsonl --references data/prepared/mbpp-dev/evaluator/references.jsonl --out runs/gpu-smoke/evaluated.jsonl
python -m specguard web --backend http --port 7860
```

模型服务使用兼容 Chat Completions 的 HTTP 接口，默认连接本机。需要认证时，通过环境变量 `SPECGUARD_API_KEY` 设置密钥。

首次启动自动下载指定版本的权重，之后优先读取缓存。可用 `bash scripts/start_model.sh --download-only` 单独下载，或用 `MODEL_PATH` 指定同一版本的本地 AWQ 目录。四组实验共用模型配置，记录模型版本、vLLM 参数、显存和原始日志。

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

四组生成完成后，在项目根目录分别评估初始实现、最终实现和获准的生成测试，再把四组结果汇总。

```bash
for method in oneshot feedback unfiltered gated; do
  group="runs/dev/${method}-seed42"
  python -m specguard evaluate --results "$group/results.jsonl" \
    --hidden data/prepared/mbpp-dev/evaluator/hidden.jsonl \
    --references data/prepared/mbpp-dev/evaluator/references.jsonl \
    --out "$group/evaluated.jsonl" || break
done
python scripts/summarize.py runs/dev/{oneshot,feedback,unfiltered,gated}-seed42/evaluated.jsonl --output runs/dev/summary
python scripts/compare_mbpp.py runs/dev --seed 42 --output runs/dev/summary
```

如果生成中断，给 `run_matrix.py` 加上 `--resume`。变更模型、代码、数据、预算或执行配置时使用新输出目录。

`compare_mbpp.py` 读取四份 `evaluated.jsonl`，检查题号、初始代码、评估文件哈希和生成测试是否可逐题配对。确认审查组采纳的测试是对照组的子集后，才按两组参考实现通过数之差统计被过滤的通过数。脚本只读取日志，不调用模型或执行候选代码。输出包括四组汇总和逐题 CSV，后者的 `*_pass` 用 1 表示两条隐藏测试全部通过，`same_final_code_ug` 用 1 表示两组生成测试策略选中的代码完全相同。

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

v0.4 在安装 WASI 运行时的本机通过了 46 项单元测试，覆盖检查点校验、服务配置、沙箱隔离、超时、断点续跑和逐题对照。

下表保留初版验证结果。原始验证日期为 2026-11-11，环境为 macOS arm64、Python 3.9.6，记录见 [validation.json](reports/validation.json)。

| 检查 | 实际结果 | 证据 |
|---|---|---|
| 单元测试 | 35 项通过，0 失败、0 错误、0 跳过 | [测试日志](reports/unit-tests.txt) |
| 离线 CLI 与事后评估 | 四种策略 × 两个内置任务，共 8 条 replay 轨迹 | [结果数据](reports/offline-smoke/summary/summary.csv) |
| Web 交互 | 加法和回文案例已在浏览器运行，控制台无错误 | [加法截图](submissions/SX2624010-assets/demo-add.jpg)、[回文截图](submissions/SX2624010-assets/demo-palindrome.jpg) |
| MBPP 数据准备 | 下载官方 974 条，抽取 validation 90 条 | [manifest](reports/mbpp-dev-manifest.json) |

replay 的模拟 token 和本机执行时间用于工程检查。v0.4 的 MBPP 实验在 RTX 3090 上运行 AWQ 模型，使用 WASI 执行生成代码。可信本地执行器仅用于内置样例和开发测试。

## 文件布局与结果

```text
specguard/       Agent、HTTP后端、沙箱、CLI、Web、数据与统计
configs/         单卡24GB起始参数
scripts/         数据准备、断言检查、模型启动、实验矩阵、EvalPlus、汇总
tests/           预算、防泄漏、回退、故障恢复和评估检查
submissions/     Markdown 课程报告与插图
reports/         测试日志、数据清单、离线评估记录和 MBPP 实验统计
data/            自定义任务与数据；下载后的data/prepared默认不进Git
runs/            每题原始轨迹与评估；默认不进Git
```

## 项目报告

成员：周金毅（SX2624010）、樊佳佳（BX2616901）、杨余松（SX2616071）。

[项目报告](submissions/SX2624010-周金毅-05-Software-Engineering.md)与插图保存在 `submissions/`。

## 参考

- [MBPP](https://github.com/google-research/google-research/tree/master/mbpp) · [EvalPlus](https://github.com/evalplus/evalplus)
- [Self-Debugging](https://arxiv.org/abs/2304.05128) · [Self-Generated Tests 的偏差研究](https://arxiv.org/abs/2501.12793)
