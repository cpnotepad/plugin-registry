# NotepadCP Plugin Registry

Reviewed public registry of portable NotepadCP JSON manifests, not Notepad++
DLLs. The editor verifies the artifact SHA-256, requires explicit installation
or update approval and never runs a plugin automatically.

## Submit or update a plugin

Choose [**Submit a plugin / 提交插件**](https://github.com/cpnotepad/plugin-registry/issues/new/choose).
Only your public GitHub repository URL is required. Optionally enter a
specific stable release tag or JSON filename if necessary. Blank issue is
for ordinary feedback and does not trigger plugin review.

The bot resolves the latest published non-draft, non-prerelease version when
the tag is omitted (stable tags such as `v1.0.0` or `1.0.0`). It reads the
portable manifest ID, name, version, capabilities and Wasm indicator; checks
repository ownership, exact tag commit, release/asset IDs, recognized SPDX
license at the tagged source, byte length and actual SHA-256. If exactly one
valid plugin JSON exists, the bot finds it automatically. For a release with
several valid plugin JSON files, specify its filename. The plugin ID must
start with your lowercase GitHub login plus a hyphen; old reserved built-in
IDs cannot be taken over. JSON manifests are capped at 256 KiB.

### Compatibility metadata (publish once, not in the issue form)

Place this small companion metadata file in your plugin release as
`<plugin-id>.marketplace.json`, or commit `notepadcp-marketplace.json` at the
root of the tagged source. It is separate from the actual plugin manifest, so
existing single-file manifests do not need a format change.

```json
{
  "schema": 1,
  "id": "example-text-tools",
  "sdk": 1,
  "min_app": "0.3.6",
  "max_app_exclusive": null,
  "platforms": ["all"]
}
```

Set compatibility based on the editor versions and platforms you actually
support; the SDK number/minimum version/platforms cannot be guessed from a
repository name. Use `max_app_exclusive` only if there is an upper bound.
Platforms: `all` (alone), `windows-x86_64`, `windows-aarch64`,
`macos-x86_64`, `macos-aarch64`, `linux-x86_64`, `linux-aarch64`.
Optional `description` overrides the public repository description; optional
`license` must match the recognized tagged source license. If metadata or
license is missing, the bot comments with what needs to be supplied instead of
inventing compatibility. No `official` field is accepted from a contributor.

## Maintainer approval

On opening/editing a plugin submission, GitHub Actions creates or edits a
single official bot review comment. It lists the exact concrete release and
artifact pins, compatibility, license and SHA-256. The digest binds the issue
body/number, author ID, publication/source IDs, hash, metadata and review run
generation. Inspect the actual source, license and redistribution obligations;
only the registry's owner (`cpnotepad`) approves by commenting the exact
command issued by the bot:

```text
/approve <64 lowercase hex digest>
```

The approval workflow checks the live issue, the approving owner account,
live comment and latest official Bot report (not submitter text); repeats
all public release/file validation, compares the exact digest, mirrors the
reviewed JSON, matching license notice and auditable pinned provenance, then
fast-forward commits the index and immutable version files. It rechecks before
pushing and verifies the remote commit before replying with its link and
closing the submission. If an edit, transfer, privacy change, release change,
hash mismatch or ambiguity is observed, the previous approval is invalid;
review the new comment. Retrying the same successful action is idempotent.
Actions never execute third-party code, download archives or use arbitrary
URL destinations. API credentials are used only for GitHub's API, never release
downloads. Only the owner-controlled workflow can write the catalog.

## SDK 1 compatibility and safety review

Existing SDK 1 themes, syntax and ordinary command manifests remain supported.
For capabilities introduced in NotepadCP 0.3.6, declare minimum app version
**0.3.6** or later. The registry structurally checks bounded event categories,
host-owned panels and typed controls, settings, command input/output and exact
permissions, including the prohibited combinations of file or clipboard I/O
and document/context/setting/panel-state capabilities. Unknown fields, actions
and native-tool impersonation fail review. Native tools are restricted to
explicitly pinned host-reviewed bytes, not a publisher's claimed status.
The registry never executes guest code or compiles contributed regex; the
editor still applies full manifest/ABI validation and relevant user approvals.

## First-party releases

The registry owner may explicitly publish a first-party plugin from a separate
public repository owned by the same verified account, using the exact stable
tag and JSON filename, with a maintainer-authenticated GitHub API session.
Run the following command locally (not from a third-party Issue or workflow):

```sh
python3 scripts/registry.py owner-release --repo https://github.com/cpnotepad/plugin-json-tools --tag v1.0.0 --asset cpnotepad-json-tools.json
```

This path checks the authenticated owner account ID and registry write
permission, resolves/rechecks the same public source, manifest, license and
metadata as submissions, records a distinct owner-release provenance receipt
without pretending an Issue exists, and prepares a normal checked registry
commit. Review and push the prepared changes as the registry owner. Third-party
plugins must still use the normal bot submission and digest approval flow.
A first-party publish does not infer compatibility from the owner; declared
SDK and actual supported editor capabilities still apply.

To revoke an unsafe version, change its status to `revoked` in a reviewed
maintainer commit; retain the immutable artifact, license and provenance.
A corrected higher version needs a fresh approval. Client install/update of
revoked versions is blocked; installed copies can be disabled/uninstalled.
Same-version replacements, ownership changes and downgrades are rejected.

## 中文

普通问题选 **Blank issue**。提交插件只需填写自己公开的 GitHub 仓库链接，版本标签及 JSON 文件名
均可不填。Bot 自动读取正式 Release、实际插件清单、标签提交与资产 ID、许可证、SHA-256、SDK 和
兼容信息；若存在多个有效 JSON 或缺少必要兼容元数据，Bot 会在同一条评论指出如何修正。
开发者一次性随 Release 附上小型 marketplace 元数据文件即可，后续不必重复填表。

维护者审核 Bot 的卡片后评论精确的 `/approve <摘要>`。只有仓库所有者能批准；审批时重查所有来源及
哈希，确认一致后自动合并索引/插件/许可证/来源凭据，回复提交链接并关闭 Issue。
已编辑、转移所有权、变成私有或发布内容变化的旧审批不会通过。第三方不能自行设置认证标志。
