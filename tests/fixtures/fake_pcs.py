#!python
"""ScriptMaker installs this as a native, cross-platform mock client launcher."""

import os
import shutil
import sys
import time
from pathlib import Path

args = sys.argv[1:]
command = args[0]
remote = Path(os.environ["FAKE_PCS_REMOTE"])
scenario = os.environ.get("FAKE_PCS_SCENARIO", "")
login_marker = Path(os.environ["BAIDUPCS_GO_CONFIG_DIR"]) / ".fake-login"


def target(path):
    return remote / path.lstrip("/")


def main():
    if command == "--version":
        print("BaiduPCS-Go version v4.0.2")
    elif command == "upload" and args[1] == "--help":
        print("  --norapid    \n  -p value\n  -l value\n  --retry value\n  --policy value")
    elif command == "login" and args[1] == "--help":
        print("  --cookies value")
    elif command == "login" and args[1].startswith("--cookies="):
        login_marker.touch()
        print("百度帐号登录成功: mock")
    elif command == "who":
        if scenario == "login_required" and not login_marker.exists():
            print("当前帐号 uid: 0, 用户名: mock")
            return 0
        print("当前帐号 uid: 42, 用户名: mock")
    elif command == "quota":
        if scenario == "zero_quota":
            print("用户名: mock, 总空间: 0B, 已用空间: 0B, 比率: NaN%")
        else:
            print("用户名: mock, 总空间: 2TB, 已用空间: 0B, 比率: 0.0%")
    elif command == "ls":
        if scenario == "unauthorized":
            print("获取目录下的文件列表: 代码: -6, 消息: 请重新登录")
        else:
            print_listing(args[1])
    elif command == "mkdir":
        folder = target(args[1])
        try:
            folder.mkdir()
        except FileExistsError:
            print("创建目录失败, 代码: 31061")
        else:
            print("创建目录成功:", args[1])
    elif command == "meta":
        if target(args[1]).is_dir():
            print(f"  类型    目录\n  目录路径    {args[1]}")
        elif target(args[1]).is_file():
            print(f"  类型    文件\n  文件路径    {args[1]}")
        else:
            print("遇到错误, 代码: 31066")
    elif command == "upload":
        return upload()
    else:
        return 2
    return 0


def print_listing(path):
    folder = target(path)
    if not folder.is_dir():
        print("获取目录下的文件列表: 代码: -9")
        return
    print(f"当前目录: {path}\n----")
    print("  #      文件大小        修改日期       文件(目录)")
    entries = sorted(p for p in folder.iterdir() if p.name != ".mock-retry")
    count = 0
    for index, entry in enumerate(entries):
        if entry.is_dir():
            count += 1
            size, name = "-", entry.name + "/"
        else:
            size, name = f"{entry.stat().st_size}B", entry.name
        print(f"  {index:>3}   {size:>7}   2026-12-10 01:02:03   {name}   ")
    print(f"    总: 0B  文件总数: {len(entries) - count}, 目录总数: {count}")
    print("----")


def upload():
    assert args[1:10] == ["-p", "2", "-l", "4", "--retry", "0", "--policy", "skip", "--norapid"]
    destination = args[-1]
    if scenario == "slow":
        time.sleep(2)
    if scenario == "queued":
        print("加入上传队列: example")
        return 0
    if scenario == "expired":
        print("上传失败, 代码: -6, TEST_PRIVATE_DIAGNOSTIC")
        return 0
    marker = remote / ".mock-retry"
    for index, argument in enumerate(args[10:-1]):
        local = Path(argument)
        if index == 1 and scenario == "flaky" and not marker.exists():
            marker.touch()
            print("获取目录列表失败, 代码: -9")
            return 1
        remote_path = destination.rstrip("/") + "/" + local.name
        if target(remote_path).exists():
            print(f"目标文件, {remote_path}, 已存在, 跳过...")
            continue
        if local.stat().st_size == 0:
            print("未检测到上传的文件")
            return 1
        shutil.copyfile(local, target(remote_path))
        print(f"[{index + 1}] 上传文件成功, 保存到网盘路径: {remote_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
