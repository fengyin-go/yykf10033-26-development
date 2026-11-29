<template>
  <section class="page" :data-module="meta.key">
    <header class="page-head">
      <div>
        <h2>{{ meta.name }}</h2>
        <p class="page-desc">{{ meta.desc }}</p>
      </div>
      <div class="page-actions">
        <button
          v-show="meta.key !== 'bank_message'"
          class="btn primary"
          data-testid="open-create"
          type="button"
          @click="openCreate"
        >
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
      <button class="btn" data-testid="query" type="submit">查询</button>
      <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
    </form>

    <table class="data-table">
      <thead>
        <tr>
          <th v-for="column in meta.fields" :key="column">{{ column }}</th>
          <th>当前状态</th>
          <th v-if="meta.actions.length">可执行动作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
          <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
          <td>{{ row.status }}</td>
          <td v-if="meta.actions.length" class="row-actions">
            <button
              v-for="action in meta.actions"
              :key="action"
              class="link"
              type="button"
              :data-testid="`action-${row.id}-${action}`"
              @click="runAction(action, row)"
            >
              {{ action }}
            </button>
          </td>
        </tr>
        <tr v-if="!rows.length">
          <td :colspan="meta.fields.length + 1 + (meta.actions.length ? 1 : 0)" class="empty-state">
            暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
          </td>
        </tr>
      </tbody>
    </table>

    <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
      <form class="modal" @submit.prevent="submitCreate">
        <h3>登记{{ meta.entity }}</h3>
        <label v-for="field in createFields" :key="field" class="create-field">
          <span>{{ field }}</span>
          <input v-model="createValues[field]" :data-testid="`create-${field}`" required />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showCreate = false">取消</button>
          <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
            {{ creating ? '提交中…' : '确认登记' }}
          </button>
        </div>
      </form>
    </div>

    <div v-if="showActionModal" class="modal-backdrop" data-testid="action-modal">
      <form class="modal" @submit.prevent="submitAction">
        <h3>{{ pendingAction?.action }} · {{ meta.entity }}#{{ pendingAction?.row.id }}</h3>
        <p class="page-desc">该动作需要补充业务参数后才能提交银行/更新待办。</p>
        <label v-for="field in actionParamFields" :key="field.field" class="create-field">
          <span>{{ field.label }}<em v-if="field.required"> *</em></span>
          <input
            v-model="actionValues[field.field]"
            :data-testid="`action-field-${field.field}`"
            :placeholder="field.placeholder ?? `请输入${field.label}`"
            :required="field.required"
          />
        </label>
        <div class="page-actions">
          <button class="btn" type="button" @click="showActionModal = false">取消</button>
          <button class="btn primary" data-testid="submit-action" type="submit" :disabled="acting">
            {{ acting ? '提交中…' : '确认提交' }}
          </button>
        </div>
      </form>
    </div>

    <!-- 跨模块联动展示 -->
    <section v-if="crossFlowData.tips.length" class="cross-module-section">
      <h3>跨模块联动</h3>
      <div class="cross-module-hint">
        <p v-for="tip in crossFlowData.tips" :key="tip.id" class="flow-tip">
          <span class="flow-arrow">{{ crossFlowData.fromLabel }}</span>
          <span class="flow-label">{{ tip.label }}</span>
          <span class="flow-count">已触发{{ tip.count }}条关联数据</span>
        </p>
      </div>
      <div class="cross-module-grid">
        <article
          v-for="target in crossFlowData.targets"
          :key="target.key"
          class="cross-card"
          :class="{ active: target.count > 0 }"
        >
          <span class="cross-name">{{ target.name }}</span>
          <strong class="cross-value">{{ target.count }}条</strong>
          <small class="cross-desc">{{ target.desc }}</small>
        </article>
      </div>
    </section>

    <footer class="page-foot">
      <span>共 {{ total }} 条{{ meta.name }}记录</span>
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
  loadOverview,
} from '@/api/backend-service'
import type { ActionParamField, EntryRow } from '@/data/types'

// 需要附带业务参数的动作配置：账户证明、银行流水号、办理窗口等。
const ACTION_PARAMS: Record<string, ActionParamField[]> = {
  确认账户证明: [
    { field: '已核账户', label: '已核账户', placeholder: '如：张三-6217 0000 0000 0001', required: true },
    { field: '备注说明', label: '账户证明依据', placeholder: '如：客户临柜提交新银行卡证明' },
  ],
  核验通过: [
    { field: '已核账户', label: '已核账户', placeholder: '留空则采用放款单当前收款账户' },
  ],
  核验失败: [
    { field: '银行流水号', label: '银行失败回执流水号', placeholder: '如：VRF-FAIL-01' },
  ],
  恢复放款: [
    { field: '办理窗口', label: '办理窗口', placeholder: '原办理窗口 / 新入口' },
    { field: '经办人员', label: '经办人员', placeholder: '如：客户经理C' },
  ],
  审批放款: [
    { field: '办理窗口', label: '办理窗口', placeholder: '原办理窗口 / 新入口' },
    { field: '经办人员', label: '经办人员', placeholder: '如：客户经理C' },
  ],
  发起账户核验: [
    { field: '经办人员', label: '经办人员', placeholder: '如：客户经理C' },
  ],
}

