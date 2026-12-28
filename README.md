# SpecGuard：面向 Python 开发助手的测试审查与反馈修复

SpecGuard 是一个 Python 函数开发助手，支持代码生成、测试生成、规格审查、隔离执行和反馈修复。项目比较五种策略，研究在相同推理预算上限下，测试审查对误修率和最终代码正确率的影响。

v0.5 在原版 HumanEval 的 164 道题上，单次生成通过 143 题，使用生成测试修复后通过 147 题。增加规格审查后通过题目不变。[实验报告](submissions/SX2624010-周金毅-05-Software-Engineering.md)第 4 节给出逐题分析，第 5 节展示了修复和误修案例。

## 快速开始

核心模块使用 Python 3.9+ 标准库，推荐 Python 3.11。以下命令在项目根目录执行。

```bash
python -m unittest discover -s tests -v
python -m specguard smoke --out runs/my-smoke
python -m specguard web --backend replay --port 7860
```

打开 <http://127.0.0.1:7860>，选择“加法函数”或“回文判断”，查看初始代码、测试审查和修复结果。`replay` 使用预设响应和模拟 token 计数，无需模型服务。每次 smoke 使用新的输出目录。

## 三组实验结果

使用 Qwen2.5-Coder-7B-Instruct-AWQ、vLLM V0 和 WASI，固定种子 42。每组按通过全部隐藏检查的题数计分。本轮共评估 1,060 条轨迹，另有 10 条试跑记录未计入。MBPP 只重跑了两种门控，早期四组对照另列在下一节。

| 策略 | HumanEval 原版 | 其中有可执行公开样例 | 其中无可执行公开样例 | SpecGuard-12 | MBPP validation |
|---|---:|---:|---:|---:|---:|
| oneshot | 143/164 | 63/69 | 80/95 | 11/12 | — |
| feedback | 145/164 | 65/69 | 80/95 | 11/12 | — |
| unfiltered | 147/164 | 65/69 | 82/95 | 11/12 | — |
| gated | 147/164 | 65/69 | 82/95 | 11/12 | 64/90 |
| gated_v2 | 146/164 | 65/69 | 81/95 | 11/12 | 64/90 |

- HumanEval/6、/17 缺少类型导入，公开反馈足以修复。生成测试又帮助修复了 /95 的整数键异常和 /121 的下标错误。`gated` 与 `unfiltered` 通过相同的 147 题，平均每题分别用时 14.87 秒和 12.17 秒。
- `gated_v2` 允许内置类型名作直接参数，先去除重复公开样例，再要求评审逐条推导预期结果。它漏掉了 [HumanEval/95 的整数键测试](submissions/SX2624010-assets/humaneval-95.png)，导致该题没有触发修复。
- 中文任务唯一失败的是 `is_anagram`。代码只移除了普通空格，公开样例和生成测试都没有检查制表符与换行。

