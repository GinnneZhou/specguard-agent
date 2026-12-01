"""Standard-library model adapters; HTTP usage must come from the server."""
import json
import math
import urllib.error
import urllib.request

from .types import Completion


class BackendError(RuntimeError):
    """A request failed or the response cannot support honest accounting."""


class HTTPBackend:
    is_mock = False

    def __init__(self, base_url, model, api_key="", temperature=0.2, timeout=120):
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must be an HTTP(S) OpenAI-compatible API URL")
        if not model:
            raise ValueError("model is required")
        if timeout <= 0:
            raise ValueError("timeout must be positive")
        base_url = base_url.rstrip("/")
        self.url = base_url if base_url.endswith("/chat/completions") else base_url + "/chat/completions"
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.timeout = timeout

    def complete(self, messages, max_tokens, seed):
        payload = {"model": self.model, "messages": messages,
                   "max_tokens": max_tokens, "temperature": self.temperature,
                   "seed": seed, "stream": False}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = "Bearer " + self.api_key
        request = urllib.request.Request(
            self.url, data=json.dumps(payload).encode("utf-8"), headers=headers,
            method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            # Do not echo request bodies, authorization headers, or endpoint secrets.
            raise BackendError("model endpoint returned HTTP {}".format(error.code)) from error
        except (urllib.error.URLError, TimeoutError, OSError) as error:
            raise BackendError("model endpoint connection failed ({})".format(
                type(error).__name__)) from error
        try:
            value = json.loads(raw)
            content = value["choices"][0]["message"]["content"]
            usage = value["usage"]
            prompt_tokens = usage["prompt_tokens"]
            completion_tokens = usage["completion_tokens"]
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise BackendError("model response is missing text or real token usage") from error
        if not isinstance(content, str) or not content.strip():
            raise BackendError("model response contains no nonempty text")
        if any(type(n) is not int or n < 0 for n in (prompt_tokens, completion_tokens)):
            raise BackendError("model response has invalid token usage")
        if prompt_tokens == 0 or completion_tokens == 0:
            raise BackendError("model response reports zero tokens for nonempty messages/text")
        if "total_tokens" in usage and usage["total_tokens"] != prompt_tokens + completion_tokens:
            raise BackendError("model response has inconsistent total token usage")
        return Completion(content, prompt_tokens, completion_tokens)


class ReplayBackend:
    """Two built-in demos, not an LLM or experimental result.

    Token values are synthetic fixture bookkeeping (characters / 4), never
    tokenizer measurements. Every engine record retains is_mock=True.
    """
    is_mock = True
    model = "replay-demo-NOT-A-MODEL"

    def complete(self, messages, max_tokens, seed):
        system = messages[0]["content"]
        content = messages[-1]["content"]
        if "TASK_ID: demo/add\n" in content and "ENTRY_POINT: add\n" in content:
            name = "add"
        elif "TASK_ID: demo/palindrome\n" in content and "ENTRY_POINT: is_palindrome\n" in content:
            name = "is_palindrome"
        else:
            raise BackendError("ReplayBackend supports only demo/add and demo/palindrome")
        if "[GENERATE]" in system:
            result = ("def add(a, b):\n    return a - b\n" if name == "add" else
                      "def is_palindrome(text):\n    return text == text[::-1]\n")
        elif "[REPAIR]" in system:
            result = ("def add(a, b):\n    return a + b\n" if name == "add" else
                      "def is_palindrome(text):\n    clean = ''.join(c.lower() for c in text if c.isalnum())\n    return clean == clean[::-1]\n")
        elif "[TESTS]" in system:
            cases = ([
                {"code": "assert add(2, 3) == 5", "reason": "2 plus 3 is 5"},
                {"code": "assert add(-1, 1) == 0", "reason": "opposite integers sum to zero"},
                {"code": "assert add(2, 3) == -1", "reason": "deliberately wrong demo test"},
                {"code": "assert True", "reason": "deliberately vacuous demo test"},
            ] if name == "add" else [
                {"code": "assert is_palindrome('A man, a plan, a canal: Panama!') == True", "reason": "ignore case and punctuation"},
                {"code": "assert is_palindrome('hello') == False", "reason": "not symmetric"},
                {"code": "assert is_palindrome('Ab') == True", "reason": "deliberately wrong demo test"},
                {"code": "assert True", "reason": "deliberately vacuous demo test"},
            ])
            result = json.dumps({"tests": cases})
        elif "[REVIEW]" in system:
            proposed = json.loads(content.split("\nPROPOSED_TESTS:\n", 1)[1])
            wrong = "assert add(2, 3) == -1" if name == "add" else "assert is_palindrome('Ab') == True"
            result = json.dumps({"reviews": [
                {"index": item["index"], "accept": item["code"] != wrong,
                 "reason": ("Contradicts the specification's exact expected result."
                            if item["code"] == wrong else
                            "The literal expected result follows from the specification.")}
                for item in proposed]})
        else:
            raise BackendError("unsupported replay stage")
        # Explicitly synthetic, but respect the caller's budget in demo mode too.
        result = result[:max_tokens * 4]
        return Completion(result, max(1, math.ceil(sum(len(m["content"]) for m in messages) / 4)),
                          max(1, math.ceil(len(result) / 4)))
