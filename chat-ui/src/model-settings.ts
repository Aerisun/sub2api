import type { ProviderIconKey } from "./provider-icons";

export type Effort =
  | "default"
  | "auto"
  | "none"
  | "low"
  | "medium"
  | "high"
  | "xhigh"
  | "max";
export type ChatServiceTier = "fast" | "ultrafast";

export type ModelProfile = {
  brand: string;
  color: ProviderIconKey | "other";
  efforts: Effort[];
  alwaysThinking: boolean;
  note?: string;
  family: "codex" | "claude" | "gemini" | "qwen" | "kimi" | "deepseek" | "nemotron" | "gemini-web" | "unknown";
};
export const effortDetails: Record<
  Effort,
  { label: string; description: string }
> = {
  default: { label: "", description: "" },
  auto: { label: "自动", description: "由模型分配思考预算" },
  none: { label: "关闭思考", description: "直接回答，不生成思考过程" },
  low: { label: "低", description: "更快响应，适合简单问答" },
  medium: { label: "中", description: "平衡响应速度与思考深度" },
  high: { label: "高", description: "深入分析，适合复杂问题" },
  xhigh: { label: "超高", description: "充分推理，适合代码与难题" },
  max: { label: "最大", description: "最深入推理，耗时可能增加" },
};
// Brand recognition is deliberately independent of supported reasoning controls.
// New versions inherit the logo without sending unverified API parameters.
const providers: [string, string, ProviderIconKey][] = [
  ["gpt-", "OpenAI", "openai"],
  ["claude-", "Claude", "claude"],
  ["gemini-", "Gemini", "gemini"],
  ["glm-", "GLM", "glm"],
  ["deepseek-", "DeepSeek", "deepseek"],
  ["qwen", "Qwen", "qwen"],
  ["kimi-", "Kimi", "kimi"],
  ["nemotron-", "NVIDIA", "nvidia"],
  ["step-", "StepFun", "step"],
  ["minimax-", "MiniMax", "minimax"],
  ["laguna-", "Poolside", "poolside"],
];

export function modelProfile(model: string = ""): ModelProfile {
  const name = model.trim().toLowerCase().split("/").at(-1) || "";
  const provider = providers.find(([prefix]) => name.startsWith(prefix));
  return {
    brand: provider?.[1] ?? "其他模型",
    color: provider?.[2] ?? "other",
    ...modelControls(name),
  };
}

