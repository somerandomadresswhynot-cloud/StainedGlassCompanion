"""Optional read-only effect dispatch on a private, session-owned D-Bus."""
import os
import queue
import re
import shutil
import subprocess
import threading
from uuid import UUID

ACTION = "org.stainedglass.refresh.prefs"
SIGNATURE = re.compile(r"^\(\(?(true|false),\s+signature ['\"]([^'\"]*)['\"]")
FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class NativeSnapshots:
    def __init__(self, process, client, address, tag):
        self.process, self.client, self.address = process, client, address
        self.destination = "org.inkscape.Inkscape." + tag
        self.path = "/" + self.destination.replace(".", "/")

    @classmethod
    def start(cls, tag):
        client = shutil.which("gdbus")
        daemon = shutil.which("dbus-daemon")
        if not client or not daemon:
            raise RuntimeError("Automatic snapshots need gdbus and dbus-daemon on PATH")
        address = ["--address=nonce-tcp:host=127.0.0.1"] if os.name == "nt" else []
        process = subprocess.Popen([daemon, "--session", "--nofork", "--print-address=1", *address],
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                                   creationflags=FLAGS)
        result = queue.Queue(1)
        threading.Thread(target=lambda: result.put(process.stdout.readline(4096)),
                         daemon=True).start()
        try:
            address = result.get(timeout=3.).strip()
            options = address.split(",", 1)[0]
            if not (options.startswith("unix:") or options == "nonce-tcp:host=127.0.0.1"):
                raise RuntimeError("A private local D-Bus address could not be verified")
        except (queue.Empty, RuntimeError) as error:
            if process.poll() is None:
                process.terminate()
            raise RuntimeError("Could not start a private D-Bus for this editor") from error
        return cls(process, client, address, tag)

    def call(self, method, *arguments):
        try:
            result = subprocess.run(
                [self.client, "call", "--address", self.address, "--dest", self.destination,
                 "--object-path", self.path, "--timeout", "2", "--method", "org.gtk.Actions." + method,
                 *arguments], capture_output=True, text=True, timeout=3., creationflags=FLAGS,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("Editor action timed out") from error
        if result.returncode:
            raise RuntimeError("Editor action is unavailable on the private bus")
        return result.stdout.strip()

    def describe(self, action):
        match = SIGNATURE.match(self.call("Describe", action))
        return (match[1] == "true", match[2]) if match else (False, None)

    def signature(self):
        enabled, parameter = self.describe(ACTION)
        return parameter if enabled else None

    def __call__(self, request):
        identifier = str(UUID(request))
        if self.signature() != "a{ss}":
            raise RuntimeError("The read-only effect does not expose an enabled a{ss} action")
        self.call("Activate", ACTION, "[<{'request': '" + identifier + "'}>]", "{}")
        # A successful call alone says nothing about the supplied document.

    def close(self):
        if self.process.poll() is None:
            self.process.terminate()
