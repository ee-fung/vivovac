# VivoVac

一键卸载OriginOS 260+款预装软件，并实现静默安装。

## 用法

```bash
./vac.py apply
./vac.py undo
```

点击[这里](PACKAGES.md)查看移除的软件包。

静默安装需要支持Shizuku的安装器。

## 开发

克隆仓库后运行`git config core.hooksPath .githooks`，否则提交前的检查不会执行。

## 许可

MIT，见[LICENSE](LICENSE)。
