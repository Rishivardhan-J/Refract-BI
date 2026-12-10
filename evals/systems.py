"""Systems under test. Each is `answer(item) -> SQL`. Run with:
   uv run python evals/run.py --system systems:rules      (keyword interpreter, no LLM)
   uv run python evals/run.py --system systems:pipeline  (uses Gemini if GEMINI_API_KEY is set)
"""
import sys
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from refract.agent.interpreter import RuleInterpreter, get_interpreter  # noqa: E402
from refract.data.compiler import compile_ir  # noqa: E402
from refract.data.profile import profile_parquet  # noqa: E402
from refract.data.semantic import infer_semantic_layer  # noqa: E402

DS = Path(__file__).parent / "datasets"


@lru_cache
def _layer(name: str):
    return infer_semantic_layer(name, profile_parquet(DS / f"{name}.parquet"))


def _answer(interp, item):
    layer = _layer(item["dataset"])
    it = interp.interpret(item["question"], layer)
    if it.ir is None:
        raise RuntimeError(f"no interpretation: {it.clarification}")
    return compile_ir(it.ir, layer).sql


def rules(item: dict) -> str:
    return _answer(RuleInterpreter(), item)


def pipeline(item: dict) -> str:
    return _answer(get_interpreter(), item)
