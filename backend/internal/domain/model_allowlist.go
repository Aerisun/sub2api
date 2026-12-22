package domain

// GroupModelAllowlist 是分组级模型白名单：开启后既过滤模型列表类接口的返回内容，
// 也约束分组实际可调用的模型（网关准入在合成路由改写与调度之前完成）。
type GroupModelAllowlist struct {
	Enabled bool                            `json:"enabled"`
	Models  []string                        `json:"models,omitempty"`
	Details map[string]PublishedModelDetail `json:"model_details,omitempty"`
}

type PublishedModelDetail struct {
	DisplayName   string `json:"display_name,omitempty"`
	Kind          string `json:"kind,omitempty"`
	UpstreamModel string `json:"upstream_model,omitempty"`
	Dimensions    int    `json:"dimensions,omitempty"`
}
