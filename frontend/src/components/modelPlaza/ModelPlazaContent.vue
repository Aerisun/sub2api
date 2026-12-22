<template>
  <div class="mx-auto w-full max-w-[1600px] space-y-6">
    <!-- 页头(独立形态下展示标题;后台形态 AppHeader 已有页面标题) -->
    <div v-if="!embedded">
      <h1 class="text-2xl font-bold tracking-tight text-gray-900 dark:text-white sm:text-3xl">
        {{ t('modelPlaza.title') }}
      </h1>
    </div>

    <!-- 加载/错误/空 -->
    <div v-if="loading" class="flex min-h-[240px] items-center justify-center">
      <div
        class="h-8 w-8 animate-spin rounded-full border-2 border-primary-600/25 border-t-primary-600 dark:border-primary-400/25 dark:border-t-primary-400"
      ></div>
    </div>
    <div
      v-else-if="error"
      class="rounded-2xl border border-red-200 bg-red-50 px-5 py-8 text-center text-sm text-red-600 dark:border-red-500/30 dark:bg-red-500/10 dark:text-red-300"
    >
      {{ t('modelPlaza.loadFailed') }}
    </div>
    <template v-else>
      <div class="flex flex-col gap-4 lg:flex-row lg:items-center lg:justify-between">
        <div
          class="flex min-w-0 flex-wrap gap-2"
          role="group"
          :aria-label="t('modelPlaza.cards.brandFilter')"
        >
          <button
            type="button"
            class="brand-filter inline-flex h-10 items-center gap-2 rounded-lg border px-3 text-sm font-medium transition-colors focus-visible:outline-primary-500"
            :aria-pressed="selectedBrand === 'all'"
            @click="selectedBrand = 'all'"
          >
            {{ t('modelPlaza.filters.all') }}
          </button>
          <button
            v-for="brand in brands"
            :key="brand.provider"
            :style="{ '--model-accent-light': brand.color, '--model-accent-dark': brand.darkColor }"
            type="button"
            class="brand-filter inline-flex h-10 items-center gap-2 rounded-lg border px-3 text-sm font-medium transition-colors focus-visible:outline-primary-500"
            :aria-pressed="selectedBrand === brand.provider"
            @click="selectedBrand = brand.provider"
          >
            <span class="h-1.5 w-1.5 rounded-full bg-current" aria-hidden="true"></span>
            {{ brand.label }}
          </button>
        </div>
        <SearchInput
          v-model="searchQuery"
          :placeholder="t('modelPlaza.filters.searchPlaceholder')"
          class="plaza-search min-w-0 w-full lg:w-72 lg:flex-shrink-0"
        />
      </div>

      <!-- 模型卡片仅使用站点实际定价。 -->
      <PlazaGroupSection v-if="filteredGroup?.models.length" :group="filteredGroup" />
      <div
        v-else
        class="rounded-2xl border border-dashed border-gray-300 px-5 py-12 text-center text-sm text-gray-500 dark:border-dark-600 dark:text-dark-400"
      >
        {{ searchActive ? t('modelPlaza.noSearchResult') : t('modelPlaza.empty') }}
      </div>
    </template>
  </div>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import SearchInput from '@/components/common/SearchInput.vue'
import { modelBrand } from '@/utils/modelBrand'
import { isOtherModel, toolLabelKey } from '@/utils/modelCategory'
import PlazaGroupSection from './PlazaGroupSection.vue'
import { PUBLIC_PRICING_GROUP_ID, type ModelPlazaGroup, type ModelPlazaResponse } from '@/api/modelPlaza'

const props = defineProps<{
  response: ModelPlazaResponse | null
  loading: boolean
  error?: boolean
  /** 后台内嵌形态(AppLayout 内):隐藏页头。 */
  embedded?: boolean
}>()

const { t } = useI18n()

const selectedBrand = ref('all')
const searchQuery = ref('')

const searchActive = computed(
  () => searchQuery.value.trim() !== '' || selectedBrand.value !== 'all',
)

// 大一统 uses the same group ID as the public pricing page.
const customerGroup = computed(() => props.response?.groups.find((group) => group.id === PUBLIC_PRICING_GROUP_ID))

const brandOrder = ['openai', 'anthropic', 'gemini', 'deepseek', 'zhipu', 'kimi', 'qwen', 'nvidia', 'stepfun', 'minimax', 'other']
function plazaBrand(model: ModelPlazaGroup['models'][number]) {
  return isOtherModel(model) ? { ...modelBrand(''), provider:'other', label:t('modelPlaza.cards.otherModels') } : modelBrand(model.name)
}
const brands = computed(() => {
  const found = new Map<string, ReturnType<typeof modelBrand>>()
  for (const model of customerGroup.value?.models ?? []) {
    const brand = plazaBrand(model)
    if (brand.provider) found.set(brand.provider, brand)
  }
  return [...found.values()].sort(
    (a, b) => brandOrder.indexOf(a.provider) - brandOrder.indexOf(b.provider),
  )
})
watch(brands, (list) => {
  if (
    selectedBrand.value !== 'all' &&
    !list.some((brand) => brand.provider === selectedBrand.value)
  )
    selectedBrand.value = 'all'
})

const filteredGroup = computed(() => {
  const group = customerGroup.value
  if (!group) return null
  const query = searchQuery.value.trim().toLowerCase()
  const models = group.models
    .filter(
      (model) =>
        (selectedBrand.value === 'all' || plazaBrand(model).provider === selectedBrand.value) &&
        (!query || [model.name, model.display_name, model.upstream_model].some(name => name?.toLowerCase().includes(query)) ||
          (model.tool_name && t(`modelPlaza.cards.${toolLabelKey(model.tool_name)}`).toLowerCase().includes(query))),
    )
    .sort(
      (a, b) =>
        brandOrder.indexOf(plazaBrand(a).provider) -
          brandOrder.indexOf(plazaBrand(b).provider) || a.name.localeCompare(b.name),
    )
  return { ...group, models }
})
</script>

<style scoped>
.plaza-search :deep(input) { height: 40px; }

.brand-filter {
  --model-accent: var(--model-accent-light, #0f766e);
  color: var(--model-accent);
  background: color-mix(in srgb, var(--model-accent) 5%, #fff);
  border-color: color-mix(in srgb, var(--model-accent) 12%, #e5e7eb);
}
.dark .brand-filter {
  --model-accent: var(--model-accent-dark, #5eead4);
  background: color-mix(in srgb, var(--model-accent) 6%, #152232);
  border-color: color-mix(in srgb, var(--model-accent) 15%, #26384d);
}
.brand-filter:hover,
.brand-filter[aria-pressed='true'] {
  background: color-mix(in srgb, var(--model-accent) 15%, #fff);
  border-color: color-mix(in srgb, var(--model-accent) 50%, #e5e7eb);
}
.dark .brand-filter:hover,
.dark .brand-filter[aria-pressed='true'] {
  background: color-mix(in srgb, var(--model-accent) 18%, #152232);
  border-color: color-mix(in srgb, var(--model-accent) 55%, #26384d);
}

</style>
