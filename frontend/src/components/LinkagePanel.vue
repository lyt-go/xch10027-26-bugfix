<template>
  <section class="linkage-panel" data-testid="linkage-panel" :data-mode="mode">
    <h3 class="dash-title">
      {{ mode === 'equipment' ? '校准联动 · 设备投用资格核对（同设备 + 同校准项目）' : '校准联动 · 按设备投用联动记录接办核验' }}
    </h3>

    <!-- 设备工作台：资格核对 / 投用登记 / 采样尝试 -->
    <template v-if="mode === 'equipment'">
      <div class="linkage-form">
        <label>设备编号
          <input v-model="eqId" data-testid="linkage-eq-id" placeholder="dev_eq17" />
        </label>
        <label>校准项目
          <input v-model="item" data-testid="linkage-item" placeholder="pH电极示值误差" />
        </label>
        <label>操作员
          <input v-model="operator" data-testid="linkage-operator" />
        </label>
        <button class="btn primary" type="button" data-testid="linkage-check" @click="checkQualification">
          核验采样资格
        </button>
        <button class="btn" type="button" data-testid="linkage-refresh" @click="reloadAll">刷新联动记录</button>
      </div>

      <div class="linkage-form commission-form">
        <label>设备记录行
          <select v-model="commissionEqRowId" data-testid="commission-eq-row">
            <option value="">选择设备行（默认按设备编号）</option>
            <option v-for="e in equipmentRows" :key="e.id" :value="e.id">
              {{ e.id }} · {{ e['设备编号'] }}（{{ e.status }}）
            </option>
          </select>
        </label>
        <label>校准编号（CLK 依据）
          <input v-model="calNo" data-testid="commission-cal-no" />
        </label>
        <label>原受理号
          <input v-model="acceptNo" data-testid="commission-accept-no" />
        </label>
        <label>部署员
          <input v-model="deployer" data-testid="commission-deployer" />
        </label>
        <button class="btn primary" type="button" data-testid="commission-create" @click="registerCommission">
          用校准依据发出投用
        </button>
      </div>

      <div class="linkage-form">
        <button class="btn" type="button" data-testid="continue-sampling" @click="continueOriginal">
          凭原受理号继续现场采样
        </button>
        <button class="btn" type="button" data-testid="new-sampling" @click="newRound">
          另开新一轮采样（签发不合格后应拦截）
        </button>
      </div>
    </template>

    <!-- 数据校准页：接办核验清单 -->
    <template v-else>
      <div class="linkage-form">
        <label>接办复检人
          <input v-model="taker" data-testid="takeover-person" placeholder="秦精度" />
        </label>
        <button class="btn primary" type="button" data-testid="worklist-refresh" @click="loadWorklist">
          刷新接办清单
        </button>
      </div>
      <div class="table-scroll" v-if="worklist.length">
        <table class="data-table linkage-table">
          <thead>
            <tr>
              <th>校准编号</th><th>仪器</th><th>校准项目</th><th>状态</th><th>签发</th>
              <th>实测值</th><th>关联受理号</th><th>复检接办人</th><th>接办状态</th><th>动作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="w in worklist" :key="w.calibration_id" :data-testid="`worklist-${w.calibration_id}`">
              <td>{{ w['校准编号'] }}</td>
              <td>{{ w['仪器编号'] }}</td>
              <td>{{ w['校准项目'] }}</td>
              <td>{{ w.status }}</td>
              <td>
                <span class="issue-tag" :class="w['正式签发'] ? 'tag-bad' : 'tag-warn'">
                  {{ w['正式签发'] ? '正式已签发' : '未签发' }}
                </span>
              </td>
              <td>{{ w['实测值'] }}</td>
              <td>{{ w['关联受理号'] || '—' }}</td>
              <td>{{ w['复检接办人'] }}</td>
              <td>{{ w['接办状态'] }}</td>
              <td>
                <button class="link" type="button" :data-testid="`takeover-${w.calibration_id}`" @click="takeover(w)">
                  接办核验
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-else class="muted">暂无带设备投用联动来源的复测记录。</p>
    </template>

    <!-- 资格判定卡片 -->
    <article
      v-if="qual"
      class="verdict-card"
      :class="qual.current.eligible ? 'verdict-ok' : 'verdict-blocked'"
      data-testid="qualification-verdict"
    >
      <div class="verdict-head">
        <strong>{{ qual.equipment?.equipment_id || eqId }} · {{ qual.item || '未指定项目' }}</strong>
        <span class="verdict-badge">{{ qual.current.decision }}</span>
        <span class="verdict-time">核对时间 {{ qual.checked_at }}</span>
      </div>
      <p class="verdict-reason" data-testid="qualification-reason">{{ qual.current.reason }}</p>
      <div class="verdict-grid">
        <div>
          <span>当前校准依据</span>
          <strong>
            {{ qual.current.basis
              ? `${qual.current.basis['校准编号']}（${qual.current.basis.status}，有效期至 ${qual.current.basis['有效期至'] || '未注明'}）`
              : '无' }}
          </strong>
        </div>
        <div>
          <span>正式不合格阻断</span>
          <strong :class="qual.current.blocking ? 'text-bad' : 'text-ok'">
            {{ qual.current.blocking ? `${qual.current.blocking['校准编号']}（${qual.current.blocking.status}）` : '无' }}
          </strong>
        </div>
        <div v-if="qual.latest_commission">
          <span>原投用联动</span>
          <strong>
            {{ qual.latest_commission['受理号'] }}｜回执 {{ qual.latest_commission['回执状态'] }}
            ｜依据 {{ qual.latest_commission['校准编号'] }}
            ｜复检 {{ qual.latest_commission['复检接办人'] || '待接办' }}
          </strong>
        </div>
      </div>
      <p class="scope-rule">联动规则：{{ qual.scope_rule }}</p>
    </article>

    <!-- 投用联动台账 -->
    <h4 class="sub-title">设备投用联动记录（{{ links.length }}）</h4>
    <div class="table-scroll">
      <table class="data-table">
        <thead>
          <tr>
            <th>受理号</th><th>设备</th><th>校准依据</th><th>校准项目</th><th>部署员</th>
            <th>投用时间</th><th>回执状态</th><th>投用状态</th><th>复测关联</th>
            <th>复检接办</th><th>来源</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="l in links" :key="l.id" :data-testid="`commission-row-${l.id}`">
            <td>{{ l['受理号'] }}</td>
            <td>{{ l['设备编号'] }}</td>
            <td>{{ l['校准编号'] }}</td>
            <td>{{ l['校准项目'] }}</td>
            <td>{{ l['部署员'] }}</td>
            <td>{{ l['投用时间'] }}</td>
            <td>{{ l['回执状态'] }}</td>
            <td>{{ l['投用状态'] }}</td>
            <td>{{ l['复测关联'] || '—' }}</td>
            <td>{{ l['复检接办人'] || '待接办' }}（{{ l['接办状态'] || '未接办' }}）</td>
            <td class="source-cell">{{ l['来源'] }}</td>
          </tr>
          <tr v-if="!links.length">
            <td colspan="11" class="empty-state">暂无设备投用联动记录</td>
          </tr>
        </tbody>
      </table>
    </div>

    <!-- 同站备用设备 -->
    <template v-if="qual?.station_backups?.length">
      <h4 class="sub-title">同站备用设备（校准独立确认，不能替代本设备依据）</h4>
      <div class="backup-grid">
        <article
          v-for="b in qual.station_backups"
          :key="b.equipment_id"
          class="backup-card"
          :class="{ 'backup-blocked': !b.qualification_eligible }"
          :data-testid="`backup-${b.equipment_id}`"
        >
          <strong>{{ b.equipment_id }} · {{ b['设备类型'] }}</strong>
          <span>状态：{{ b.status }}｜站点：{{ b.station }}｜负责人：{{ b['负责人'] }}</span>
          <span>
            独立校准：{{ b.independent_calibration
              ? `${b.independent_calibration['校准编号']}（${b.independent_calibration.status}，有效期至 ${b.independent_calibration['有效期至'] || '未注明'}）`
              : '无' }}
          </span>
          <span :class="b.qualification_eligible ? 'text-ok' : 'text-bad'">
            {{ b.qualification_eligible ? '自身采样资格有效' : '自身存在正式阻断' }}
          </span>
          <span class="backup-note">{{ b.note }}</span>
        </article>
      </div>
    </template>

    <p v-if="notice" class="panel-notice" :class="noticeOk ? 'notice-ok' : 'notice-err'" role="status" data-testid="linkage-notice">
      {{ notice }}
    </p>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  listEntries,
  runAction,
  loadLinkageQualification,
  loadCommissionLinks,
  loadVerificationWorklist,
} from '@/api/backend-service'

