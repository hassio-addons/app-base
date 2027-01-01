"""Tests for the base image, by running a small app that uses it."""

import subprocess
import time

from pytest_homeassistant_app import App, StartApp, wait_until


def docker(*arguments: str) -> str:
    """Run Docker, and return what it says."""
    return subprocess.run(
        ["docker", *arguments],
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    ).stdout.strip()


async def test_stops(start_app: StartApp) -> None:
    """Stopping is quick and not an error, and the log only has what matters."""
    app = await start_app()
    await app.wait_for_log("Started")

    start = time.monotonic()
    assert await app.stop() == 0
    assert time.monotonic() - start < 3

    logs = await app.logs()
    assert "s6-rc" not in logs
    last = logs[logs.index("Started") :].splitlines()
    assert len(last) == 2, last
    assert "Service service stopped" in last[1]


async def test_stops_with_an_exit_code(start_app: StartApp) -> None:
    """Stopping is not an error either if the service thinks it is."""
    app = await start_app(options={"behavior": "ignore-stop"})
    await app.wait_for_log("Started")
    assert await app.stop() == 0


async def test_stops_after_a_crash(start_app: StartApp) -> None:
    """A crash stops the app, with the exit code of the service."""
    app = await start_app(options={"behavior": "crash"})
    assert await app.wait_for_exit() == 7
    assert "crashed with exit code 7" in await app.logs()


async def test_starts_what_was_killed(start_app: StartApp) -> None:
    """A service that is killed starts again, and that's the end of it."""
    app = await start_app(options={"behavior": "killed"})
    await app.wait_for_log("Started", times=2)
    assert "killed by signal 11" in await app.logs()
    assert await app.stop() == 0


async def test_restarts_a_service(start_app: StartApp) -> None:
    """Restarting a service leaves the app running."""
    app = await start_app()
    await app.wait_for_log("Started")
    await app.run("service", "service", "restart")
    await app.wait_for_log("Started", times=2)
    assert await app.is_running()
    assert await app.stop() == 0


async def test_uses_the_supervisor(start_app: StartApp) -> None:
    """The banner is shown, and the log level of the app is used."""
    app = await start_app(options={"log_level": "debug"})
    await app.wait_for_log("Started")
    logs = await app.logs()
    assert "App: Test app" in logs
    assert "App version: 1.0.0" in logs
    assert "Log level is set to DEBUG" in logs
    assert "using log level 6" in logs


async def test_works_without_a_supervisor(app_image: str) -> None:
    """The image also starts and stops on its own, without any errors."""
    # The plugin always has a Supervisor, so this one starts without the plugin
    name = docker("run", "--detach", app_image)
    try:

        async def started() -> bool:
            return "Started" in docker("logs", name)

        await wait_until(
            started, lambda: f"Not started:\n{docker('logs', name)}", timeout=30
        )

        start = time.monotonic()
        docker("stop", "--time=20", name)
        assert time.monotonic() - start < 3
        logs = docker("logs", name).splitlines()
        assert docker("inspect", "--format={{.State.ExitCode}}", name) == "0", logs
        assert len(logs) == 2, logs
        assert "using log level default" in logs[0]
        assert "Service service stopped" in logs[1]
    finally:
        docker("rm", "--force", name)


async def test_has_tools(shared_app: App) -> None:
    """The tools our apps use are there, and work."""
    assert await shared_app.run("curl", "--version")
    await shared_app.run("sh", "-c", """echo '{"name": "test"}' > /tmp/config""")
    await shared_app.run("sh", "-c", "echo 'Hello {{ .name }}' > /tmp/template")
    output = await shared_app.run("jq", "--raw-output", ".name", "/tmp/config")
    assert output.strip() == "test"
    output = await shared_app.run(
        "tempio", "-conf", "/tmp/config", "-template", "/tmp/template"
    )
    assert output.strip() == "Hello test"