// 跨模块联动关系映射
const CROSS_FLOW_MAP: Record<string, { label: string; targets: Array<{ key: string; name: string; desc: string }> }> = {
  application: {
    label: '受理申请后自动创建风评草稿',
    targets: [{ key: 'risk_assess', name: '风险评估', desc: '受理后自动生成风险评估草稿' }],
  },
  risk_assess: {
    label: '复核通过后自动创建审批流程',
    targets: [{ key: 'approval', name: '审批流程', desc: '风评通过后创建审批流程' }],
  },
  approval: {
    label: '审批通过后触发合同和抵押物关联',
    targets: [
      { key: 'contract', name: '合同签订', desc: '审批通过后自动创建合同' },
      { key: 'collateral', name: '抵押物管理', desc: '审批通过后关联抵押物' },
    ],
  },
  contract: {
    label: '合同生效后生成还款计划，确认账户证明后联动放款待办',
    targets: [
      { key: 'repayment', name: '还款记录', desc: '合同生效后生成12期还款计划' },
      { key: 'disburse', name: '放款管理', desc: '合同已核账户驱动同一笔待发款待办更新' },
    ],
  },
  repayment: {
    label: '逾期后触发催收管理',
    targets: [{ key: 'collection', name: '催收管理', desc: '还款逾期自动创建催收单' }],
  },
  review_report: {
    label: '审核通过后联动报表逾期率',
    targets: [{ key: 'report', name: '报表统计', desc: '贷后检查联动逾期率更新' }],
  },
  disburse: {
    label: '账户核验与付款指令同步登记到银行指令台账',
    targets: [{ key: 'bank_message', name: '银行指令台账', desc: '核验消息与付款指令分两类凭据留存，核对是否出过账' }],
  },
}

// 这些字段由状态流转/银行台账回写，登记表单不允许手工填写，避免绕过核验。
const SYSTEM_FIELDS = new Set(['账户核验状态', '已核账户', '付款指令流水号'])

const props = defineProps<{ moduleKey: string }>()
const meta = moduleMeta(props.moduleKey)
const createFields = computed(() => meta.fields.filter((field) => !SYSTEM_FIELDS.has(field)))
const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = meta.fields.slice(0, 3)
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const stats = computed(() => {
  // 放款管理：第二项指标统计所有待补/待核中的开放待办，而不是固定取状态数组第二项。
  if (meta.key === 'disburse') {
    const pendingCount = rows.value.filter((row) =>
      ['账户待核', '核验失败待补', '待审批', '草稿'].includes(String(row.status)),
    ).length
    return [
      { label: meta.metrics[0], value: total.value },
      { label: meta.metrics[1], value: pendingCount },
      { label: meta.metrics[2], value: rows.value.filter((row) => row.status === '已放款').length },
    ]
  }
  if (meta.key === 'bank_message') {
    return [
      { label: meta.metrics[0], value: total.value },
      { label: meta.metrics[1], value: rows.value.filter((row) => row['消息类型'] === '账户核验').length },
      { label: meta.metrics[2], value: rows.value.filter((row) => row['消息类型'] === '付款指令').length },
    ]
  }
  return [
    { label: meta.metrics[0], value: total.value },
    { label: meta.metrics[1], value: rows.value.filter((row) => row.status === meta.statuses[1]).length },
    {
      label: meta.metrics[2],
      value: rows.value.filter((row) => row.status === meta.statuses[meta.statuses.length - 1]).length,
    },
  ]
})
const statusSummary = computed(() =>
  meta.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  })),
)

// 跨模块联动数据
const crossFlowData = computed(() => {
  const flow = CROSS_FLOW_MAP[props.moduleKey]
  if (!flow) return { tips: [], targets: [], fromLabel: '' }
  const fromLabel = `${meta.name} → ${flow.label}`
  return {
    fromLabel,
    tips: [
      {
        id: 1,
        label: flow.label,
        count: rows.value.filter((row) => {
          const triggers: Record<string, string> = {
            application: '受理中',
            risk_assess: '已复核',
            approval: '已通过',
            contract: '已生效',
            repayment: '逾期中',
            review_report: '已审核',
            disburse: '已放款',
          }
          return row.status === (triggers[props.moduleKey] || '')
        }).length,
      },
    ],
    targets: flow.targets.map((t) => ({
      ...t,
      count: 0, // 实际数量需通过API查询
    })),
  }
})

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
  createValues.value = Object.fromEntries(createFields.value.map((field) => [field, '']))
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

const showActionModal = ref(false)
const acting = ref(false)
const pendingAction = ref<{ action: string; row: EntryRow } | null>(null)
const actionValues = ref<Record<string, string>>({})

const actionParamFields = computed<ActionParamField[]>(() =>
  pendingAction.value ? (ACTION_PARAMS[pendingAction.value.action] ?? []) : [],
)

function runAction(action: string, row: EntryRow) {
  errorMessage.value = ''
  const paramFields = ACTION_PARAMS[action]
  if (paramFields && paramFields.length) {
    pendingAction.value = { action, row }
    actionValues.value = Object.fromEntries(paramFields.map((field) => [field.field, '']))
    showActionModal.value = true
    return
  }
  void submitActionDirect(action, row, {})
}

async function submitActionDirect(action: string, row: EntryRow, values: Record<string, string>) {
  try {
    const result = await applyAction(meta.key, Number(row.id), action, values)
    if (!result.ok) throw new Error(result.message)
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

async function submitAction() {
  if (!pendingAction.value) return
  acting.value = true
  errorMessage.value = ''
  try {
    const result = await applyAction(
      meta.key,
      Number(pendingAction.value.row.id),
      pendingAction.value.action,
      actionValues.value,
    )
    if (!result.ok) throw new Error(result.message)
    showActionModal.value = false
    pendingAction.value = null
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  } finally {
    acting.value = false
  }
}

async function reload() {
  errorMessage.value = ''
  try {
    const payload = await listEntries(meta.key, filters.value)
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(reload)
</script>
