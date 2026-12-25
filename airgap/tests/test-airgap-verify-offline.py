#!/usr/bin/env python3
"""The offline verification contract of the air-gap scripts (#80, #810; docs/airgap.md#sequence).

- verify-package.sh never passes or exports an override that ignores the
  transparency log, and decodes the SBOMs with syft's update check disabled.
  Zarf requires the log entry for keyless verification only.
- offline-run.sh verifies the package before it stages, initializes or deploys
  anything, and a rejected package stops the run.
- build-package.sh never disables the transparency log upload.

Stub mode only: a fake zarf records each call, and `tools sbom convert` succeeds
only when SYFT_CHECK_FOR_APP_UPDATE=false, so a regression fails the run. Each
guard takes script text, so main() also proves that it rejects a weakened copy.
"""

import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
VERIFY_SH = REPO_ROOT / "airgap/scripts/verify-package.sh"
OFFLINE_RUN_SH = REPO_ROOT / "airgap/scripts/offline-run.sh"
BUILD_SH = REPO_ROOT / "airgap/scripts/build-package.sh"
UPDATE_VAR = "SYFT_CHECK_FOR_APP_UPDATE"
IGNORE_TLOG_VAR = "ZARF_PACKAGE_INSECURE_IGNORE_TLOG"
STAGE = "stage-and-create-cluster.sh"
VERIFY_CALLS = ("package verify", "package inspect sbom")
DEPLOY_CALLS = (STAGE, "init", "package deploy")
OFFLINE_TIMEOUT = 60

# Dropped from the caller's environment so it cannot decide a result.
CONTROLLED_VARS = (
    UPDATE_VAR,
    IGNORE_TLOG_VAR,
    "ZARF_VERIFY_KEY",
    "AIRGAP_VERIFY_WORKFLOW_REF",
    "STUB_REJECT",
    "STUB_DEPLOY",
)

STUB_ZARF = r'''#!/usr/bin/env python3
import os
import sys
from pathlib import Path

argv = sys.argv[1:]
with open(os.environ["STUB_LOG"], "a") as fh:
    fh.write(os.environ.get("SYFT_CHECK_FOR_APP_UPDATE", "<unset>") + " " + " ".join(argv) + "\n")

# Zarf reads this variable as an explicit --insecure-ignore-tlog.
if argv[:1] == ["package"] and "ZARF_PACKAGE_INSECURE_IGNORE_TLOG" in os.environ:
    print("stub: ZARF_PACKAGE_INSECURE_IGNORE_TLOG is set", file=sys.stderr)
    sys.exit(98)
if argv[:2] == ["package", "verify"]:
    sys.exit(1 if os.environ.get("STUB_REJECT") else 0)
if argv[:3] == ["package", "inspect", "sbom"]:
    out = Path(argv[argv.index("--output") + 1])
    for name in ("a.json", "b.json"):
        out.joinpath(name).write_text('{"artifacts":[],"schema":{"version":"10.0.0"}}')
    sys.exit(0)
if argv[:3] == ["tools", "sbom", "convert"]:
    if os.environ.get("SYFT_CHECK_FOR_APP_UPDATE") != "false":
        print("stub: update check not disabled, would fetch toolbox-data.anchore.io", file=sys.stderr)
        sys.exit(97)
    sys.exit(0)
if os.environ.get("STUB_DEPLOY"):
    if argv[:1] == ["init"]:
        sys.exit(0)
    # Fail here so offline-run.sh stops before its long cluster waits.
    if argv[:2] == ["package", "deploy"]:
        sys.exit(1)
print("UNEXPECTED ZARF CALL: " + " ".join(argv), file=sys.stderr)
sys.exit(99)
'''

# The other tools offline-run.sh can reach, and the stage script. Like the zarf
# stub, each logs one leading word and then the command.
STUB_TOOLS = ("flux", "helm", "kind", "kubectl", "docker", "curl")
STUB_TOOL = '#!/bin/sh\necho "stub ${0##*/} $*" >> "$STUB_LOG"\n'

# The variable is set as a per-command prefix inside verify-package.sh, so the
# calling shell must still see it unset after the call returns.
DRIVER = (
    'source "$VERIFY_SH"; airgap_verify_package "$pkg" "$sbom_dir"; rc=$?; '
    'printf "after=%s\\n" "${SYFT_CHECK_FOR_APP_UPDATE-unset}"; exit $rc'
)


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def write_executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


def stub_env(**extra):
    env = {k: v for k, v in os.environ.items() if k not in CONTROLLED_VARS}
    env.update(extra)
    return env


def matching(calls, command):
    """Indexes of the logged calls that run command, ignoring the leading word."""
    return [i for i, line in enumerate(calls) if f"{line.partition(' ')[2]} ".startswith(f"{command} ")]


