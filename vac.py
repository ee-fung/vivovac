#!/usr/bin/env python3
"""卸载 OriginOS 预装软件，并开关静默安装与智慧桌面。"""

import argparse
import csv
import shlex
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

TIMEOUT = 8
SILENT_INSTALL = "persist.sys.adb.install.debug"
HIBOARD = "hiboard_enabled"
FIELDS = ("package", "action", "removal", "reason")
# 收到短信时系统信息靠这个组件把默认短信应用换回去，apply 停用它，undo 恢复。
SMS_ROLE_GUARD = "com.android.mms/com.vivo.mms.smart.provider.MmsServiceProvider"


@dataclass(frozen=True)
class Row:
    package: str
    action: str
    removal: str
    reason: str


# 步骤 -> (adb shell 后面跟的 argv, 成功时打印的标签, 成功时 stdout 必含的字样)
STEPS = {
    "uninstall": (("pm", "uninstall", "--user", "0"), "已卸载", "Success"),
    "restore": (("pm", "install-existing", "--user", "0"), "已恢复", ""),
    "enable": (("pm", "enable", "--user", "0"), "已启用", ""),
    "absent": ((), "本来就没有", ""),
    "present": ((), "本来就在", ""),
}


def adb(*argv):
    """运行一条 adb 命令。超时算作失败的命令，不抛异常。"""
    try:
        return subprocess.run(
            ["adb", *argv], text=True, capture_output=True, timeout=TIMEOUT
        )
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess(argv, 124, "", "")


def shell(command):
    return adb("shell", command)


def load_rows():
    path = Path(__file__).resolve().parent / "bloatware.tsv"
    with path.open(encoding="utf-8", newline="") as source:
        reader = csv.DictReader(source, delimiter="\t")
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise RuntimeError("bloatware.tsv 的表头不是 package/action/removal/reason。")
        rows = [Row(*(record[field] for field in FIELDS)) for record in reader]
    if {row.action for row in rows} != {"uninstall"}:
        raise RuntimeError("bloatware.tsv 里有不认识的 action，只支持 uninstall。")
    return rows


def require_device():
    if adb("get-state").stdout.strip() != "device":
        raise RuntimeError("没有连上设备，请插好手机并确认 USB 调试已授权。")


def packages(*flags):
    result = shell(" ".join(("pm", "list", "packages", *flags)))
    if result.returncode != 0:
        raise RuntimeError("读不到软件包列表，请确认 root 可用。")
    prefix = "package:"
    return frozenset(
        line[len(prefix) :] for line in result.stdout.splitlines() if line.startswith(prefix)
    )


def silent_install(value):
    shell("su -c " + shlex.quote(f"setprop {SILENT_INSTALL} {value}"))
    actual = shell(f"getprop {SILENT_INSTALL}").stdout.strip()
    if actual != value:
        raise RuntimeError(f"静默安装开关没生效，读回来是 {actual or '空'}，已中止。")


def hiboard(value):
    shell(f"settings put system {HIBOARD} {value}")
    actual = shell(f"settings get system {HIBOARD}").stdout.strip()
    if actual != value:
        raise RuntimeError(f"智慧桌面开关没生效，读回来是 {actual or '空'}，已中止。")


def uninstall_gate():
    broadcast = shell(
        "am broadcast -a vivo.intent.action.ADB_UN_INSTALL_VERIFY_SUC -p android"
    )
    if broadcast.returncode != 0:
        raise RuntimeError("卸载验证广播失败，已中止，未改动任何软件包。")
    verified = shell("getprop persist.sys.uninstall.verified").stdout.strip()
    if verified != "1":
        raise RuntimeError("卸载验证没通过，已中止，未改动任何软件包。")


def mutate(command, marker):
    """执行一条 pm 命令，失败后以 root 重试。"""
    for remote in (command, "su -c " + shlex.quote(command)):
        result = shell(remote)
        if result.returncode == 0 and marker in result.stdout:
            return True
    return False


def execute(row, step):
    """对一行执行它计划里的步骤。返回是否成功。"""
    argv, _, marker = STEPS[step]
    return not argv or mutate(" ".join(argv + (row.package,)), marker)


def apply(rows):
    require_device()
    silent_install("1")
    uninstall_gate()
    hiboard("0")
    installed = packages()
    plan = [(row, "uninstall" if row.package in installed else "absent") for row in rows]
    for row, step in plan:
        execute(row, step)
    mutate(f"pm disable --user 0 {SMS_ROLE_GUARD}", "new state: disabled")
    after = packages()
    return [
        (row, "失败" if row.package in after else STEPS[step][1]) for row, step in plan
    ]


def undo(rows):
    require_device()
    silent_install("0")
    hiboard("1")
    installed = packages()
    disabled = packages("-d")
    known = packages("-u")
    outcomes = []
    for row in rows:
        if row.package not in known:
            step = "absent"
        elif row.package not in installed:
            step = "restore"
        elif row.package in disabled:
            step = "enable"
        else:
            step = "present"
        outcomes.append((row, STEPS[step][1] if execute(row, step) else "失败"))
    mutate(f"pm enable --user 0 {SMS_ROLE_GUARD}", "new state: enabled")
    return outcomes


def report(outcomes):
    counts = Counter(label for _, label in outcomes)
    labels = [label for _, label, _ in STEPS.values() if counts[label]]
    parts = [f"{label} {counts[label]} 个" for label in labels]
    print("汇总：" + "，".join(parts + [f"失败 {counts['失败']} 个"]))
    return 1 if counts["失败"] else 0


def main():
    parser = argparse.ArgumentParser(description="卸载 OriginOS 预装软件，并开关静默安装与智慧桌面。")
    parser.add_argument("command", choices=("apply", "undo"), help="apply 清理，undo 还原")
    args = parser.parse_args()
    try:
        rows = load_rows()
        outcomes = apply(rows) if args.command == "apply" else undo(rows)
    except FileNotFoundError as error:
        print(f"找不到 {error.filename}。", file=sys.stderr)
        return 1
    except OSError as error:
        print(f"无法运行 adb：{error.strerror or error}", file=sys.stderr)
        return 1
    except RuntimeError as error:
        print(error, file=sys.stderr)
        return 1
    except Exception as error:
        print(f"出错了：{error}", file=sys.stderr)
        return 1
    return report(outcomes)


if __name__ == "__main__":
    sys.exit(main())
