#!/usr/bin/env python3
"""予想を確かめるための使い捨ての写しを作り、その中だけでコマンドを動かし、片付ける。

run は、写しの外への書き込みと通信を OS の機能で止める（macOS は sandbox-exec、Linux は bwrap）。
止められない環境では動かさない。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

PREFIX = "predict-then-run-"
MARKER = "scratch.json"
# clone と checkout で、利用者の hook と LFS の download を動かさない。
GIT = ["git", "--no-optional-locks", "-c", "core.hooksPath=/dev/null"]

# git や言語の実行環境が起動に使う service だけを残す。ほかの process に仕事を頼む道を塞ぐ。
MACH_SERVICES = [
    "com.apple.system.opendirectoryd.libinfo",
    "com.apple.system.opendirectoryd.membership",
    "com.apple.system.notification_center",
    "com.apple.system.logger",
    "com.apple.logd",
    "com.apple.bsd.dirhelper",
]
SANDBOX_PROFILE = (
    "(version 1)(allow default)(deny network*)(deny appleevent-send)(deny lsopen)(deny job-creation)"
    "(deny signal (target others))(allow signal (target same-sandbox))"
    "(deny mach-register)(deny mach-lookup)"
    + "".join(f'(allow mach-lookup (global-name "{name}"))' for name in MACH_SERVICES)
    + '(deny file-write*)(allow file-write* (subpath (param "REPO")) (subpath (param "TMP")) (subpath "/dev"))'
    # macOS の /bin/bash は、heredoc の一時ファイルを TMPDIR ではなくここに作り、すぐ消す。
    + '(allow file-write* (regex #"^/private/(var/)?tmp/sh-thd[^/]*$"))'
)
# 外で動いている process の socket を指す変数。
SOCKET_VARIABLES = ["SSH_AUTH_SOCK", "DOCKER_HOST", "DBUS_SESSION_BUS_ADDRESS", "TMUX"]
PLAIN_DIFF = ["--no-ext-diff", "--no-textconv"]


class Refused(Exception):
    pass


def git(root: Path, *args: str) -> bytes:
    done = subprocess.run(
        [*GIT, "-C", str(root), *args], capture_output=True, env={**os.environ, "GIT_LFS_SKIP_SMUDGE": "1"}
    )
    if done.returncode:
        raise Refused(f"git {args[0]} に失敗しました: {done.stderr.decode(errors='replace').strip()}")
    return done.stdout


def paths(raw: bytes) -> list[str]:
    return [os.fsdecode(p) for p in raw.split(b"\0") if p]


def untracked(root: Path) -> list[str]:
    return paths(git(root, "ls-files", "-z", "--others", "--exclude-standard"))


def fingerprint(root: Path) -> str:
    """利用者の作業ツリーが変わったかを比べるための値。無視されているファイルは見ない。"""
    digest = hashlib.sha256()
    for args in (("rev-parse", "HEAD"), ("status", "--porcelain", "-z"), ("diff", "--binary", *PLAIN_DIFF, "HEAD")):
        digest.update(git(root, *args))
    for name in untracked(root):
        path = root / name
        if path.is_file() and not path.is_symlink():
            digest.update(path.read_bytes())
    return digest.hexdigest()


def copy_tree(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = ["-Rc"] if sys.platform == "darwin" else ["-a", "--reflink=auto"]
    if subprocess.run(["cp", *flags, str(source), str(target)], capture_output=True).returncode:
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(source, target, symlinks=True)


def inside(repo: Path, name: str) -> Path:
    """写しの中の path を返す。commit された symlink をたどって写しの外に出るものは断る。"""
    target = repo / name
    parent = target.parent.resolve()
    if parent != repo and repo not in parent.parents:
        raise Refused(f"symlink をたどると写しの外に出るので、写せません: {name}")
    return target


def overlay_working_tree(root: Path, repo: Path) -> list[str]:
    """commit していない変更を写しに重ねる。写せなかったものを返す。"""
    skipped: list[str] = []
    for name in paths(git(root, "diff", "--name-only", "--no-renames", "-z", "HEAD")) + untracked(root):
        source, target = root / name, inside(repo, name)
        if target.is_symlink() or target.is_file():
            target.unlink()
        if source.is_dir() and not source.is_symlink():
            skipped.append(name)
            continue
        if os.path.lexists(source):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target, follow_symlinks=False)
    return skipped


def new(args: argparse.Namespace) -> int:
    root = Path(os.fsdecode(git(Path(args.root), "rev-parse", "--show-toplevel")).rstrip("\n")).resolve()
    extras: list[tuple[Path, str]] = []
    for name in args.with_path:
        source = Path(os.path.normpath(root / name))
        if root not in source.parents or not source.exists():
            raise Refused(f"--with は repository の中にあるものだけを指定できます: {name}")
        extras.append((source, str(source.relative_to(root))))
    commit = git(root, "rev-parse", "--verify", f"{args.ref or 'HEAD'}^{{commit}}").decode().strip()
    scratch = Path(tempfile.mkdtemp(prefix=PREFIX)).resolve()
    repo = scratch / "repo"
    try:
        (scratch / "tmp").mkdir()
        objects = os.fsdecode(git(root, "rev-parse", "--path-format=absolute", "--git-path", "objects")).rstrip("\n")
        marker = {
            "scratch": str(scratch),
            "source": str(root),
            "objects": objects,
            "fingerprint": fingerprint(root),
        }
        (scratch / MARKER).write_text(json.dumps(marker))
        git(root, "clone", "--quiet", "--shared", "--no-checkout", str(root), str(repo))
        git(repo, "checkout", "--quiet", "--detach", commit)
        # push 先を無くす。通信は run でも止まる。
        git(repo, "remote", "remove", "origin")
        skipped = [] if args.ref else overlay_working_tree(root, repo)
        for source, name in extras:
            target = inside(repo, name)
            if not os.path.lexists(target):
                copy_tree(source, target) if source.is_dir() else shutil.copy2(source, target)
    except BaseException:
        remove(scratch)
        raise
    ignored = paths(git(root, "ls-files", "-z", "--others", "--ignored", "--exclude-standard", "--directory"))
    report = {
        "scratch": str(scratch),
        "repo": str(repo),
        "commit": commit,
        "uncommitted_changes_included": not args.ref,
        "skipped": skipped,
        "ignored_not_copied": [n for n in ignored if n.rstrip("/") not in {e for _, e in extras}][:20],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


def load(name: str) -> tuple[Path, dict[str, str]]:
    scratch = Path(name).resolve()
    try:
        marker = json.loads((scratch / MARKER).read_text())
    except (OSError, ValueError):
        marker = {}
    if not scratch.name.startswith(PREFIX) or marker.get("scratch") != str(scratch):
        raise Refused(f"scratch.py が作った写しではありません: {scratch}")
    return scratch, marker


def isolated(scratch: Path, objects: str, command: list[str]) -> list[str]:
    # 目印には書かせない。clean は隔離の外で動き、目印の中身を信じるためである。
    repo, tmp = scratch / "repo", scratch / "tmp"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return ["sandbox-exec", "-D", f"REPO={repo}", "-D", f"TMP={tmp}", "-p", SANDBOX_PROFILE, *command]
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        return [
            *("bwrap", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/run"),
            # /tmp の socket を隠す。写しが参照する元の git object だけは読めるようにする。
            *("--tmpfs", "/tmp", "--tmpfs", "/var/tmp", "--ro-bind", objects, objects),
            *(
                "--bind",
                str(repo),
                str(repo),
                "--bind",
                str(tmp),
                str(tmp),
                "--unshare-net",
                "--unshare-pid",
                "--unshare-ipc",
            ),
            # 隠した場所への書き込みを、黙って消さずに失敗させる。写しの bind には効かない。
            *("--remount-ro", "/tmp", "--remount-ro", "/var/tmp"),
            *("--die-with-parent", "--", *command),
        ]
    raise Refused("写しの外への書き込みと通信を止める道具（sandbox-exec か bwrap）が無いので、動かしません")


def run(args: argparse.Namespace) -> int:
    scratch, marker = load(args.scratch)
    objects = marker["objects"]
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        raise Refused("動かすコマンドを -- の後に書いてください")
    repo = scratch / "repo"
    cwd = (repo / args.cwd).resolve()
    if cwd != repo and repo not in cwd.parents:
        raise Refused("--cwd は写しの中だけを指定できます")
    if subprocess.run(isolated(scratch, objects, ["true"]), capture_output=True, cwd=repo).returncode:
        raise Refused("sandbox-exec か bwrap がこの環境では働かないので、動かしません")
    tmp = str(scratch / "tmp")
    env = {**os.environ, "TMPDIR": tmp, "TMP": tmp, "TEMP": tmp, "PWD": str(cwd)}
    env = {name: value for name, value in env.items() if name not in SOCKET_VARIABLES}
    env |= {name: f"{tmp}/cache" for name in ("XDG_CACHE_HOME", "GOCACHE", "npm_config_cache")}
    process = subprocess.Popen(
        isolated(scratch, objects, command), cwd=cwd, env=env, stdin=subprocess.DEVNULL, start_new_session=True
    )
    try:
        code = process.wait(timeout=args.timeout)
    except subprocess.TimeoutExpired:
        print(f"scratch.py: {args.timeout} 秒で終わらないので止めました", file=sys.stderr)
        code = 124
    finally:
        # コマンドが残した子プロセスも止める。
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        process.wait()
    return code if code >= 0 else 128 - code


def remove(scratch: Path) -> None:
    # 書き込み禁止の directory が残っていても消せるようにする。
    for base, _, _ in os.walk(scratch):
        os.chmod(base, 0o700)
    shutil.rmtree(scratch)


def clean(args: argparse.Namespace) -> int:
    if not os.path.lexists(args.scratch):
        print(json.dumps({"removed": False, "reason": "already gone"}))
        return 0
    scratch, marker = load(args.scratch)
    try:
        unchanged = fingerprint(Path(marker["source"])) == marker["fingerprint"]
    except Refused:
        unchanged = False
    remove(scratch)
    print(json.dumps({"removed": True, "source_tree_unchanged": unchanged}))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    make = commands.add_parser("new", help="使い捨ての写しを作る")
    make.add_argument("--root", default=".")
    make.add_argument("--ref", help="この commit を写す。省くと、今の HEAD に commit していない変更を重ねる")
    make.add_argument("--with", dest="with_path", action="append", default=[], help="無視されている依存も写す")
    make.set_defaults(func=new)
    execute = commands.add_parser("run", help="写しの中で、外への書き込みと通信を止めて動かす")
    execute.add_argument("--cwd", default=".")
    execute.add_argument("--timeout", type=float, default=300)
    execute.add_argument("scratch")
    execute.add_argument("command", nargs=argparse.REMAINDER)
    execute.set_defaults(func=run)
    drop = commands.add_parser("clean", help="写しを消し、元の作業ツリーが変わっていないかを返す")
    drop.add_argument("scratch")
    drop.set_defaults(func=clean)
    args = parser.parse_args()
    try:
        return args.func(args)
    except Refused as error:
        print(f"scratch.py: {error}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
