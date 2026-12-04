"""Local workflow benchmark. It does not call or measure a translation model."""
import importlib.util
import json
import os
import statistics
import sys
import tempfile
import time
import types
from pathlib import Path


class FakeMCP:
    def __init__(self, name):
        self.name = name

    def tool(self):
        return lambda function: function

    def run(self):
        pass


def load_server(root):
    mcp_pkg = types.ModuleType("mcp")
    server_pkg = types.ModuleType("mcp.server")
    fast_pkg = types.ModuleType("mcp.server.fastmcp")
    fast_pkg.FastMCP = FakeMCP
    sys.modules.update(
        {
            "mcp": mcp_pkg,
            "mcp.server": server_pkg,
            "mcp.server.fastmcp": fast_pkg,
        }
    )
    os.environ["TRANSLATOR_WORKSPACE"] = str(root)
    source = Path(__file__).parents[1] / "server" / "server.py"
    spec = importlib.util.spec_from_file_location("translator_server_benchmark", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    module.ROOT = Path(root)
    module.DB = Path(root) / "translator_jobs.sqlite3"
    return module


def timed(call):
    started = time.perf_counter()
    value = call()
    return (time.perf_counter() - started) * 1000, value


def synthetic_translation(batch):
    return [
        {
            "segment_id": segment["segment_id"],
            "translated_text": "Tradução sintética: " + segment["source_text"],
        }
        for segment in batch["segments"]
    ]


def run_legacy(module, job_id, batch_size):
    calls = 0
    elapsed = 0.0
    batch_time, batch = timed(
        lambda: module.get_translation_batch(job_id, batch_size=batch_size)
    )
    calls += 1
    elapsed += batch_time
    while batch["segments"]:
        save_time, _ = timed(
            lambda: module.save_translation_batch(
                job_id, synthetic_translation(batch)
            )
        )
        elapsed += save_time
        calls += 1
        batch_time, batch = timed(
            lambda: module.get_translation_batch(job_id, batch_size=batch_size)
        )
        elapsed += batch_time
        calls += 1
    return {"elapsed_ms": round(elapsed, 3), "mcp_calls": calls}


def run_combined(module, job_id, batch_size):
    calls = 0
    elapsed = 0.0
    batch_time, batch = timed(
        lambda: module.get_translation_batch(job_id, batch_size=batch_size)
    )
    calls += 1
    elapsed += batch_time
    while batch["segments"]:
        save_time, result = timed(
            lambda: module.save_and_get_next_batch(
                job_id,
                synthetic_translation(batch),
                batch_size=batch_size,
            )
        )
        elapsed += save_time
        calls += 1
        batch = result["next_batch"]
    return {"elapsed_ms": round(elapsed, 3), "mcp_calls": calls}


def prepare_job(module, root, segment_count):
    root.mkdir(parents=True, exist_ok=True)
    module.ROOT = root
    module.DB = root / "translator_jobs.sqlite3"
    source = root / "benchmark.txt"
    source.write_text(
        "\n".join(f"Synthetic paragraph {index} with a fixed sample sentence." for index in range(segment_count)),
        encoding="utf-8",
    )
    return source, module.create_translation_job(str(source))["job_id"]


def median_ms(values):
    return round(statistics.median(values), 3)


def main():
    segment_count = int(os.environ.get("BENCHMARK_SEGMENTS", "200"))
    repetitions = int(os.environ.get("BENCHMARK_REPETITIONS", "3"))
    batch_sizes = (10, 20, 40, 100)
    results = {"translation_model_included": False, "segments": segment_count}

    with tempfile.TemporaryDirectory() as temporary:
        base = Path(temporary)
        module = load_server(base / "import")
        inspect_then_create = []
        create_only = []
        for iteration in range(repetitions):
            root = base / f"inspect-{iteration}"
            source, _ = prepare_job(module, root, segment_count)
            elapsed, _ = timed(lambda: module.inspect_document(str(source)))
            job_elapsed, _ = timed(lambda: module.create_translation_job(str(source)))
            inspect_then_create.append(elapsed + job_elapsed)

            root = base / f"create-{iteration}"
            source, _ = prepare_job(module, root, segment_count)
            elapsed, _ = timed(lambda: module.create_translation_job(str(source)))
            create_only.append(elapsed)
        results["extraction_workflow"] = {
            "inspect_then_create_median_ms": median_ms(inspect_then_create),
            "create_only_median_ms": median_ms(create_only),
        }

        batch_results = []
        for batch_size in batch_sizes:
            legacy_times = []
            combined_times = []
            legacy_calls = []
            combined_calls = []
            for iteration in range(repetitions):
                root = base / f"legacy-{batch_size}-{iteration}"
                _, job_id = prepare_job(module, root, segment_count)
                result = run_legacy(module, job_id, batch_size)
                legacy_times.append(result["elapsed_ms"])
                legacy_calls.append(result["mcp_calls"])

                root = base / f"combined-{batch_size}-{iteration}"
                _, job_id = prepare_job(module, root, segment_count)
                result = run_combined(module, job_id, batch_size)
                combined_times.append(result["elapsed_ms"])
                combined_calls.append(result["mcp_calls"])
            batch_results.append(
                {
                    "batch_size": batch_size,
                    "legacy_median_ms": median_ms(legacy_times),
                    "combined_median_ms": median_ms(combined_times),
                    "legacy_mcp_calls": int(statistics.median(legacy_calls)),
                    "combined_mcp_calls": int(statistics.median(combined_calls)),
                }
            )
        results["batch_workflows"] = batch_results
        print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()