def run_verify(verify_text, **extra):
    """Run airgap_verify_package from verify_text; return the result and the zarf calls."""
    with tempfile.TemporaryDirectory(prefix="airgap-verify-offline-") as tmp:
        base = Path(tmp)
        write_executable(base / "zarf", STUB_ZARF)
        verify_sh = base / "verify-package.sh"
        verify_sh.write_text(verify_text)
        log = base / "calls.log"
        log.touch()
        sbom_dir = base / "sbom"
        sbom_dir.mkdir()
        pkg = base / "package.tar.zst"
        pkg.write_bytes(b"")
        env = stub_env(
            ZARF=str(base / "zarf"),
            STUB_LOG=str(log),
            VERIFY_SH=str(verify_sh),
            pkg=str(pkg),
            sbom_dir=str(sbom_dir),
            **extra,
        )
        result = subprocess.run(
            ["bash", "-c", DRIVER], env=env, check=False, capture_output=True, text=True
        )
        return result, log.read_text().splitlines()


def check_sbom_decode(verify_text):
    result, calls = run_verify(verify_text, ZARF_VERIFY_KEY="dummy-key")
    check(
        result.returncode == 0,
        f"airgap_verify_package returned {result.returncode}\n"
        f"stdout: {result.stdout}\nstderr: {result.stderr}",
    )
    check(
        result.stdout.strip().splitlines()[-1:] == ["after=unset"],
        f"{UPDATE_VAR} leaked into the calling shell: {result.stdout!r}",
    )
    converts = [line for line in calls if " tools sbom convert " in line]
    check(
        len(converts) == 2,
        f"expected 2 tools sbom convert calls, got {len(converts)}: {calls}",
    )
    for line in converts:
        check(
            line.startswith("false "),
            f"convert call without {UPDATE_VAR}=false: {line}",
        )


def tlog_failures(verify_text):
    """verify-package.sh never overrides the transparency log setting, with a key or keyless."""
    failures = []
    for mode, extra in (("key", {"ZARF_VERIFY_KEY": "dummy-key"}), ("keyless", {})):
        result, calls = run_verify(verify_text, **extra)
        if result.returncode != 0:
            failures.append(f"{mode}: airgap_verify_package returned {result.returncode}: {result.stderr}")
        for command in VERIFY_CALLS:
            found = matching(calls, command)
            if not found:
                failures.append(f"{mode}: zarf {command} was not called: {calls}")
            for args in (calls[i].split() for i in found):
                if any(arg.startswith("--insecure-ignore-tlog") for arg in args):
                    failures.append(f"{mode}: zarf {command} ignores the transparency log")
                # Without these the run would not have tested the keyless path.
                if mode == "keyless":
                    failures.extend(
                        f"{mode}: zarf {command} has no {flag}"
                        for flag in ("--certificate-identity", "--certificate-oidc-issuer")
                        if flag not in args
                    )
    return failures


