<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
          登记{{ meta.entity }}
        </button>
        <button class="btn" data-testid="export" type="button" @click="exportRows">
          导出{{ meta.name }}清单
        </button>
      </div>
    </header>

    <div class="stat-row">
      <article v-for="item in stats" :key="item.label" class="stat-card">
        <span class="stat-label">{{ item.label }}</span>
        <strong class="stat-value">{{ item.value }}</strong>
      </article>
    </div>

    <p class="status-legend">
      <span v-for="item in statusSummary" :key="item.status" class="legend-item">
        {{ item.status }}：{{ item.count }}
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <label class="filter-item">
        <span>办理人</span>
        <input v-model="actor" data-testid="actor-input" placeholder="填写姓名，写入处理回执" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td class="row-actions">
            <button
              v-for="action in availableActions(row)"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="openAction(action, row)"
            >
              {{ action }}
            </button>
            <em v-if="!availableActions(row).length" class="muted-hint">该记录当前无待办动作</em>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            {{ emptyText }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <p v-if="meta.createHint" class="form-hint">{{ meta.createHint }}</p>
        <label v-for="field in meta.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="pendingAction" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction.action }}</h3>
        <p class="form-hint">
          记录 {{ pendingAction.row['抽检编号'] ?? pendingAction.row['回执编号'] ?? pendingAction.row['待办编号'] ?? pendingAction.row.id }}
          · 当前状态 {{ pendingAction.row.status }}
        </p>
        <label v-for="field in pendingFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="actionValues[field]" :data-testid="`action-field-${field}`" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="pendingAction = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认办理' }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="successMessage" class="success-text" data-testid="action-result">{{ successMessage }}</span>
      <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  moduleMeta,
  runAction as applyAction,
} from '@/api/backend-service'
import type { EntryRow } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const pendingAction = ref<{ action: string; row: EntryRow } | null>(null)
const actionValues = ref<Record<string, string>>({})
const acting = ref(false)
const successMessage = ref('')
const actor = ref('')
const pendingFields = computed(() =>
  pendingAction.value ? (meta.actionFields?.[pendingAction.value.action] ?? []) : [],
)
const stats = computed(() => [
  { label: meta.metrics[0], value: total.value },
  { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
  {
    label: meta.metrics[2],
    value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
  },
])
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)
const emptyText = computed(() => {
  if (errorMessage.value) return `读取失败：${errorMessage.value}`
  return meta.emptyHint ?? `暂无${meta.name}数据，可先登记${meta.entity}`
})

/** 按记录状态收窄动作，避免对已取样/已闭环的记录再派取样。 */
function availableActions(row: EntryRow): string[] {
  const status = String(row.status ?? '')
  const sampled = row['实际取样'] === '是'
    || status === '已取样待回报'
    || status === '复检已取样'
  if (meta.key === 'sampling') {
    return meta.actions.filter((action) => {
      if (sampled && ['登记无样', '登记空样复检'].includes(action)) return false
      if (status === '确实无样' && action === '标记报告读取失败') return false
      if (['已闭环', '已撤回'].includes(status) && action !== '撤回记录') return false
      return true
    })
  }
  if (meta.key === 'handover') {
    return meta.actions.filter((action) => {
      if (sampled && action === '再派复检取样') return false
      if (['已闭环', '已撤回'].includes(status) && action !== '撤回') return false
      return true
    })
  }
  if (meta.key === 'schedule_todo') {
    return meta.actions.filter((action) => {
      if (['已闭环', '已撤回'].includes(status) && action !== '撤回') return false
      return true
    })
  }
  return meta.actions
}

function openAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  successMessage.value = ''
  actionValues.value = {}
  pendingAction.value = { action, row }
}

async function submitAction() {
  if (!pendingAction.value) return
  acting.value = true
  errorMessage.value = ''
  const { action, row } = pendingAction.value
  try {
    const result = await applyAction(
      meta.key, Number(row.id), action, actionValues.value, actor.value || undefined,
    )
    if (!result.ok) throw new Error(result.message)
    pendingAction.value = null
    successMessage.value = result.message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  errorMessage.value = ''
  try {
    await downloadEntries(meta.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  createValues.value = Object.fromEntries(meta.fields.map((field) => [field, '']))
  errorMessage.value = ''
  showCreate.value = true
}

async function submitCreate() {
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(meta.key, createValues.value)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  openAction(action, row)
}

let requestNumber = 0
async function reload() {
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
