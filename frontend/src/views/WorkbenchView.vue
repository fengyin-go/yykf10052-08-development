<template>
  <section class="page" :data-module="meta.key">
    <p v-if="lastMessage" class="action-result" data-testid="action-result">{{ lastMessage }}</p>
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button v-if="!meta.generated" class="btn primary" data-testid="open-create" type="button" @click="openCreate">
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

    <p v-if="meta.shiftDetail" class="shift-panel" data-testid="shift-panel">
      <label class="shift-lookup">
        <span>查询已办班次（通道编号）</span>
        <input v-model="shiftChannel" data-testid="shift-channel" placeholder="例如 Q1" />
      </label>
      <button class="btn" data-testid="shift-query" type="button" @click="lookupShift">查看已办班次</button>
      <span v-if="shiftHint" class="shift-hint" data-testid="shift-hint">{{ shiftHint }}</span>
      <span v-if="shiftDetail" class="shift-detail" data-testid="shift-detail">
        班次 {{ shiftDetail.班次 }} · 检修轮次 {{ shiftDetail.采用检修轮次 }} ·
        原验收读数 {{ shiftDetail.原验收读数 }}
        <template v-if="shiftDetail.原验收依据">（验收人 {{ shiftDetail.原验收依据.验收人 }}，时间 {{ shiftDetail.原验收依据.验收时间 }}）</template>
      </span>
    </p>

    <form class="filter-bar" @submit.prevent="reload">
      <label v-for="field in filterFields" :key="field" class="filter-item">
        <span>{{ field }}</span>
        <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
      </label>
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <div class="table-scroll"><table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>{{ displayLabel }}</th>
          <th>可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="displayStatus(row)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ displayStatus(row) }}</td>
          <td class="row-actions">
            <template v-for="action in availableActions(row)" :key="action">
              <button
                class="link"
                type="button"
                :data-testid="`action-${row.id}-${action}`"
                @click="runAction(action, row)"
              >
                {{ action }}
              </button>
            </template>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 2" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table></div>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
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

    <div v-if="actionForm" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ actionForm.action }}</h3>
        <p class="page-desc">
          记录 {{ actionForm.row.id }} · {{ actionForm.row[meta.fields[0]] }}
        </p>
        <label v-for="field in actionForm.fields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="actionForm.values[field]" :data-testid="`action-input-${field}`" :required="field === '读数'" />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="actionForm = null">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="working">
            {{ working ? '提交中…' : `确认${actionForm.action}` }}
          </button>
        </div>
      </form>
    </div>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
      <span v-if="errorMessage" class="error-text" data-testid="error">{{ errorMessage }}</span>
    </footer>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  loadShiftDetail,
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
const working = ref(false)
const actionForm = ref<{ action: string; row: EntryRow; fields: string[]; values: Record<string, string> } | null>(null)
const shiftChannel = ref('')
const shiftHint = ref('')
const lastMessage = ref('')
const shiftDetail = ref<Record<string, any> | null>(null)

// 通道展示接班状态、加密机展示检修状态；其余模块展示通用确认状态。
const displayField = meta.displayField ?? 'status'
const displayLabel = displayField === '接班状态' ? '接班状态' : '当前状态'

function displayStatus(row: EntryRow): string {
  return String(row[displayField] ?? meta.displayFallback ?? row.status ?? '—')
}

const stats = computed(() => {
  if (meta.stats) {
    return meta.stats.map((spec) => ({
      label: spec.label,
      value: spec.values && spec.field
        ? rows.value.filter((row) => spec.values!.includes(String(row[spec.field!] ?? ''))).length
        : total.value,
    }))
  }
  return [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
    {
      label: meta.metrics[2],
      value: rows.value.filter((row) => row.status === (meta.statuses.includes('已确认') ? '已确认' : meta.statuses[meta.statuses.length - 1])).length,
    },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => displayStatus(row) === status).length,
  })),
)

function availableActions(row: EntryRow): string[] {
  if (!meta.actionStates) return meta.actions
  return meta.actions.filter((action) => {
    const states = meta.actionStates?.[action]
    if (!states) return true
    // 通道的接班动作按“接班状态”，通用确认动作仍按记录 status 判断。
    const field = meta.actionFieldByAction?.[action] ?? (action === '接班' || action === '接班核验' ? displayField : 'status')
    return states.includes(String(row[field] ?? ''))
  })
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
  errorMessage.value = ''
  const fields = meta.actionFields?.[action] ?? []
  if (fields.length) {
    actionForm.value = {
      action,
      row,
      fields,
      values: Object.fromEntries(fields.map((field) => [field, ''])),
    }
    return
  }
  await applyWithValues(action, row, {})
}

async function submitAction() {
  if (!actionForm.value) return
  await applyWithValues(actionForm.value.action, actionForm.value.row, actionForm.value.values)
}

async function applyWithValues(action: string, row: EntryRow, values: Record<string, string>) {
  working.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    // “待验收 / 待重新核验 / 不重复生效”是业务结果而不是失败，保留后端原文。
    lastMessage.value = result.message
    if (!result.ok) errorMessage.value = result.message
    actionForm.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    working.value = false
  }
}

async function lookupShift() {
  errorMessage.value = ''
  shiftHint.value = ''
  shiftDetail.value = null
  const channel = shiftChannel.value.trim()
  if (!channel) {
    shiftHint.value = '请先填写通道编号'
    return
  }
  try {
    shiftDetail.value = await loadShiftDetail(channel)
  } catch (error) {
    shiftHint.value = error instanceof Error ? error.message : '已办班次读取失败'
  }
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
