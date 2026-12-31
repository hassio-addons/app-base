#!/usr/bin/env python3
"""Test a base image by running it: test.py <image>.

Starts a container with a small service in it, and checks if it starts, stops,
and handles problems the way our apps count on.
"""

import http.server
import json
import os
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

BASE_IMAGE = sys.argv.pop(1) if len(sys.argv) > 1 else "test-base"
IMAGE = "test-base-service"
SUPERVISOR = {
    "/supervisor/ping": {},
    "/info": {"arch": "amd64", "homeassistant": "2026.12.0", "supervisor": "1"},
    "/addons/self/info": {"name": "Test app", "version": "1.2.3", "options": {}},
    "/addons/self/options/config": {"log_level": "debug"},
}


def docker(*arguments: str, check: bool = True) -> str:
    """Run Docker, and return what it says."""
    result = subprocess.run(
        ["docker", *arguments],
        check=False,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    if check and result.returncode:
        raise RuntimeError(f"docker {arguments[0]}: {result.stdout}")
    return result.stdout.strip()


class Supervisor(http.server.BaseHTTPRequestHandler):
    """Answer like the Supervisor does, on the socket an app gets."""

    def do_GET(self) -> None:
        """Answer a request."""
        data = SUPERVISOR.get(self.path.replace("/apps/", "/addons/"))
        answer = {"result": "ok", "data": data}
        if data is None:
            answer = {"result": "error", "message": f"Unknown: {self.path}"}
        body = json.dumps(answer).encode()
        self.send_response(404 if data is None else 200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def address_string(self) -> str:
        """Return who is calling, which a socket doesn't tell."""
        return "app"

    def log_message(self, *_: object) -> None:
        """Keep quiet."""


class BaseImage(unittest.TestCase):
    """Tests for the base image."""

    def start(self, behavior: str = "", *options: str) -> str:
        """Start a container, and wait for its service to run."""
        name = docker("run", "--detach", f"--env=BEHAVIOR={behavior}", *options, IMAGE)
        self.addCleanup(docker, "rm", "--force", name)
        self.wait_for(lambda: "Started" in docker("logs", name), name)
        return name

    def wait_for(self, condition: callable, name: str) -> None:
        """Wait until something is the case."""
        end = time.monotonic() + 30
        while not condition():
            if time.monotonic() > end:
                self.fail(f"Took too long:\n{docker('logs', name)}")
            time.sleep(0.2)

    def running(self, name: str) -> bool:
        """Return if the container runs."""
        return docker("inspect", "--format={{.State.Running}}", name) == "true"

    def exit_code(self, name: str) -> int:
        """Return the exit code of the container."""
        return int(docker("inspect", "--format={{.State.ExitCode}}", name))

    def stop(self, name: str) -> None:
        """Stop the container, which should be quick and without errors."""
        start = time.monotonic()
        docker("stop", "--time=20", name)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(self.exit_code(name), 0, docker("logs", name))

    def test_stop(self) -> None:
        """Stopping is not an error, and the log only has what matters."""
        name = self.start()
        self.stop(name)
        log = docker("logs", name).splitlines()
        self.assertEqual(len(log), 2, log)
        self.assertIn("using log level default", log[0])
        self.assertIn("Service service stopped", log[1])

    def test_stop_with_exit_code(self) -> None:
        """Stopping is not an error either if the service thinks it is."""
        self.stop(self.start("ignore-stop"))

    def test_crash(self) -> None:
        """A crash stops the app, with the exit code of the service."""
        name = self.start("crash")
        self.wait_for(lambda: not self.running(name), name)
        self.assertEqual(self.exit_code(name), 7)
        self.assertIn("crashed with exit code 7", docker("logs", name))

    def test_killed(self) -> None:
        """A service that is killed starts again, and that's the end of it."""
        name = self.start("killed")
        self.wait_for(lambda: docker("logs", name).count("Started") == 2, name)
        self.assertIn("killed by signal 11", docker("logs", name))
        self.stop(name)

    def test_restart_service(self) -> None:
        """Restarting a service leaves the app running."""
        name = self.start()
        docker("exec", name, "service", "service", "restart")
        self.wait_for(lambda: docker("logs", name).count("Started") == 2, name)
        self.assertTrue(self.running(name))
        self.stop(name)

    def test_supervisor(self) -> None:
        """The banner is shown, and the log level of the app is used."""
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "supervisor.sock"
            server = socketserver.ThreadingUnixStreamServer(str(path), Supervisor)
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            path.chmod(0o666)
            os.chmod(folder, 0o755)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            name = self.start(
                "",
                f"--volume={folder}:/run/supervisor/api",
                "--env=SUPERVISOR_SOCKET=/run/supervisor/api/supervisor.sock",
            )
            log = docker("logs", name)
            self.assertIn("App: Test app", log)
            self.assertIn("App version: 1.2.3", log)
            self.assertIn("Log level is set to DEBUG", log)
            self.assertIn("using log level 6", log)

    def test_tools(self) -> None:
        """The tools our apps use are there, and work."""
        output = docker(
            "run", "--rm", "--entrypoint=bash", IMAGE, "-c",
            "echo '{\"name\": \"test\"}' > /tmp/config"
            " && echo 'Hello {{ .name }}' > /tmp/template"
            " && tempio -conf /tmp/config -template /tmp/template"
            " && jq --raw-output .name /tmp/config"
            " && curl --version > /dev/null",
        )  # fmt: skip
        self.assertEqual(output.split(), ["Hello", "test", "test"])


if __name__ == "__main__":
    docker(
        "build", f"--build-arg=BUILD_FROM={BASE_IMAGE}", f"--tag={IMAGE}",
        str(Path(__file__).parent),
    )  # fmt: skip
    unittest.main(verbosity=2)