def run_offline(offline_text, verify_text, **extra):
    """Run offline-run.sh against stubs; return its exit code (None on timeout) and the calls."""
    with tempfile.TemporaryDirectory(prefix="airgap-offline-run-") as tmp:
        base = Path(tmp)
        scripts = base / "airgap/scripts"
        scripts.mkdir(parents=True)
        # The script hardcodes its log paths; never overwrite an operator's evidence.
        write_executable(scripts / "offline-run.sh", offline_text.replace("/tmp/", f"{base}/"))
        (scripts / "verify-package.sh").write_text(verify_text)
        write_executable(scripts / STAGE, STUB_TOOL)
        stubs = base / "bin"
        stubs.mkdir()
        write_executable(stubs / "zarf", STUB_ZARF)
        for tool in STUB_TOOLS:
            write_executable(stubs / tool, STUB_TOOL)
        log = base / "calls.log"
        log.touch()
        pkg = base / "package.tar.zst"
        pkg.write_bytes(b"")
        env = stub_env(
            PATH=f"{stubs}{os.pathsep}{os.environ['PATH']}",
            HOME=str(base),
            TMPDIR=str(base),
            STUB_LOG=str(log),
            SKIP_OFFLINE_CHECK="1",
            STUB_DEPLOY="1",
            **extra,
        )
        # Own session, so a timeout also ends the script's pipeline and sleeps.
        with subprocess.Popen(
            ["bash", str(scripts / "offline-run.sh"), str(pkg)],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as proc:
            try:
                returncode = proc.wait(timeout=OFFLINE_TIMEOUT)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                returncode = None
        return returncode, log.read_text().splitlines()


def order_failures(offline_text, verify_text):
    """offline-run.sh verifies first, and a rejected package stops the run."""
    failures = []

    returncode, calls = run_offline(offline_text, verify_text)
    if returncode is None:
        failures.append(f"accepted package: no exit within {OFFLINE_TIMEOUT}s")
    deploys = {command: matching(calls, command) for command in DEPLOY_CALLS}
    failures.extend(
        f"accepted package: {command} was not reached: {calls}"
        for command, found in deploys.items()
        if not found
    )
    first_deploy = min((found[0] for found in deploys.values() if found), default=len(calls))
    for command in VERIFY_CALLS:
        found = matching(calls, command)
        if not found or found[0] > first_deploy:
            failures.append(f"accepted package: zarf {command} did not run before staging and deploy")

    returncode, calls = run_offline(offline_text, verify_text, STUB_REJECT="1")
    if returncode is None:
        failures.append(f"rejected package: no exit within {OFFLINE_TIMEOUT}s")
    if returncode == 0:
        failures.append("rejected package: offline-run.sh exited 0")
    if not matching(calls, "package verify"):
        failures.append(f"rejected package: zarf package verify was not called: {calls}")
    failures.extend(
        f"rejected package: {command} still ran"
        for command in DEPLOY_CALLS
        if matching(calls, command)
    )
    return failures


def signing_failures(build_text):
    """build-package.sh signs keyless and never disables the transparency log upload.

    A text check, because the script needs the real build tools.
    """
    code = "\n".join(line for line in build_text.splitlines() if not line.lstrip().startswith("#"))
    code = code.replace("\\\n", " ")
    failures = []
    if not re.search(r"zarf package sign\b.*\s--keyless\b", code):
        failures.append("no zarf package sign --keyless command found")
    # Any case and separator, so ZARF_PACKAGE_SIGN_TLOG_UPLOAD is caught too.
    rest = re.sub(r"--tlog-upload=true(?![\w-])", "", code)
    failures.extend(
        f"transparency log upload is overridden: {line.strip()}"
        for line in rest.splitlines()
        if re.search(r"tlog[-_]upload", line, re.IGNORECASE)
    )
    return failures


def index_once(text, anchor):
    if text.count(anchor) != 1:
        raise AssertionError(f"SETUP: expected exactly one {anchor!r}, found {text.count(anchor)}")
    return text.index(anchor)


def replace_once(text, old, new):
    start = index_once(text, old)
    return text[:start] + new + text[start + len(old):]


def verify_after_deploy(offline_text):
    one, two, five = (index_once(offline_text, f'step "{n}. ') for n in (1, 2, 5))
    return offline_text[:one] + offline_text[two:five] + offline_text[one:two] + offline_text[five:]


def check_mutants(verify_text, offline_text, build_text):
    """Each guard must reject a copy in which its property is reverted."""
    identity = "      --certificate-identity\n"
    signature = '  if ! "$ZARF" package verify "$pkg"'
    rejection = '  fail "package signature, checksums, or SBOM verification (reason above)"\n'
    mutants = (
        (
            "verify-package.sh passes --insecure-ignore-tlog",
            tlog_failures(replace_once(verify_text, identity, f"      --insecure-ignore-tlog\n{identity}")),
        ),
        (
            f"verify-package.sh exports {IGNORE_TLOG_VAR}",
            tlog_failures(replace_once(verify_text, signature, f"  export {IGNORE_TLOG_VAR}=true\n{signature}")),
        ),
        (
            "offline-run.sh verifies only after zarf package deploy",
            order_failures(verify_after_deploy(offline_text), verify_text),
        ),
        (
            "offline-run.sh continues after a rejected package",
            order_failures(replace_once(offline_text, f"{rejection}  exit 1\n", rejection), verify_text),
        ),
        (
            "build-package.sh signs with --tlog-upload=false",
            signing_failures(
                replace_once(build_text, "--keyless --confirm", "--keyless --tlog-upload=false --confirm")
            ),
        ),
    )
    for name, failures in mutants:
        check(failures, f"no guard fails when {name}")
        print(f"PASS: guard rejects a copy where {name} ({failures[0]})")


def main():
    verify_text = VERIFY_SH.read_text()
    offline_text = OFFLINE_RUN_SH.read_text()
    build_text = BUILD_SH.read_text()

    check_sbom_decode(verify_text)
    print("PASS: SBOM decode runs with syft update check disabled")

    for name, failures in (
        ("verify-package.sh does not override the transparency log setting", tlog_failures(verify_text)),
        ("offline-run.sh verifies before staging and deploy", order_failures(offline_text, verify_text)),
        ("build-package.sh uploads the transparency log entry", signing_failures(build_text)),
    ):
        check(not failures, "\n  - ".join([f"{name}:", *failures]))
        print(f"PASS: {name}")

    check_mutants(verify_text, offline_text, build_text)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except AssertionError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        raise SystemExit(1)
