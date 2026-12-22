import { test } from "node:test";
import assert from "node:assert/strict";
import catalog from "../../frontend/src/config/aerisunModels.json" with { type: "json" };
import { providerIcons } from "./provider-icons.ts";
import {
  modelProfile,
  reasoningParams,
  validEffort,
  chatParams,
} from "./model-settings.ts";
test("every catalog model has a local provider logo, independent of reasoning support", () => {
  for (const model of [...Object.keys(catalog), "gpt-realtime-2.1-mini", "nvidia/nemotron-3-ultra"]) {
    const { color } = modelProfile(model);
    assert.ok(providerIcons[color]?.paths[0]?.startsWith("M"), model);
  }
  for (const model of ["gemini-4-carbon", "google/Gemini-4-Neon", "gemini-4-neon-cc-format"]) {
    assert.equal(modelProfile(model).brand, "Gemini");
    assert.equal(modelProfile(model).color, "gemini");
    assert.deepEqual(chatParams(model, "high"), {});
  }
  assert.equal(modelProfile("poolside/laguna-xs-2.1").color, "poolside");
  assert.equal(modelProfile("minimax-m3.1-flash").color, "minimax");
  assert.equal(modelProfile("future-tier").color, "other");
});
test("Lightning defaults to a direct answer and respects a saved thinking tier", () => {
  assert.deepEqual(chatParams("nemotron-3.5-lightning"), {reasoning_effort:"none", thinking:{type:"disabled"}});
  assert.deepEqual(chatParams("nemotron-3.5-lightning", "high"), {reasoning_effort:"high", thinking:{type:"enabled"}});
  assert.equal(validEffort("nemotron-3-ultra"), "low");
});
test("Fast is a separate opt-in field and never changes effort or another provider", () => {
  assert.deepEqual(chatParams("gpt-6.1-sol", "max"), {reasoning_effort:"max"});
  assert.deepEqual(chatParams("gpt-6.1-sol", "max", true), {reasoning_effort:"max",service_tier:"fast"});
  assert.deepEqual(chatParams("gpt-6-sol", "none", true), {reasoning_effort:"none",service_tier:"fast"});
  assert.deepEqual(chatParams("kimi-k3", "max", true), {reasoning_effort:"max"});
});
test("GPT-6.2 uses the selected Ultrafast tier with its own reasoning effort", () => {
  for (const model of ["gpt-6.2-sol", "gpt-6.2-astra"]) {
    assert.deepEqual(chatParams(model, undefined, "ultrafast"), {reasoning_effort:"low",service_tier:"ultrafast"});
    assert.deepEqual(chatParams(model, "max", "fast"), {reasoning_effort:"max",service_tier:"fast"});
  }
  assert.deepEqual(chatParams("gpt-6.1-sol", "low", "ultrafast"), {reasoning_effort:"low"});
  assert.deepEqual(chatParams("gpt-6.3-astra", "high", "ultrafast"), {reasoning_effort:"high"});
  assert.deepEqual(chatParams("gpt-6.3-astra", "max", "fast"), {reasoning_effort:"max",service_tier:"fast"});
});
test("Codex chat preserves every supported effort and refuses unsupported Off", () => {
  for (const model of ["gpt-6.3-astra", "gpt-6.1-terra", "gpt-6.1-sol", "gpt-6-astra", "gpt-6-sol", "gpt-6-luna", "gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"]) {
    assert.equal(validEffort(model, undefined), "low");
    assert.equal(modelProfile(model).brand, "OpenAI");
    for (const effort of ["low", "medium", "high", "xhigh", "max"]) {
      assert.deepEqual(reasoningParams(model, effort), {reasoning_effort: effort});
    }
    const alwaysThinking = ["gpt-6.3-astra", "gpt-6.1-sol", "gpt-6-astra"].includes(model);
    assert.equal(modelProfile(model).efforts.includes("none"), !alwaysThinking);
    assert.deepEqual(reasoningParams(model, "none"), {reasoning_effort: alwaysThinking ? "low" : "none"});
  }
});
test("Gemini web uses standard or extended thinking without forcing low to extended", () => {
  for (const model of ["gemini-web-flash-lite", "gemini-web-flash", "gemini-web-pro", "gemini-web-argon"]) {
    assert.equal(modelProfile(model).brand, "Gemini");
    assert.deepEqual(modelProfile(model).efforts, ["low", "high"]);
    assert.equal(validEffort(model, "none"), "low");
    assert.deepEqual(reasoningParams(model, "low"), {reasoning_effort:"low"});
    assert.deepEqual(reasoningParams(model, "high"), {reasoning_effort:"high"});
  }
});
test("current models expose their native tiers rather than gateway aliases", () => {
  assert.deepEqual(modelProfile("qwen3.8-max").efforts, [
    "none",
    "low",
    "medium",
    "xhigh",
  ]);
  assert.deepEqual(modelProfile("qwen3.8-flash").efforts, [
    "none",
    "low",
    "medium",
    "xhigh",
  ]);
  assert.deepEqual(modelProfile("kimi-k3").efforts, [
    "low",
    "high",
    "max",
  ]);
  assert.deepEqual(modelProfile("deepseek-v4.1-flash").efforts, [
    "none",
    "low",
    "high",
    "max",
  ]);
});
test("always-thinking models never receive a disable switch", () => {
  assert.equal(validEffort("kimi-k3", "none"), "low");
});
test("Claude models share their picker group and keep their reasoning controls", () => {
  for (const model of [
    "claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5",
    "claude-sonnet-5-5", "claude-sonnet-4-6",
  ]) {
    const { brand, color } = modelProfile(model);
    assert.equal(brand, "Claude");
    assert.equal(color, "claude");
  }
  for (const model of [
    "claude-fable-5-2", "claude-haiku-5-5", "claude-opus-5-5", "claude-sonnet-5-5",
  ]) {
    assert.deepEqual(reasoningParams(model, "high"), {});
  }
  assert.deepEqual(reasoningParams("claude-sonnet-4-6", "high"), {
    reasoning_effort: "high",
    thinking: { type: "adaptive" },
  });
});
test("off and on reach the correct provider controls", () => {
  assert.deepEqual(reasoningParams("qwen3.8-max", "none"), {
    reasoning_effort: "none",
    enable_thinking: false,
  });
  assert.deepEqual(reasoningParams("qwen3.8-max", "medium"), {
    reasoning_effort: "medium",
    enable_thinking: true,
  });
  assert.deepEqual(reasoningParams("deepseek-v4.1-flash", "high"), {
    reasoning_effort: "high",
    thinking: { type: "enabled" },
  });
});
test("switching models cannot carry an unsupported effort into requests", () => {
  assert.deepEqual(reasoningParams("qwen3.8-max", "max"), {reasoning_effort:"xhigh",enable_thinking:true});
  assert.deepEqual(reasoningParams("unknown-model", "high"), {});
  assert.deepEqual(reasoningParams("qwen3.8-max", "default"), {reasoning_effort:"low",enable_thinking:true});
  assert.deepEqual(chatParams("qwen3.8-flash", "xhigh"), {reasoning_effort:"xhigh",enable_thinking:true});
});

