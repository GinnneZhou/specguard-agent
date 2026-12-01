"""Standard-library reporting of observed results, never fabricated scores."""
import csv
import html
import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean


def _mode(record):
    return "mock" if record.get("is_mock") is True else "real" if record.get("is_mock") is False else "unknown"


def paired_bootstrap(records, iterations=2000, seed=42):
    """Task-cluster bootstrap: keep all paired seeds of a task together."""
    deltas = defaultdict(list)
    for row in records:
        if row.get("evaluated") is True and isinstance(row.get("initial_success"), bool) and isinstance(row.get("final_success"), bool):
            deltas[row["task_id"]].append(int(row["final_success"]) - int(row["initial_success"]))
    if not deltas:
        return None, None
    values = [mean(values) for values in deltas.values()]
    rng = random.Random(seed)
    draws = sorted(mean(rng.choices(values, k=len(values))) for _ in range(iterations))
    return draws[int(0.025 * (iterations - 1))], draws[int(0.975 * (iterations - 1))]


def summarize(records):
    groups = defaultdict(list)
    for row in records:
        key = (row.get("method", "unknown"), row.get("model", "unknown"), _mode(row),
               row["task_id"].split("/")[0], row.get("evaluation_kind", "not_evaluated"))
        groups[key].append(row)
    summaries = []
    for (method, model, mode, dataset, evaluation), rows in sorted(groups.items()):
        evaluated = [row for row in rows if row.get("evaluated") is True
                     and isinstance(row.get("initial_success"), bool) and isinstance(row.get("final_success"), bool)]
        tokens = [row["usage"]["completion_tokens"] for row in rows
                  if row.get("usage", {}).get("accounting_complete", True)
                  and isinstance(row.get("usage", {}).get("completion_tokens"), (float, int))]
        latency = [row["duration_s"] for row in rows if isinstance(row.get("duration_s"), (float, int))]
        initial = mean(int(row["initial_success"]) for row in evaluated) if evaluated else None
        final = mean(int(row["final_success"]) for row in evaluated) if evaluated else None
        low, high = paired_bootstrap(evaluated)
        summaries.append({"method": method, "model": model, "mode": mode, "dataset": dataset,
                          "evaluation": evaluation, "runs": len(rows),
                          "tasks": len({row["task_id"] for row in rows}), "evaluated": len(evaluated),
                          "unevaluated": len(rows) - len(evaluated),
                          "initial_success_rate": initial, "final_success_rate": final,
                          "paired_delta": final - initial if evaluated else None,
                          "paired_delta_ci_low": low, "paired_delta_ci_high": high,
                          "repaired": sum(not row["initial_success"] and row["final_success"] for row in evaluated),
                          "regressed": sum(row["initial_success"] and not row["final_success"] for row in evaluated),
                          "mean_completion_tokens": mean(tokens) if tokens else None,
                          "token_observations": len(tokens),
                          "token_missing_or_incomplete": len(rows) - len(tokens),
                          "mean_duration_s": mean(latency) if latency else None,
                          "latency_observations": len(latency)})
    return summaries


def _percent(value):
    return "not evaluated" if value is None else f"{100 * value:.1f}%"


def write_report(records, output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    summaries = summarize(records)
    (output / "summary.json").write_text(json.dumps(summaries, indent=2) + "\n", encoding="utf-8")
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        if summaries:
            writer = csv.DictWriter(handle, fieldnames=list(summaries[0]))
            writer.writeheader()
            writer.writerows(summaries)
    lines = ["# Observed evaluation results", "",
             "Mock rows describe deterministic replay checks; real-model results are grouped separately.",
             "Initial and final trajectory success rates use fully evaluated candidate pairs. Missing evaluations remain unscored.",
             "Delta intervals use a task-cluster bootstrap (2,000 draws, seed 42), retaining repeated seeds within a task. Intervals for mock rows describe the replay fixtures only.", "",
             "| Method | Model | Mode | Dataset | Evaluated / runs | Initial | Final | Delta 95% CI | Mean output tokens | Mean seconds |",
             "|---|---|---|---|---:|---:|---:|---|---:|---:|"]
    for row in summaries:
        safe = lambda value: str(value).replace("|", "\\|").replace("\n", " ")
        interval = "not evaluated" if row["paired_delta"] is None else f'{_percent(row["paired_delta"])} [{_percent(row["paired_delta_ci_low"])}, {_percent(row["paired_delta_ci_high"])}]'
        tokens = "missing" if row["mean_completion_tokens"] is None else f'{row["mean_completion_tokens"]:.1f}'
        seconds = "missing" if row["mean_duration_s"] is None else f'{row["mean_duration_s"]:.3f}'
        lines.append(f'| {safe(row["method"])} | {safe(row["model"])} | {row["mode"]} | {row["dataset"]} | {row["evaluated"]} / {row["runs"]} | {_percent(row["initial_success_rate"])} | {_percent(row["final_success_rate"])} | {interval} | {tokens} | {seconds} |')
    lines.extend(["", "![Observed success rates](success.svg)", ""])
    (output / "summary.md").write_text("\n".join(lines), encoding="utf-8")
    _write_svg(summaries, output / "success.svg")
    return summaries


def _write_svg(summaries, path):
    height = 90 + max(1, len(summaries)) * 80
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="{height}" viewBox="0 0 960 {height}">',
             '<rect width="100%" height="100%" fill="white"/>',
             '<style>text{font:14px sans-serif;fill:#223} .small{font-size:12px}</style>',
             '<text x="20" y="26">Observed initial / final trajectory success (evaluated runs only)</text>',
             '<text x="20" y="48" class="small">Blue: initial; green: final. Mock is pipeline validation, not benchmark performance.</text>']
    for i, row in enumerate(summaries):
        y = 80 + i * 80
        label = html.escape(f'{row["method"]} | {row["mode"]} | {row["dataset"]}')
        parts.append(f'<text x="20" y="{y}">{label}</text>')
        parts.append(f'<text x="20" y="{y + 22}" class="small">evaluated {row["evaluated"]}/{row["runs"]}</text>')
        for j, (key, color) in enumerate((("initial_success_rate", "#4263eb"), ("final_success_rate", "#168f65"))):
            value = row[key]
            if value is not None:
                parts.append(f'<rect x="340" y="{y - 13 + j * 25}" width="{420 * value:.2f}" height="18" fill="{color}"/>')
            parts.append(f'<text x="780" y="{y + j * 25}">{html.escape(_percent(value))}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")