const props = defineProps<{ mode: 'equipment' | 'calibration' }>()
const emit = defineEmits<{ (e: 'changed'): void }>()

const eqId = ref('dev_eq17')
const item = ref('pH电极示值误差')
const operator = ref('周巡检')
const deployer = ref('贺部署')
const calNo = ref('CLK8')
const acceptNo = ref('SL-DEV_EQ17-CLK8-20261203-01')
const commissionEqRowId = ref<number | ''>('')
const taker = ref('秦精度')

const equipmentRows = ref<any[]>([])
const links = ref<any[]>([])
const worklist = ref<any[]>([])
const qual = ref<any>(null)
const notice = ref('')
const noticeOk = ref(false)

function notify(ok: boolean, message: string) {
  noticeOk.value = ok
  notice.value = message
}

async function loadEquipmentRows() {
  try {
    const page = await listEntries('equipment_deploy')
    equipmentRows.value = page.items
  } catch {
    /* 设备行下拉为辅助输入，失败不阻塞 */
  }
}

async function loadLinks() {
  try {
    const data = await loadCommissionLinks()
    links.value = data.items
  } catch {
    notify(false, '设备投用联动台账读取失败')
  }
}

async function loadWorklist() {
  try {
    const data = await loadVerificationWorklist()
    worklist.value = data.items
  } catch {
    notify(false, '接办核验清单读取失败')
  }
}

