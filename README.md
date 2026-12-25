# NotepadCP Plugin Registry

Public registry for NotepadCP's portable JSON manifest format (not Notepad++ DLLs).
The index and immutable version artifacts are served directly by GitHub over HTTPS.
Installing or executing any plugin requires a separate explicit user action in the editor.

## Submit a plugin or a new version

Publish the standalone JSON manifest as a release asset in your own GitHub repository.
Choose **Submit a plugin / 提交插件**, not **Blank issue**, in the GitHub
Issue chooser. Fill the typed fields (ID, plugin name, description, version,
license dropdown, SDK number, minimum/optional maximum editor version,
platform dropdown, source repository, release JSON URL, SHA-256, exact size,
and confirmations). For regular feedback or bugs, choose Blank issue;
those issues do not trigger the review workflow.

Example values: ID `example-sample`, name `Sample`, version `1.0.0`,
MIT, SDK 1, platform `all`, source repository
`https://github.com/example/sample`, artifact
`https://github.com/example/sample/releases/download/v1.0.0/example-sample.json`.
Use the actual hash and file size. The form produces structured Markdown,
which is parsed into one strict schema and a canonical approval digest.

IDs must be namespaced to your GitHub login (lowercase), and the GitHub Release
repository owner must be your login. Use a numeric stable x.y.z tag and filename
`<id>.json`. The manifest must match ID, name and version, be UTF-8 JSON, and fit
256 KiB. The SHA-256 and size are of the exact JSON file, not an enclosing ZIP.
Do not add an `official` field: the registry alone derives the verified-publisher
flag from the owner-controlled namespace. Third-party submissions cannot claim it.
Specify an allowed SPDX identifier; include the actual license and source in
your source repository and comply with all redistribution obligations. This
registry is reviewed, not an automatic endorsement of third-party authors.
Platforms: `all`, `windows-x86_64`, `windows-aarch64`, `macos-x86_64`,
`macos-aarch64`, `linux-x86_64`, `linux-aarch64`.

## Maintainer approval

The read-only **Validate plugin registry** issue run outputs a SHA-256 approval
digest bound to the issue number, submitter login and canonical metadata. Inspect
the source, license, artifact and capabilities. Only repository owner
`cpnotepad` can approve: comment exactly `/approve <digest>` under the issue.
The workflow checks the live comment, actor, open issue and exact digest; checks
the version, owner, source repository, bounded HTTPS download and bytes; then
mirrors the data-only JSON at `artifacts/<id>/<version>.json` and updates
`index.json` with a normal fast-forward commit. It does not run the plugin.
Changes require a new review. Duplicate ownership, downgrade, same-version
hash replacement, arbitrary URLs/paths, and stale approvals are rejected.
The API token never accompanies artifact requests.

To revoke an unsafe version, the owner can change its index status to
`revoked` through an ordinary reviewed commit. Keep the version and immutable
artifact; the client blocks install/update of revoked entries. Newer corrected
versions require a fresh review. Installed copies are not silently replaced or
executed; users can disable/uninstall. Do not remove history or reuse versions.

## 中文

第三方选择「提交插件」原生表单逐项输入；普通 Blank issue 用于正常反馈，不触发审核。插件表单元数据，维护者查看校验工作流输出的摘要并审核来源、许可证、
权限与实际文件后，评论 `/approve <摘要>`。只有仓库所有者能批准，审批绑定作者、Issue
编号和确切元数据；审核后自动镜像符合 SHA-256 的版本化 JSON，并提交官方索引。
市场只下载这个仓库内经审核的 JSON，不执行 DLL 或第三方打包脚本；安装、更新与执行都需用户主动确认。
