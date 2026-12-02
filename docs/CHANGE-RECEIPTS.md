# 旧衣捐赠点时段推荐变更回执

`sample_data/request.json` 是完整查询实例。`sample_data/field_catalog.json` 包含初始目录和演练变更。选择任一已记录的行更正，会在后续回执里看到该行的新版本。

运维需要对比 `textile_intake` 数据时，先查看 `release`、`live_release` 和记录的 `row_version`，再检查观察证据的 `rules_revision`。目录回滚可以恢复正常旧索引，永久撤回保持生效。

## 续单改查

居民拿旧回执来改查时，在请求里加入 `previous`（旧回执的 `request_id`），系统不重发首单结论，而在回执中给出 `continuation` 投递建议：继续去原站（`continue-to-origin`）还是换站（`switch-to-alternate`）。原站不收改查新加的类别时，续单不再派往原站；替代站只有在上界估计仍更早时才改道。借用他人回执会被整单退回（403），同一回执最多一份续单生效（第二份 409）。详见 [接口与数据](SPEC.md)。