async function checkQualification() {
  try {
    qual.value = await loadLinkageQualification({
      equipment_id: eqId.value.trim(),
      item: item.value.trim(),
    })
    notify(qual.value.current.eligible, qual.value.current.reason)
  } catch (error) {
    notify(false, error instanceof Error ? error.message : '资格核验失败')
  }
}

async function resolveEqRowId(): Promise<number | null> {
  if (commissionEqRowId.value !== '') return Number(commissionEqRowId.value)
  const row = equipmentRows.value.find((e) => String(e['设备编号']) === eqId.value.trim())
  return row ? Number(row.id) : null
}

async function registerCommission() {
  const id = await resolveEqRowId()
  if (id == null) {
    notify(false, '请在设备记录行下拉中选择 dev_eq17，或确保设备编号已登记')
    return
  }
  const result = await runAction(
    'equipment_deploy',
    id,
    '投用登记',
    {
      校准编号: calNo.value.trim(),
      受理号: acceptNo.value.trim(),
      部署员: deployer.value.trim(),
    },
    deployer.value.trim(),
  )
  notify(result.ok, result.message)
  if (result.ok) {
    await reloadAll()
    emit('changed')
  }
}

async function continueOriginal() {
  const id = await resolveEqRowId()
  if (id == null) {
    notify(false, '请选择设备记录行')
    return
  }
  const result = await runAction(
    'equipment_deploy',
    id,
    '继续采样',
    {
      受理号: acceptNo.value.trim(),
      操作人: operator.value.trim(),
      轮次: '原受理号继续采样',
    },
    operator.value.trim(),
  )
  notify(result.ok, result.message)
  await checkQualification()
  emit('changed')
}

async function newRound() {
  const id = await resolveEqRowId()
  if (id == null) {
    notify(false, '请选择设备记录行')
    return
  }
  const result = await runAction(
    'equipment_deploy',
    id,
    '新开采样',
    {
      校准项目: item.value.trim(),
      操作人: operator.value.trim(),
      轮次: '签发后新一轮采样',
    },
    operator.value.trim(),
  )
  notify(result.ok, result.message)
  await checkQualification()
  emit('changed')
}

