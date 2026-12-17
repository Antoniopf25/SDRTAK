"""
Commands that only read files or print help must work with no SDR plugged in,
on any system. Runs sdr.py the way a user would.

Run:
    python3 tests/sw/test_cli_no_radio.py
"""

import os
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def run(*args):
    r = subprocess.run([sys.executable, os.path.join(ROOT, "src", "sdr.py"), *args],
                       capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=120, cwd=ROOT)
    return r.returncode, r.stdout + r.stderr


def test_lists():
    with tempfile.TemporaryDirectory() as out:
        for args in (["fm", "--list"], ["record", "--list-presets"]):
            code, text = run("--output", out, *args)
            assert code == 0 and "No SDR" not in text, (args, code, text)
            assert len(text.splitlines()) > 3, text
    print("  [PASS] fm --list and record --list-presets need no radio")


def test_replay_reaches_the_file():
    with tempfile.TemporaryDirectory() as out:
        missing = os.path.join(out, "nothing.cu8")
        _, text = run("--output", out, "replay", missing)
        assert "nothing.cu8" in text, text
        assert "RTL-SDR" not in text, text
    print("  [PASS] replay asks for its file, not for a radio")


def test_enroll_needs_no_config_pref():
    with tempfile.TemporaryDirectory() as out:
        code, text = run("--output", out, "--tak-dir", out, "tak-enroll", "--help")
        assert code == 0 and "--insecure" in text, text
    print("  [PASS] tak-enroll options")


if __name__ == "__main__":
    test_lists()
    test_replay_reaches_the_file()
    test_enroll_needs_no_config_pref()
    print("All radio-less command tests passed")
