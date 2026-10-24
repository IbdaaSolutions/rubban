// A Rubban service with no project at all (012 US1, FR-002), for the end-to-end specs of the first
// start: the board alone, as `rub up` with no project leaves it. Everything lives in throwaway
// folders (its own config, state, runtime folder, tmux server and Claude config). Two users, as the
// demo has them: "owner" (the first, so the owner) and "brother", with the demo's test-only
// password. Started by playwright.config.ts beside the demo.
//   node scripts/e2e-empty.mjs <port>      (RUBBAN_PYTHON: the interpreter, default uv run python)
//   node scripts/e2e-empty.mjs <port> --no-owner
// With --no-owner (012 US2, tests/e2e/setup.spec.ts): no user at all, a throwaway folder tree to
// scan ("code", deep under a long folder name, with three git folders and a CLAUDE.md of its own)
// and the setup link printed as `rub up` prints it: the real setup.issue and setup.link, through
// the CLI's own message. Then a
// line `E2E_CODE=<folder>` names the tree, for the spec to add as a scan folder.
//
// The Python child owns its folders and removes them itself (atexit, as tests/fixtures/board_demo.py
// does), never this script: Playwright signals the whole process group at the end of a run
// (playwright.config.ts asks for SIGTERM, gracefulShutdown), so a cleanup here may never run. A run
// that was killed outright (SIGKILL) still leaves them: the next start removes those of dead PIDs.
import { spawn } from "node:child_process";
import { fileURLToPath } from "node:url";

const port = Number(process.argv[2]);
if (!Number.isInteger(port) || port <= 0) {
  console.error("e2e-empty: a port is needed");
  process.exit(2);
}
const noOwner = process.argv.slice(3).includes("--no-owner");
const repo = fileURLToPath(new URL("../..", import.meta.url));
const [cmd, ...pre] = (process.env.RUBBAN_PYTHON ?? "uv run python").split(" ");

// Rubban's own folders and the service, as board_demo.py prepares them; then the service for the
// board alone (run_foreground with no workspace, as `rub serve` with no project). Every folder is
// named by the service's PID: the base folder in the temp folder, the runtime folder short (the
// hook socket's path must fit a Unix socket address), the tmux server by name.
const script = `
import atexit, os, shutil, signal, subprocess, sys, tempfile
from pathlib import Path

# Until the service takes SIGTERM over (run_foreground stops cleanly on it), a SIGTERM still exits
# through atexit, so the folders go even when the run ends during the setup.
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

TMP = Path(tempfile.gettempdir())
RUN = Path("/tmp")

def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True

def remove(pid, base, runtime):
    subprocess.run(["tmux", "-L", f"rubban-e2e-empty-{pid}", "kill-server"], capture_output=True, check=False)
    if base is not None:
        shutil.rmtree(base, ignore_errors=True)
    shutil.rmtree(runtime, ignore_errors=True)

# Left by runs killed outright: only those whose service is gone.
for found in [*TMP.glob("rubban-e2e-empty-*"), *RUN.glob("rube2e-empty-*")]:
    pid = found.name.split("-")[3] if found.name.startswith("rubban-") else found.name.split("-")[2]
    if pid.isdigit() and not alive(int(pid)):
        shutil.rmtree(found, ignore_errors=True)
        subprocess.run(["tmux", "-L", f"rubban-e2e-empty-{pid}", "kill-server"], capture_output=True, check=False)

pid = os.getpid()
base = Path(tempfile.mkdtemp(prefix=f"rubban-e2e-empty-{pid}-"))
runtime = RUN / f"rube2e-empty-{pid}"
atexit.register(remove, pid, base, runtime)
os.environ.update(
    RUBBAN_CONFIG_DIR=str(base / "cfg"),
    RUBBAN_STATE_DIR=str(base / "state"),
    RUBBAN_RUNTIME_DIR=str(runtime),
    RUBBAN_TMUX_SOCKET=f"rubban-e2e-empty-{pid}",
    RUBBAN_TMUX_CONF="/dev/null",
    CLAUDE_CONFIG_DIR=str(base / "claude-config"),
)

from rubban import paths
from rubban.service import auth
from rubban.service.runner import run_foreground
from rubban.store import db
locs = paths.prepare(paths.resolve())
paths.write_private_file(locs.service_config, f"[listen]\\nport = {int(sys.argv[1])}\\n".encode())
conn = db.connect(locs.database)
if sys.argv[3] == "no-owner":
    from rubban.cli.common import say
    from rubban.service import runner, setup
    # Deep, with one long name and no place to break it: a path that must wrap on a phone (the
    # wizard shows it in sentences, boxes and choices; tests/e2e/setup.spec.ts checks no sideways
    # scroll at 390 wide).
    code = base / "workspaces" / "averyverylongfoldernamewithnoplacetobreakitforthewizardlayoutcheck" / "clients" / "code"
    for name in ("alpha", "beta", "gamma"):
        (code / name / ".git").mkdir(parents=True)
    (code / "CLAUDE.md").write_text("# throwaway folder for the setup wizard's end-to-end test\\n")
    url = runner.service_url(locs)
    say("cli:up.setup_link", link=setup.link(url, setup.issue(conn)))
    print(f"E2E_CODE={code}")
    sys.stdout.flush()
else:
    auth.create_user(conn, "owner", sys.argv[2])
    auth.create_user(conn, "brother", sys.argv[2])
conn.close()
run_foreground(locs, None)
`;

const child = spawn(cmd, [...pre, "-c", script, String(port), "demo-password-123", noOwner ? "no-owner" : "users"], { cwd: repo, stdio: "inherit" });

// Run on its own (not under Playwright), a signal to this script reaches the service too.
for (const signal of ["SIGINT", "SIGTERM"]) process.on(signal, () => child.kill(signal));
child.on("exit", (code) => process.exit(code ?? 0));