// Native provider tiers, rather than every alias accepted by the gateway.
// Sources and the gateway's provider-specific mappings are recorded in README.
function modelControls(name: string): Omit<ModelProfile, "brand" | "color"> {
  if (name.startsWith("claude-")) {
    const supportsEffort = /^claude-(?:sonnet-4-6|opus-4-6-thinking)$/.test(name);
    const alwaysThinking = name === "claude-opus-4-6-thinking";
    return {
      family: supportsEffort ? "claude" : "unknown",
      efforts: supportsEffort
        ? [...(alwaysThinking ? [] : ["none" as Effort]), "low", "medium", "high", "xhigh", "max", "auto"]
        : [],
      alwaysThinking,
    };
  }
  if (name === "gemini-3.8-flash")
    return {
      family: "gemini",
      efforts: ["low", "medium", "high", "auto"],
      alwaysThinking: true,
    };
  if (/^gpt-(6(?:\.1)?-(?:astra|sol|luna)|6\.2-(?:astra|sol)|6\.3-astra|6\.1-terra|5\.6-(?:sol|terra|luna))(?:-|$)/.test(name)) {
    const alwaysThinking = /^gpt-(6-astra|6\.1-sol|6\.2-(?:astra|sol)|6\.3-astra)(?:-|$)/.test(name);
    return {
      family: "codex",
      efforts: [...(alwaysThinking ? [] : ["none" as Effort]), "low", "medium", "high", "xhigh", "max"],
      alwaysThinking,
      note: "显示模型返回的思考摘要；较高强度可能耗时更长。",
    };
  }
  if (/^gemini-web-(flash-lite|flash|pro|argon)$/.test(name))
    return {
      efforts: ["low", "high"],
      alwaysThinking: true,
      family: "gemini-web",
      note: "标准思考更快；扩展思考适合复杂问题。",
    };
  if (/^qwen3\.8-(flash|max)(?:-|$)/.test(name))
    return {
      efforts: ["none", "low", "medium", "xhigh"],
      alwaysThinking: false,
      family: "qwen",
    };
  if (/^kimi-k3(?:-|$)/.test(name))
    return {
      efforts: ["low", "high", "max"],
      alwaysThinking: true,
      family: "kimi",
    };
  if (/^deepseek-v4\.1-flash(?:-|$)/.test(name))
    return {
      efforts: ["none", "low", "high", "max"],
      alwaysThinking: false,
      family: "deepseek",
    };
  if (name === "nemotron-3.5-super-vl") return {
    efforts: ["none", "low", "high"],
    alwaysThinking: false, family: "nemotron",
  };
  if (/^nemotron-3/.test(name)) return {
    efforts: ["none", "low", "medium", "high", "xhigh", "max"],
    alwaysThinking: false, family: "nemotron",
    note: "通过思考预算调节深度，较高档位可能耗时更长。",
  };
  if (/^step-5(?:-|$)/.test(name)) return {
    efforts: [],
    alwaysThinking: true, family: "unknown",
    note: "此模型始终思考，当前渠道未开放强度调节。",
  };
  return {
    efforts: [],
    alwaysThinking: false,
    family: "unknown",
  };
}
export function validEffort(model: string, value: string | undefined): Effort {
  const profile = modelProfile(model);
  if (profile.efforts.includes(value as Effort)) return value as Effort;
  if (profile.family === "gemini" && (value === "xhigh" || value === "max")) return "high";
  if (profile.family === "qwen" && value === "max") return "xhigh";
  // Resolve legacy/default selections to an explicit supported tier. The UI
  // displays this same value and the request always sends it.
  const initial: Partial<Record<ModelProfile["family"], Effort>> = {
    codex: "low", claude: "low", gemini: "low",
    qwen: "low", kimi: "low",
    deepseek: "low", nemotron: "low", "gemini-web": "low",
  };
  const name = model.toLowerCase().split("/").at(-1);
  if (name === "nemotron-3.5-lightning" || name === "nemotron-3.5-lightning-30b-a3b" ||
      name === "nemotron-3.5-super-vl") return "none";
  return initial[profile.family] || "default";
}
export function reasoningParams(
  model: string,
  value: string | undefined,
): Record<string, unknown> {
  const effort = validEffort(model, value);
  if (effort === "default") return {};
  const profile = modelProfile(model);
  if (profile.family === "claude")
    return { reasoning_effort: effort, thinking: { type: effort === "none" ? "disabled" : "adaptive" } };
  if (profile.family === "qwen")
    return { reasoning_effort: effort, enable_thinking: effort !== "none" };
  if (profile.family === "codex" || profile.family === "kimi" || profile.family === "gemini" || profile.family === "gemini-web")
    return { reasoning_effort: effort };
  return {
    reasoning_effort: effort,
    thinking: { type: effort === "none" ? "disabled" : "enabled" },
  };
}

export function supportsUltrafast(model: string): boolean {
  const name = model.toLowerCase().split("/").at(-1);
  return name === "gpt-6.2-sol" || name === "gpt-6.2-astra";
}

export function chatParams(model: string, effort: string | undefined, tier?: ChatServiceTier | boolean): Record<string, unknown> {
  const serviceTier = tier === true ? "fast" : tier;
  const eligible = serviceTier === "ultrafast" ? supportsUltrafast(model)
    : serviceTier === "fast" && modelProfile(model).family === "codex";
  return {
    ...reasoningParams(model, effort),
    ...(eligible ? { service_tier: serviceTier } : {}),
  };
}
