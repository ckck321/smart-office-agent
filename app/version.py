"""软件版本单一来源。

后续发版只改这里的 VERSION 一处：后端接口（/api/version、
/api/setup/status）、界面显示（侧栏底部/设置页「关于」/窗口标题，
经接口读取）、README 与使用说明（打包脚本生成/校验）、桌面壳
（packaging/launcher/version.go 与 versioninfo.json，由打包脚本
packaging/build_portable.py 从这里同步生成）都以此为准。
tests/test_theme_version.py 会校验各处与这里一致，改漏会报红。
"""

APP_NAME = "智能办公室 Agent"
VERSION = "1.6.1"
VERSION_LABEL = f"v{VERSION}"


def version_info(data_dir=None):
    """对外版本信息（接口返回与界面显示共用）。"""
    info = {"name": APP_NAME, "version": VERSION,
            "version_label": VERSION_LABEL}
    if data_dir is not None:
        info["data_dir"] = str(data_dir)
    return info