[12 组汇总](reports/awq-v0-seed42.csv) · [266 题逐题结果](reports/awq-v0-seed42-pairs.csv) · [HumanEval 数据版本](reports/humaneval-base-manifest.json) · [复现三组实验](#复现三组实验)

## 早期 MBPP 四组实验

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

下表比较两种规则对 MBPP 验证集首条公开测试及其变体的判断。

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

[打分脚本](scripts/probe_mbpp_choices.py)使用独立的 CPU 环境（本次为 Python 3.10.20，FP32，4 线程）。首次运行下载固定版本权重，已缓存时可加 `--offline`。

```bash
python3.10 -m venv .venv-probe
source .venv-probe/bin/activate
python -m pip install torch==2.9.1 transformers==4.57.1
python scripts/probe_mbpp_choices.py
```

结果写入 `runs/mbpp-choices.json`。[本次记录](reports/mbpp-choices.json)包含模型版本、汇总和逐题分数。数组内依次为原值放在 A、B 时的分数差 `logit(" A") − logit(" B")`。正值选 A，负值选 B。比较不同环境的结果时留意接近零的分数，计时也随硬件变化。

## 模型运行

早期 MBPP 和本轮三组实验均采用 [Qwen2.5-Coder-7B-Instruct-AWQ](https://huggingface.co/Qwen/Qwen2.5-Coder-7B-Instruct-AWQ)。模型权重使用 4 位 AWQ 量化，计算精度为 FP16。服务和客户端必须指定同一份配置。早期 MBPP 使用默认的 `configs/single_24gb.json`，本轮使用 `configs/awq_v0.json`。两者固定相同的模型版本、8192 个 token 的上下文窗口和单并发。vLLM 使用 eager 模式，显存预算为整卡的 40%。早期四组实验在 24 GiB 的 RTX 3090 上每 5 秒采样，推理阶段整卡显存占用最高为 9868 MiB。

运行环境为 Linux、NVIDIA GPU 和 Python 3.11。默认使用 WASI 沙箱。将 [Wasmtime 51.0.0](https://github.com/bytecodealliance/wasmtime/releases/tag/v51.0.0) 中的可执行文件 `wasmtime` 和 [Python 3.11.3 WASI](https://github.com/vmware-archive/webassembly-language-runtimes/releases/download/python/3.11.3%2B20230428-7d1b259/python-3.11.3.wasm) 放到 `runs/wasi/`。每条测试在独立进程中执行，线性内存上限为 256 MiB，不挂载主机目录，不传入主机环境变量，不开放网络。当前支持 Linux x86-64 和 macOS arm64 的运行时。

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-gpu.txt
python -m specguard doctor
```

复现本轮结果请继续到[复现三组实验](#复现三组实验)。如需运行早期四组实验，使用默认配置启动模型。

```bash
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
| `gated_v2` | 去掉重复样例，支持直接传入内置类型，要求评审先推导期望值 |

每个任务最多 3 次修复、8 次调用、8192 个总输出 tokens，包含测试生成和审查。各方法使用相同的初始提示与 seed，另行记录实际输入/输出 tokens 和耗时。测试生成和审查只读取需求与公开示例，独立于候选实现。门控默认支持 `assert 函数(字面量参数) == 字面量期望值`，暂不覆盖异常测试和浮点容差断言。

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

## 复现三组实验

本轮用原版 [HumanEval](https://github.com/openai/human-eval) 的 `check(entry_point)` 测试完整函数实现。适配器保留题面中的示例和辅助函数，提取可执行的 doctest，单独保存原版测试及参考实现。每个候选必须自行导入需要的模块。评估时在 WASI 中先加载候选，再运行测试程序。每个程序限时 10 秒，超时计为未通过。

先按[模型运行](#模型运行)安装依赖和两个 WASI 文件。如果已经启动了旧配置的模型，先在原终端停止该服务。用下面的配置启动本轮服务。将示例中的 `0` 换成要使用的空闲 GPU 编号。

```bash
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES=0
bash scripts/start_model.sh --config configs/awq_v0.json
```

等待服务就绪。在另一个终端激活同一环境，从仓库根目录运行。若已准备过同一版 MBPP 数据，可跳过第一行。`prepare_humaneval_base.py` 支持用 `--source 本地文件路径` 指定已下载的 `HumanEval.jsonl.gz`，脚本会校验固定的 SHA256。

```bash
python scripts/prepare_data.py mbpp --split validation --output data/prepared/mbpp-dev
python scripts/prepare_humaneval_base.py
python scripts/run_suites.py run --output runs/awq-v0
```

三组推理全部完成后，可以停止模型服务，继续在第二个终端评估。以下命令不需要 GPU。

```bash
python scripts/run_suites.py evaluate --output runs/awq-v0
python scripts/compare_suites.py runs/awq-v0 --check-repeats --output runs/awq-v0/summary
```

第一步在每组的 `results.jsonl` 固定后才加载隐藏测试与参考实现。第二步按题号核对推理记录、评估文件哈希、初始实现和生成测试，并输出两张 CSV 表。使用 `--check-repeats` 会在 WASI 内把原版门控已采纳、新版识别为重复公开样例的断言再交给参考实现执行。省略该选项时只读取日志与数据文件，不生成重复样例的参考通过数。

逐题表的通过标记中，1 表示通过，0 表示未通过，空白表示本轮未运行该组。以 HumanEval 为例，原版门控采纳了 937 条测试，其中 838 条通过参考实现。扣除 105 条重复样例及其中通过的 104 条后，剩下 734/832。新版的 741/838 可以与这个比例比较。报告第 4 节解释了为什么重复样例也可能未通过参考实现。

推理中断时，可在 `run` 命令末尾加 `--resume`。只有相同版本的代码、模型、数据和运行参数才能续跑。更换配置时请使用新的输出目录。复现时可能受不同硬件、超时和模型采样的影响。

## 可选的 HumanEval+ 评估

下列扩展实验使用 EvalPlus 和 Docker。上表的 HumanEval 成绩来自原版检查程序，未执行此项扩展实验。

```bash
python -m pip install -r requirements-eval.txt
python scripts/prepare_data.py humaneval --output data/prepared/humaneval
python scripts/run_matrix.py --tasks data/prepared/humaneval/tasks.jsonl --output runs/final --seeds 42 43 44
python scripts/evaluate_evalplus.py runs/final/gated-seed42/results.jsonl --output runs/evalplus-gated42 --execute
python scripts/summarize.py runs/evalplus-gated42/evaluated.jsonl --output reports/final-results
```

最后两行以一组 method/seed 为例，其余组分别评估后汇总。`evaluate_evalplus.py` 不带 `--execute` 时生成样本和 Docker 脚本，`--import-only` 读取已完成的结果。评估使用 Docker 中的 EvalPlus 0.3.1 / HumanEval+ v0.1.10，指标为初始成功率和有限轮修复后的最终轨迹成功率。

推理阶段只读取 `tasks.jsonl`，`evaluator/` 中的官方测试、参考实现和原始记录仅用于事后评估，与 Agent 的输入、元数据及运行挂载目录隔离。数据清洗信息和 SHA256 保存在 manifest 中。

MBPP 来自 [Google Research 官方仓库](https://github.com/google-research/google-research/tree/master/mbpp)，遵循上游 CC BY 4.0，保留来源与归属。开发使用 train IDs 601–974、validation IDs 511–600，不使用 test IDs 11–510 调参。HumanEval+ 来自 [EvalPlus](https://github.com/evalplus/evalplus)，原 HumanEval 来自 [openai/human-eval](https://github.com/openai/human-eval)，使用时遵循上游许可并引用原工作。下载后的数据默认不提交 Git。公开基准可能已被模型训练见过，任务 ID 去重不能证明没有训练污染。

## 中文自定义任务集

SpecGuard-12 包含 12 个中文字符串、列表和字典任务，公开样例、隐藏测试及参考实现分开存放。五种策略均通过 11/12。下面给出单独运行该数据集的命令。

```bash
python scripts/run_matrix.py --tasks data/custom/tasks.jsonl --output runs/custom --seeds 42
python -m specguard evaluate --results runs/custom/gated-seed42/results.jsonl --hidden data/custom/evaluator/hidden.jsonl --references data/custom/evaluator/references.jsonl --out runs/custom/gated-seed42/evaluated.jsonl
```

该示例使用默认的四种方法，最后一行只评估其中一组。完整五组的命令见上方复现小节。该任务集由项目自行设计，规模较小，评测范围限于这些函数任务。

`data/custom/tasks.jsonl` 是 Agent 的唯一输入，`evaluator/hidden.jsonl` 和 `evaluator/references.jsonl` 仅用于事后评估与审计。每题有 2 条公开测试程序、4 条隐藏测试程序，建集时的版本和文件哈希见 `data/custom/manifest.json`。其中的 `not_run` 记录的是建集时的状态，本轮模型成绩见[汇总表](reports/awq-v0-seed42.csv)中的 `custom` 行。参考实现已通过 72 个测试程序、87 个断言，证据在 `data/custom/validation.json`，该记录不是模型成绩。

## 已完成的验证

v0.5 在安装 WASI 运行时的本机通过了 58 项单元测试，覆盖检查点校验、服务配置、沙箱隔离、超时、断点续跑和逐题对照。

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
reports/         测试日志、数据清单、离线评估记录、三组实验统计和逐题对照
data/            自定义任务与数据，下载后的data/prepared默认不进Git
runs/            每题原始轨迹与评估，默认不进Git
```

## 项目报告

成员：周金毅（SX2624010）、樊佳佳（BX2616901）、杨余松（SX2616071）。

[项目报告](submissions/SX2624010-周金毅-05-Software-Engineering.md)与插图保存在 `submissions/`。

## 参考

- [MBPP](https://github.com/google-research/google-research/tree/master/mbpp) · [EvalPlus](https://github.com/evalplus/evalplus)
- [Self-Debugging](https://arxiv.org/abs/2304.05128) · [Self-Generated Tests 的偏差研究](https://arxiv.org/abs/2501.12793)