test('new NVIDIA routes expose only verified controls', () => {
 assert.deepEqual(modelProfile('nemotron-3.5-lightning-30b-a3b').efforts, ['none','low','medium','high','xhigh','max']);
 assert.deepEqual(modelProfile('step-5-preview').efforts, []);
 assert.deepEqual(reasoningParams('step-5-preview','high'), {});
 assert.deepEqual(reasoningParams('nemotron-3.5-lightning-30b-a3b','high'), {reasoning_effort:'high',thinking:{type:'enabled'}});
});

test('legacy defaults resolve to the exact tier displayed and sent', () => {
 for (const [model, tier] of [['qwen3.8-flash','low'], ['kimi-k3','low'], ['deepseek-v4.1-flash','low']]) {
  assert.equal(validEffort(model, 'default'), tier);
  assert.equal(reasoningParams(model, 'default').reasoning_effort, tier);
  assert.ok(!modelProfile(model).efforts.includes('default'));
 }
 assert.equal(validEffort('qwen3.8-flash', 'medium'), 'medium');
});

test("retired GLM models expose no controls", () => {
 for (const model of ["glm-5.2", "glm-5.3"]) {
  assert.deepEqual(modelProfile(model).efforts, []);
  assert.deepEqual(reasoningParams(model, "high"), {});
 }
});

test("GLM 5.3 Flash uses the GLM brand without adding reasoning controls", () => {
  for (const model of ["glm-5.3-flash", "z-ai/glm-5.3-flash"]) {
    const profile = modelProfile(model);
    assert.equal(profile.brand, "GLM");
    assert.equal(profile.color, "glm");
    assert.deepEqual(profile.efforts, []);
    assert.deepEqual(reasoningParams(model, "high"), {});
  }
});
