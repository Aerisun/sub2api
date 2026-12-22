# 模型发布

在部署目录运行 `ops.model_release`。一次发布更新分组可用模型、价格、账号映射、路由、使用指南和渠道监控。模型广场、聊天和指南读取同一份线上分组配置。切回聊天或指南页面时会刷新模型列表。

把发布配置保存在 `deployment/private/recovery/`。`upstream_model` 填该账号当前可以调用的上游 ID。费率单位为美元每 token。

```json
{
  "retire": ["old-model", "provider/old-model"],
  "publish": [
    {
      "id": "new-model",
      "account_id": 66,
      "upstream_model": "provider/new-model",
      "pricing": {
        "billing_mode": "token",
        "input_price": 0.000001,
        "output_price": 0.000002
      },
      "metadata": {
        "display_name": "New Model",
        "input_modalities": ["text"]
      },
      "monitor_from": "old-model"
    }
  ]
}
```

`monitor_from` 可选，用来把被替换模型的探测改到新 ID。只下架时填写 `retire` 即可，旧用量和监控历史可以继续查询。

- 沿用公开 ID 更换渠道时，在 `publish` 中填写 `replace: true`。已有定价和密钥权限随公开 ID 保留，旧账号映射会移除。
- 更名时，在 `publish` 中填新 `id` 和 `rename_from`。发布会迁移各分组的定价、密钥模型权限和原有探测配置，并下架旧 ID。
- `endpoint` 默认 `any`。向量与重排应分别填 `embeddings` 和 `rerank`，对应的能力会同步到模型广场、指南和聊天选择器。`catalog` 可以指定 `display_name` 和向量默认 `dimensions`。
- 聊天、向量和重排默认使用 `deployment/site.json` 的监控来源。`monitor` 可覆盖 `source_id`、`interval_seconds` 和 `body_override`。向量与重排每小时做一次短输入探测，向量可以在 `body_override` 中指定较小的维度。图片与实时语音由对应渠道探测配置控制。

```bash
python3 -m ops.model_release deployment/private/recovery/release.json \
  --stage deployment/private/recovery/release-preview

python3 -m ops.model_release deployment/private/recovery/release.json \
  --stage deployment/private/recovery/release-applied --apply
```

命令默认对所有路由兼容的启用分组发布。`deployment/site.json` 保留分组例外，例如 VIP 对 Claude 系列的限制。密钥上的自选模型权限会继续生效。

发布目录保存变更前的记录、数据库更新与回滚 SQL、池配置和更新后的网页快照。优先在上游用短问答验证首字、完整流和用量，再按模型能力验证函数调用和识图。
