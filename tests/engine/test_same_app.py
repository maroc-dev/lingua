import ntpath
from types import SimpleNamespace

import pytest

from voxgo.audio import process_loopback
from voxgo.audio.process_loopback import app_key

LOCAL = r"C:\Users\x\AppData\Local"


@pytest.mark.parametrize("one, other, same", [
    (r"Discord\app-1.0.9100\Discord.exe", r"discord\APP-1.0.9101\discord.exe", True),
    (r"slack\app-4.36.140\slack.exe", r"slack\app-4.37.0-beta2\slack.exe", True),
    (r"GitHubDesktop\app-3.3.6\GitHubDesktop.exe", r"GitHubDesktop\app-3.4.0\GitHubDesktop.exe", True),
    (r"Discord\app-1.0.9100\Discord.exe", r"DiscordPTB\app-1.0.9100\DiscordPTB.exe", False),
    (r"Discord\app-1.0.9100\Discord.exe", r"DiscordPTB\app-1.0.9100\Discord.exe", False),
    (r"Discord\app-1.0.9100\Discord.exe", r"Discord\app-1.0.9100\Update.exe", False),
    (r"Discord\app-1.0.9100\Discord.exe", r"Discord\Discord.exe", False),
    (r"Tools\app-red\Tool.exe", r"Tools\app-blue\Tool.exe", False),
    (r"Tools\app-1\Tool.exe", r"Tools\app-2\Tool.exe", False),  # a number alone is no version
    (r"Tools\my-app-1.0\Tool.exe", r"Tools\my-app-2.0\Tool.exe", False),
])
def test_only_the_folder_of_the_version_is_left_out(one, other, same):
    assert (app_key(rf"{LOCAL}\{one}") == app_key(rf"{LOCAL}\{other}")) is same


def test_an_app_that_updated_itself_is_found(monkeypatch):
    running = rf"{LOCAL}\Discord\app-1.0.9101\Discord.exe"
    monkeypatch.setattr(process_loopback, "os", SimpleNamespace(path=ntpath, getpid=lambda: 1))
    monkeypatch.setattr(process_loopback, "_processes", lambda: [(10, 1, "Discord.exe"), (11, 10, "Discord.exe")])
    monkeypatch.setattr(process_loopback, "process_identity", lambda pid: {"pid": pid, "path": running, "started": 1})

    def found(path):
        return process_loopback.resolve_target(SimpleNamespace(process_path=path))
    assert found(rf"{LOCAL}\Discord\app-1.0.9100\Discord.exe") == {"pid": 10, "path": running, "started": 1}
    with pytest.raises(process_loopback.ProcessUnavailable):
        found(rf"{LOCAL}\Other\app-1.0.9100\Discord.exe")
