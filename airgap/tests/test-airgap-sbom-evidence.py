#!/usr/bin/env python3
"""Exercise offline-run.sh's SBOM evidence location without a cluster."""

import os
import re
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def run_probe(root: Path, fixed_output: bool) -> None:
    scripts = root / "airgap/scripts"
    scripts.mkdir(parents=True)
    script = (ROOT / "airgap/scripts/offline-run.sh").read_text()
    script = script.replace("/tmp/airgap-offline-run.log", str(root / "run.log"))
    script = script.replace("/tmp/airgap-offline-summary.txt", str(root / "summary.txt"))
    (scripts / "offline-run.sh").write_text(script)
    (scripts / "verify-package.sh").write_bytes(
        (ROOT / "airgap/scripts/verify-package.sh").read_bytes()
    )
    (scripts / "stage-and-create-cluster.sh").write_text("#!/bin/sh\nexit 1\n")
    (scripts / "stage-and-create-cluster.sh").chmod(0o755)

    tools = root / "bin"
    tools.mkdir()
    zarf = tools / "zarf"
    zarf.write_text("""#!/bin/sh
if [ "$1 $2 $3" = "package inspect sbom" ]; then
  while [ "$#" -gt 0 ]; do
    if [ "$1" = "--output" ]; then mkdir -p "$2"; echo '{}' > "$2/evidence.json"; exit 0; fi
    shift
  done
fi
exit 0
""")
    zarf.chmod(0o755)

    package = root / "package.tar.zst"
    package.touch()
    tmpdir = root / "alternate-tmp"
    tmpdir.mkdir()
    output = root / "ci-evidence"
    env = os.environ.copy()
    env.update(PATH=f"{tools}:{env['PATH']}", TMPDIR=str(tmpdir),
               SKIP_OFFLINE_CHECK="1", HOME=str(root), DOCKER_SOCKET_PATH=str(root / "no-socket"))
    env.pop("AIRGAP_SBOM_OUTPUT_DIR", None)
    if fixed_output:
        env["AIRGAP_SBOM_OUTPUT_DIR"] = str(output)
    result = subprocess.run(["bash", str(scripts / "offline-run.sh"), str(package)],
                            check=False, env=env, capture_output=True, text=True, timeout=30)
    expected = output if fixed_output else next(tmpdir.glob("airgap-sbom.*"))
    assert (expected / "evidence.json").is_file(), result.stdout + result.stderr
    assert not fixed_output or not list(tmpdir.glob("airgap-sbom.*"))
    assert "SBOMs verified offline" in (root / "summary.txt").read_text()


def main() -> None:
    for workflow_name, job_names in (
        ("air-gapped.yml", ("isolated-deploy", "stale-clock")),
        ("prototype-k3s-mgmt.yml", ("deploy-k3s",)),
    ):
        workflow = (ROOT / ".github/workflows" / workflow_name).read_text()
        for job_name in job_names:
            job = re.split(r"(?m)^  [a-z][a-z-]*:$",
                           workflow.split(f"  {job_name}:\n", 1)[1], maxsplit=1)[0]
            assert "AIRGAP_SBOM_OUTPUT_DIR: ${{ github.workspace }}/airgap-sbom" in job
            assert "${{ github.workspace }}/airgap-sbom/" in job
            assert "- name: Require " in job and "SBOM evidence" in job
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        run_probe(base / "fixed", True)
        run_probe(base / "local", False)
    print("SBOM evidence location probe OK")


if __name__ == "__main__":
    main()
