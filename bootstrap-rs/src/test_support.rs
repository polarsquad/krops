//! Helpers shared by the unit tests.

use std::path::Path;

/// Wait until a freshly written stub can be executed.
///
/// A parallel test's `fork()` can briefly inherit the write fd of a stub this
/// test just wrote, and until that child execs, `exec` of the stub fails with
/// ETXTBSY ("Text file busy"). Run the stub with `STUB_PROBE=1` until the spawn
/// stops failing that way. The probe ignores the stub's exit status and
/// output, so a stub with side effects (a log the test asserts on) must exit
/// early when `STUB_PROBE` is set: `[ -n "${STUB_PROBE:-}" ] && exit 0` in
/// shell.
pub(crate) fn wait_until_executable(bin: &Path) {
    use std::process::Stdio;
    for _ in 0..200 {
        match std::process::Command::new(bin)
            .env("STUB_PROBE", "1")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status()
        {
            Err(e) if e.raw_os_error() == Some(26) => {
                std::thread::sleep(std::time::Duration::from_millis(5))
            }
            _ => return,
        }
    }
}
