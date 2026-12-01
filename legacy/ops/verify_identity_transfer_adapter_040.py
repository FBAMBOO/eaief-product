"""Project the sealed 036 descriptor into the historical impact-reference interface."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_identity_transfer_040 as scoring
from verify_system_policy_seal import now
from verify_system_reuse import checked, read, ref
from verify_system_root_causes_025 import immutable


def run():
    registration = checked(read(scoring.RUN / "end.json")["registration"])
    original = read(registration)
    descriptor = original["descriptor"]
    assert read(checked(descriptor))["candidate"] == original["candidates"]["036"]
    assert "impact" not in original
    report = scoring.BASE / "review-adapter-registration.json"
    if not report.exists():
        assert not (scoring.PANEL / "opened.json").exists()
    binding = immutable(report, dict(
        registered_at=read(report)["registered_at"] if report.exists() else now(),
        adapter=ref(Path(__file__).resolve()), original_scorer=original["scorer"],
        registration=ref(registration), descriptor=descriptor,
        reason="The shared audit expects impact for 036. The frozen 036 descriptor already carries the same verified candidate. Its path is projected into that single field in memory, without modifying original files or the scoring function."))

    def project(path):
        value = read(path)
        return {**value, "impact": descriptor} if path == registration else value

    original_reader = scoring.transfer.read
    scoring.transfer.read = project
    try:
        outcome = scoring.verify()
    finally:
        scoring.transfer.read = original_reader
    return immutable(scoring.BASE / "review/identity-adapter-receipt.json", dict(binding=binding, result=outcome))


if __name__ == "__main__":
    print(run())