async function takeover(w: any) {
  const person = taker.value.trim() || '校准核验岗'
  const result = await runAction(
    'data_calibration',
    Number(w.calibration_id),
    '接办核验',
    { 接办人: person },
    person,
  )
  notify(result.ok, result.message)
  if (result.ok) {
    await Promise.all([loadWorklist(), loadLinks()])
    emit('changed')
  }
}

async function reloadAll() {
  await loadEquipmentRows()
  await loadLinks()
  if (props.mode === 'calibration') {
    await loadWorklist()
  } else {
    await checkQualification()
  }
}

onMounted(() => {
  void reloadAll()
})
</script>

<style scoped>
.linkage-panel {
  background: linear-gradient(135deg, #eef6f1 0%, #f4f9f6 100%);
  border: 1px solid #c9ddd2;
  border-radius: 8px;
  padding: 16px;
  margin-bottom: 16px;
}
.dash-title {
  margin: 0 0 12px;
  font-size: 15px;
  color: #173c32;
  border-bottom: 2px solid #2f7d5b;
  padding-bottom: 6px;
}
.linkage-form {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  align-items: flex-end;
  margin-bottom: 10px;
  padding: 10px 12px;
  background: #fff;
  border: 1px solid var(--border, #cfdbd5);
  border-radius: 6px;
}
.linkage-form label {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  color: #50665e;
}
.linkage-form input,
.linkage-form select {
  padding: 6px 10px;
  border: 1px solid var(--border, #cfdbd5);
  border-radius: 6px;
  font-size: 13px;
  min-width: 150px;
}
.commission-form input { min-width: 170px; }
.sub-title {
  font-size: 13px;
  color: #173c32;
  margin: 14px 0 6px;
}
.table-scroll { overflow-x: auto; }
.linkage-table { font-size: 12px; }
.issue-tag { padding: 1px 6px; border-radius: 3px; font-size: 11px; white-space: nowrap; }
.tag-bad { background: #fde8e8; color: #b42318; border: 1px solid #f3b4ad; }
.tag-warn { background: #fef5e7; color: #b25e09; border: 1px solid #f3d9a4; }
.source-cell { max-width: 220px; color: #50665e; font-size: 12px; }
.muted { color: #64748b; font-size: 13px; }
.verdict-card {
  margin: 12px 0;
  padding: 12px 14px;
  border-radius: 8px;
  border: 1px solid;
  background: #fff;
}
.verdict-ok { border-color: #9bd3b4; background: #f1faf5; }
.verdict-blocked { border-color: #f0a8a0; background: #fdf3f2; }
.verdict-head { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }
.verdict-head strong { font-size: 14px; color: #173c32; }
.verdict-badge {
  padding: 2px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 700;
}
.verdict-ok .verdict-badge { background: #dcf5e7; color: #166534; }
.verdict-blocked .verdict-badge { background: #fde2e0; color: #b42318; }
.verdict-time { color: #7a8a83; font-size: 11px; margin-left: auto; }
.verdict-reason { margin: 8px 0; font-size: 13px; line-height: 1.6; }
.verdict-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(240px, 1fr)); gap: 8px 16px; }
.verdict-grid div { display: flex; flex-direction: column; gap: 2px; font-size: 12px; }
.verdict-grid span { color: #50665e; }
.verdict-grid strong { font-size: 13px; font-weight: 600; }
.scope-rule { margin: 10px 0 0; font-size: 11px; color: #7a8a83; }
.text-ok { color: #166534; }
.text-bad { color: #b42318; }
.backup-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 10px; }
.backup-card {
  background: #fff;
  border: 1px solid #c9ddd2;
  border-left: 3px solid #2f7d5b;
  border-radius: 6px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
}
.backup-card.backup-blocked { border-left-color: #b42318; }
.backup-note { color: #7a8a83; font-size: 11px; line-height: 1.5; }
.panel-notice { margin: 10px 0 0; font-size: 13px; padding: 8px 12px; border-radius: 6px; }
.notice-ok { background: #dcf5e7; color: #166534; border: 1px solid #9bd3b4; }
.notice-err { background: #fde2e0; color: #b42318; border: 1px solid #f0a8a0; }
</style>
