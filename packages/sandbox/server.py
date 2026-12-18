# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Speda Sandbox — isolated command-execution service.

A minimal HTTP exec server that runs inside its OWN container, separate from the
API. Speda's run_command skill posts commands here; this runs them in a
persistent /workspace directory and returns the output.

Security model:
  - Runs in an isolated container (no host mounts except the workspace volume,
    resource-limited, reachable only on the internal Docker network).
  - It holds NO secrets — the API's .env, database, and keys are not present here.
  - Every command runs with a hard timeout so nothing hangs forever.
  - State (files, installed packages in /workspace) persists across commands so
    Speda can work like it's using a real computer.

This is deliberately tiny and dependency-light (stdlib only) so the sandbox image
stays small and fast to build.
"""

import json
import os
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

WORKSPACE = os.environ.get("SANDBOX_WORKSPACE", "/workspace")
MAX_TIMEOUT = int(os.environ.get("SANDBOX_MAX_TIMEOUT", "120"))
MAX_OUTPUT = 100_000  # cap returned bytes so a runaway command can't flood the API
MAX_UPLOAD = 64 * 1024 * 1024  # a document handed in for rendering or editing


class _Agent:
    """A throwaway ssh-agent holding a persona's keys for one command.

    The API sends the keys with the command; they go to the agent over stdin and
    are never written to disk. The agent and its socket are gone when the command
    returns, so a background job that needs SSH must finish its SSH work inside
    the command (or start the long work on the remote host).
    """

    def __init__(self, keys):
        import tempfile
        self.keys, self.proc = keys, None
        self.folder = tempfile.mkdtemp(prefix="ssh-agent-")
        self.socket = os.path.join(self.folder, "agent.sock")
        self.loaded, self.error = 0, None

    def __enter__(self):
        import time
        try:
            self.proc = subprocess.Popen(["ssh-agent", "-D", "-a", self.socket], stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True)
            deadline = time.monotonic() + 5
            while not os.path.exists(self.socket) and time.monotonic() < deadline:
                time.sleep(0.02)
            env = {**os.environ, "SSH_AUTH_SOCK": self.socket}
            for key in self.keys:
                text = key if key.endswith("\n") else key + "\n"
                done = subprocess.run(["ssh-add", "-q", "-"], input=text, env=env, text=True,
                                      capture_output=True, timeout=10)
                if done.returncode == 0:
                    self.loaded += 1
                else:
                    self.error = (done.stderr or "ssh-add failed").strip()[:300]
        except Exception as exc:  # noqa: BLE001 - the command still runs; the API reports the missing keys
            self.error = f"ssh-agent unavailable: {exc}"
        return self

    def env(self):
        return {**os.environ, "SSH_AUTH_SOCK": self.socket} if self.loaded else None

    def report(self):
        return {"loaded": self.loaded, **({"error": self.error} if self.error else {})}

    def __exit__(self, *exc):
        import shutil
        if self.proc is not None and self.proc.poll() is None:
            self.proc.kill()
            try:
                self.proc.wait(timeout=3)
            except Exception:  # noqa: BLE001
                pass
        shutil.rmtree(self.folder, ignore_errors=True)
        return False


def _run(command: str, timeout: int, workdir: str, ssh_keys=None) -> dict:
    if ssh_keys:
        with _Agent(ssh_keys) as agent:
            return {**_execute(command, timeout, workdir, env=agent.env()), "ssh_agent": agent.report()}
    return _execute(command, timeout, workdir)


def _execute(command: str, timeout: int, workdir: str, env=None) -> dict:
    import signal
    os.makedirs(workdir, exist_ok=True)
    effective_timeout = min(max(timeout, 1), MAX_TIMEOUT)
    proc = None
    try:
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=workdir,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=(os.name != "nt"),
        )
        out, err = proc.communicate(timeout=effective_timeout)
        return {
            "stdout": (out or "")[:MAX_OUTPUT],
            "stderr": (err or "")[:MAX_OUTPUT],
            "exit_code": proc.returncode,
            "timed_out": False,
            "process_tree_stopped": True,
        }
    except subprocess.TimeoutExpired as e:
        tree_stopped = False
        if proc is not None:
            try:
                if os.name != "nt" and hasattr(os, "killpg"):
                    os.killpg(proc.pid, signal.SIGKILL)
                else:
                    proc.kill()
                proc.wait(timeout=3)
                tree_stopped = True
            except Exception:  # noqa: BLE001
                tree_stopped = proc.poll() is not None
        out_text = e.stdout.decode("utf-8", errors="replace") if isinstance(e.stdout, bytes) else (e.stdout or "")
        return {
            "stdout": out_text[:MAX_OUTPUT],
            "stderr": f"Command timed out after {timeout}s.",
            "exit_code": 124,
            "timed_out": True,
            "process_tree_stopped": tree_stopped,
        }
    except Exception as e:  # noqa: BLE001
        return {"stdout": "", "stderr": f"Execution error: {e}", "exit_code": 1, "timed_out": False}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            self._send(200, {"status": "ok", "workspace": WORKSPACE})
        elif self.path.startswith("/file?"):
            self._serve_file()
        else:
            self._send(404, {"error": "not found"})

    def _workspace_path(self):
        from urllib.parse import urlparse, parse_qs
        q = parse_qs(urlparse(self.path).query)
        rel = (q.get("path", [""])[0]).lstrip("/")
        target = os.path.normpath(os.path.join(WORKSPACE, rel))
        root = os.path.normpath(WORKSPACE)
        return target if rel and target.startswith(root + os.sep) else None

    def do_PUT(self):  # noqa: N802
        """Write the request body to a workspace file (the API hands documents in this way)."""
        target = self._workspace_path() if self.path.startswith("/file?") else None
        if target is None:
            self._send(404, {"error": "not found"})
            return
        length = int(self.headers.get("Content-Length", 0))
        if length <= 0 or length > MAX_UPLOAD:
            self._send(413, {"error": "file is empty or too large"})
            return
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "wb") as f:
            remaining = length
            while remaining:
                chunk = self.rfile.read(min(remaining, 1 << 20))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining:
            os.remove(target)
            self._send(400, {"error": "upload ended early"})
            return
        self._send(200, {"written": length})

    def _serve_file(self):
        target = self._workspace_path()
        if target is None or not os.path.isfile(target):
            self._send(404, {"error": "file not found in workspace"})
            return
        with open(target, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        if self.path != "/exec":
            self._send(404, {"error": "not found"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
        except Exception:  # noqa: BLE001
            self._send(400, {"error": "invalid JSON body"})
            return

        command = (data.get("command") or "").strip()
        if not command:
            self._send(400, {"error": "missing 'command'"})
            return
        timeout = int(data.get("timeout", 30))
        # Optional subdir under the workspace (kept inside /workspace)
        sub = (data.get("workdir") or "").lstrip("/")
        workdir = os.path.normpath(os.path.join(WORKSPACE, sub))
        if not workdir.startswith(WORKSPACE):
            workdir = WORKSPACE

        keys = data.get("ssh_keys") or []
        if not isinstance(keys, list) or not all(isinstance(k, str) for k in keys):
            self._send(400, {"error": "ssh_keys must be a list of private keys"})
            return
        self._send(200, _run(command, timeout, workdir, keys[:20]))

    def log_message(self, *args):  # silence default stderr logging
        return


if __name__ == "__main__":
    port = int(os.environ.get("SANDBOX_PORT", "9000"))
    os.makedirs(WORKSPACE, exist_ok=True)
    print(f"Speda sandbox exec server on :{port}, workspace={WORKSPACE}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
