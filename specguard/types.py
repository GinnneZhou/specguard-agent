from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List


@dataclass
class Task:
    task_id: str
    prompt: str
    entry_point: str
    public_tests: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, value):
        # Explicit allowlist: never forward reference code or hidden tests.
        return cls(**{key: value[key] for key in
                      ("task_id", "prompt", "entry_point", "public_tests", "metadata")
                      if key in value})

    def to_dict(self):
        return asdict(self)


@dataclass
class Completion:
    text: str
    prompt_tokens: int = 0
    completion_tokens: int = 0


@dataclass
class TestResult:
    passed: bool
    output: str = ""
    duration_s: float = 0.0
    status: str = "ok"


@dataclass
class RunConfig:
    method: str = "gated"
    seed: int = 42
    max_repairs: int = 3
    max_calls: int = 8
    max_output_tokens: int = 8192
    per_call_tokens: int = 1536
    max_generated_tests: int = 6
    temperature: float = 0.2
