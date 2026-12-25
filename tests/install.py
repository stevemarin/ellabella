#!/usr/bin/env python3
"""142: a release installed on a machine that has none of this.

tools/release.sh writes the archive, and a sandbox (bwrap: its own files,
processes and no network) is the machine: a system's /usr, an empty home and
/tmp, and no cc on its PATH (Debian's is a link through /etc/alternatives,
which isn't there). In it the archive is installed, and then

  aoc        an Advent of Code file, with its input, in a directory of the
             user's; it imports @std/std.ella (141)
  commands   eb --version, check, fmt and doc
  cc         the same file, and a kernel, with a cc
  damaged    an archive that isn't what its .sha256 says is refused
  uninstall  removes what was installed, and nothing else

Without bwrap, or where it can't make a sandbox, this says so and passes.

  python3 tests/install.py
"""

import os
import shutil
import subprocess
import sys
import tempfile

import memo

HOME = "/home/new"
INPUTS = ["eb", "VERSION", "tools/release.sh", "tools/install.sh", "runtime/prelude.h", "docs/reference.md", "docs/guide.md",
          "docs/std.md", "examples/aoc/2026/day01.ella"]  # fmt: skip
KERNEL = """import "@std/c.eb"
twice = c_load(kernel('twice, ['i64], 'i64, `(fn(n): n * 2)))
print(twice(21))
"""


def inputs_of_day() -> list[str]:
    day = "examples/aoc/2026"
    return [f"{day}/{f}" for f in sorted(os.listdir(f"{memo.ROOT}/{day}")) if f.startswith("day01") and f.endswith(".txt")]


def sandbox(script: str, give: str, cc: bool = False) -> tuple[int, str]:
    """script's status and output on the new machine, where give is /media"""
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--clearenv", "--ro-bind", "/usr", "/usr"]
    for d in ("bin", "lib", "lib64", "sbin"):
        if os.path.islink(f"/{d}"):
            cmd += ["--symlink", os.readlink(f"/{d}"), f"/{d}"]
        elif os.path.isdir(f"/{d}"):
            cmd += ["--ro-bind", f"/{d}", f"/{d}"]
    if cc:
        cmd += ["--ro-bind-try", "/etc/alternatives", "/etc/alternatives"]
    cmd += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", HOME, "--ro-bind", give, "/media",
            "--setenv", "HOME", HOME, "--setenv", "PATH", f"{HOME}/.local/bin:/usr/bin:/bin", "--chdir", HOME,
            "sh", "-c", script]  # fmt: skip
    r = subprocess.run(cmd, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    return r.returncode, r.stdout + r.stderr


def check() -> tuple[int, str]:
    texts = inputs_of_day()
    out: list[str] = []
    bad = 0

    def say(name: str, ok: bool, what: str) -> None:
        nonlocal bad
        bad += not ok
        out.append(f"{'ok  ' if ok else 'FAIL'} {name:10} {what}")

    with tempfile.TemporaryDirectory() as d:
        r = memo.run([f"{memo.ROOT}/tools/release.sh", d], capture_output=True, text=True, check=False)
        if r.returncode:
            return 1, f"FAIL release.sh:\n{r.stdout}{r.stderr}"
        archive = os.path.basename(r.stdout.strip())
        out.append(f"{archive}: {os.path.getsize(os.path.join(d, archive)) / 1e6:.1f} MB")
        with open(f"{memo.ROOT}/examples/aoc/2026/day01.ella") as f:
            day = f.read().replace("../../../lib/std.ella", "@std/std.ella")
        with open(f"{d}/day01.ella", "w") as f:
            f.write(day)
        for name in texts:
            shutil.copy(f"{memo.ROOT}/{name}", d)
        with open(f"{d}/twice.ella", "w") as f:
            f.write(KERNEL)
        here = memo.run([f"{memo.ROOT}/eb", f"{d}/day01.ella"], capture_output=True, text=True, check=False)
        want = here.stdout
        install = (f"set -e; tar -xzOf /media/{archive} --wildcards '*/install.sh' > install.sh; "
                   f"sh install.sh /media/{archive}; mkdir aoc; cp /media/day01* /media/twice.ella aoc; cd aoc; echo ==; ")  # fmt: skip
        for cc in (False, True):
            code, got = sandbox(install + "eb day01.ella", d, cc)
            head, _, ran = got.partition("==\n")
            say("cc" if cc else "aoc", code == 0 and ran == want and ("there is no cc" in head) == (not cc),
                "day01.ella prints what it does here" + (", with a cc" if cc else ", with no cc"))  # fmt: skip
            if code or ran != want:
                out.append(got[-1500:])
        code, got = sandbox(install + "eb twice.ella", d, True)
        say("cc", code == 0 and got.endswith("==\n42\n"), "a kernel is built and called")
        if not got.endswith("==\n42\n"):
            out.append(got[-1500:])
        with open(f"{memo.ROOT}/VERSION") as f:
            version = f.read().strip()
        code, got = sandbox(install + "eb --version; eb check day01.ella; eb fmt --check day01.ella || true; "
                            "printf '## Two.\\ndef two(): 2\\n' > two.ella; eb doc two.ella | head -1", d)  # fmt: skip
        say("commands", code == 0 and f"==\neb {version}" in got and "Traceback" not in got and "!!" not in got.replace("!! warning", ""), "--version, check, fmt, doc")
        if "!!" in got or code:
            out.append(got[-1500:])
        code, got = sandbox(install + "cd; echo mine > .local/bin/mine; sh install.sh --uninstall; find .local -type f; test ! -e .local/lib/eb", d)
        say("uninstall", code == 0 and got.endswith("\n.local/bin/mine\n"), "nothing but what was installed goes")
        with open(f"{d}/{archive}", "ab") as g:
            g.write(b"x")
        code, got = sandbox(f"tar -xzOf /media/{archive} --wildcards '*/install.sh' > install.sh 2> /dev/null; sh install.sh /media/{archive}; ls .local/lib", d)
        say("damaged", "isn't what" in got and "eb" not in got.splitlines()[-1].split(), "an archive that has changed is refused")
    return bad, "\n".join(out)


def main() -> int:
    probe = shutil.which("bwrap") and subprocess.run(
        ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"], capture_output=True, check=False).returncode  # fmt: skip
    if probe != 0:
        print("skipped: there is no bwrap here, or it can't make a sandbox")
        return 0
    lib = [f"{d}/{f}" for d in ("lib", "runtime/contracts", "vendor/yyjson") for f in os.listdir(f"{memo.ROOT}/{d}")]
    code, text = memo.memo(["install"], check, INPUTS + inputs_of_day() + lib)
    print(text)
    return 1 if code else 0


if __name__ == "__main__":
    status = main()
    print(f"memo: {memo.stats['ran']} of {memo.stats['ran'] + memo.stats['reused']} runs ran, {memo.stats['reused']} reused")
    sys.exit(status)
