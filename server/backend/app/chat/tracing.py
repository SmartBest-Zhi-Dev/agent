from time import monotonic

from langchain_core.callbacks.usage import UsageMetadataCallbackHandler
from langgraph.config import get_stream_writer


def model_config(step, model, history_count=0):
    step.update(model=model.model, history_count=history_count)
    step["usage"] = UsageMetadataCallbackHandler()
    return {"callbacks": [step["usage"]]}


def traced(node):
    """Send per-step diagnostics, without leaking prompts or transcript contents."""
    def run(state):
        started = monotonic()
        step = {"event": "step", "node": node.__name__}
        try:
            return node(state, step)
        except Exception:
            step["failed"] = True
            raise
        finally:
            usage = step.pop("usage", None)
            if usage and usage.usage_metadata:
                for key in ("input_tokens", "output_tokens"):
                    step[key] = sum(row[key] for row in usage.usage_metadata.values())
            step["elapsed_ms"] = round((monotonic() - started) * 1000)
            get_stream_writer()(step)

    return run
