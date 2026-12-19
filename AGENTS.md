# IPTVPilot 开发与发布指南

本仓库为 IPTVPilot 公开核心仓库，必须保持在无任何外部依赖或兄弟目录的情况下独立构建、运行与测试。

## 开发规范

- 新功能与缺陷修复均从最新 `main` 创建独立分支（如 `iteration/<名称>` 或 `fix/<名称>`），不直接在 `main` 提交。
- 所有提交、代码、注释、文档与测试夹具必须保持通用，严禁包含真实凭据、个人直播源地址、内网地址、原始媒体或未脱敏日志。
- 管理台前端采用单页外壳（`iptv_pilot/web/static/index.html` + `app.js`）搭配 `iptv_pilot/web/static/pages/` 下的独立 HTML 片段与脚本；新增或修改页面结构优先落在 `pages/` 中，修改前端脚本时同步更新 `index.html` 的静态资源版本号并保持 `tests/frontend/library.cjs` 通过。
- 提交前须通过本地单元测试、`ruff check .` 与 JS 语法检查，并通过 PR 跑满 GitHub Actions CI（`python`、`compose`、`deployment-tool-host`）。

## 发版与 Release Notes

- 合入 `main` 后按语义化正式版本标签发版（`vX.Y.Z`，如 `v0.1.0`，预发布按需使用 `vX.Y.Z-rc.N`），由 `.github/workflows/release.yml` 自动构建并发布全部镜像变体（`app`、`ai`、`live-normalizer`、`asr-intel`）与 GitHub Release。
- **每次发版必须在 `docs/releases/vX.Y.Z.md`（与 Git 标签同名）编写对应的公开 Release Notes**（简明列出本版新增功能、缺陷修复与升级注意事项），供 GitHub Release 工作流自动引用。
