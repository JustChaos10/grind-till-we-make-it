from scripts.run_scale_benchmarks import run


def test_scale_benchmark_runs_all_profiles_and_independently_validates():
    report = run([8], 0.5)
    entry = report["runs"][0]
    assert entry["orders"] == 8
    assert len(entry["objectives"]) == 4
    assert entry["fifo_reference"]["validation_passed"]
    assert all(item["validation_passed"] for item in entry["objectives"].values())
    assert all(item["elapsed_seconds"] >= 0 for item in entry["objectives"].values())
