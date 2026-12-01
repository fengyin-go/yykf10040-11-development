<template>
  <section class="page handover-page" data-module="photo_handover">
    <header class="page-head">
      <div>
        <h2>影像归属交接 · 补证权限办理</h2>
        <p class="page-desc">
          档案员按补证项开具影像归属移交记录；新监理凭记录在 I8 原轮补近景。
          原件核收、收讫联入账与当前补证权限分别记录，归属只认登记时的提交人。
        </p>
      </div>
      <div class="actor-switch" data-testid="actor-switch">
        <span class="actor-label">当前办理人</span>
        <button
          v-for="item in ACTORS"
          :key="item.id"
          type="button"
          class="btn actor-btn"
          :class="{ primary: actor === item.id }"
          :data-testid="`actor-${item.id}`"
          @click="setActor(item.id)"
        >
          {{ item.name }}
        </button>
      </div>
    </header>

    <div v-if="notice" class="notice" :class="notice.kind" data-testid="workflow-notice" role="status">
      {{ notice.text }}
    </div>
    <p v-if="loadError" class="error-text" data-testid="load-error">看板读取失败：{{ loadError }}
      <button class="link" type="button" @click="reload">重试</button>
    </p>

    <div class="stat-row">
      <article class="stat-card"><span class="stat-label">I8 本轮影像</span><strong class="stat-value">{{ stats.photos }}</strong></article>
      <article class="stat-card"><span class="stat-label">待核照片</span><strong class="stat-value">{{ stats.pendingCheck }}</strong></article>
      <article class="stat-card"><span class="stat-label">已封存原件</span><strong class="stat-value">{{ stats.sealed }}</strong></article>
      <article class="stat-card"><span class="stat-label">收讫联已入账</span><strong class="stat-value">{{ stats.posted }}</strong></article>
      <article class="stat-card"><span class="stat-label">移交记录</span><strong class="stat-value">{{ stats.handovers }}</strong></article>
      <article class="stat-card"><span class="stat-label">归档号</span><strong class="stat-value small">{{ stats.archiveNo || '本轮未归档' }}</strong></article>
    </div>

    <!-- 同一轮待办：两张照片的上传人 / 待核状态 / 现有补证权限 -->
    <section class="panel" data-testid="todo-panel">
      <div class="panel-head">
        <h3>同一轮待办 · {{ board?.round?.code ?? 'I8-R1' }}（{{ board?.round?.round_label ?? '本轮' }}）</h3>
        <button class="btn ghost" type="button" data-testid="reload-board" :disabled="loading" @click="reload">刷新待办</button>
      </div>
      <div class="table-scroll">
        <table class="data-table" data-testid="todo-table">
          <thead>
            <tr>
              <th>影像编号</th><th>补证项</th><th>种类</th><th>上传人</th><th>待核状态</th>
              <th>原件核收 / 封存</th><th>收讫联</th><th>现有补证权限</th><th>办理</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="p in photos" :key="p.code" :data-testid="`todo-row-${p.code}`">
              <td><strong>{{ p.code }}</strong></td>
              <td>{{ p.item_code }}</td>
              <td><span class="badge" :class="p.kind === '近景' ? 'badge-blue' : 'badge-green'">{{ p.kind }}</span></td>
              <td>{{ p.uploader_name }}<span class="muted">（{{ p.uploader_actor }}）</span></td>
              <td><span class="badge badge-amber">{{ p.check_status }}</span></td>
              <td>
                <template v-if="p.receipt">
                  {{ p.receipt.receipt_status }}
                  <span v-if="p.receipt.seal_no" class="muted">/ {{ p.receipt.seal_no }}</span>
                  <div class="muted tiny">文件登记 {{ p.receipt.file_registration }}｜归属 {{ p.receipt.original_submitter_name }}</div>
                </template>
                <span v-else class="muted">近景直传，免原件核收</span>
              </td>
              <td>
                <span :class="p.receipt?.slip_status === '收讫联已入账' ? 'ok-text' : 'muted'">
                  {{ p.receipt ? p.receipt.slip_status : '无需收讫联' }}
                </span>
                <div v-if="p.receipt?.slip_no" class="muted tiny">{{ p.receipt.slip_no }}</div>
              </td>
              <td>
                <span class="badge" :class="p.current_permission?.holder_actor === 'B' ? 'badge-blue' : 'badge-green'">
                  {{ p.current_permission?.holder_name ?? '—' }}
                </span>
                <div class="muted tiny">{{ p.current_permission?.source }}</div>
              </td>
              <td class="row-actions">
                <button
                  v-if="p.receipt && p.receipt.receipt_status === '待核收'"
                  class="link" type="button" :data-testid="`btn-receive-${p.code}`"
                  :disabled="busy === `receive-${p.code}`"
                  @click="doReceive(p.code)"
                >核收封存</button>
                <template v-if="p.receipt && p.receipt.receipt_status === '已核收封存' && p.receipt.slip_status !== '收讫联已入账'">
                  <input
                    v-model="slipNo[p.code]" class="slip-input"
                    :data-testid="`slip-no-${p.code}`" placeholder="原联编号（可空）"
                  />
                  <button class="link" type="button" :data-testid="`btn-slip-${p.code}`"
                    :disabled="busy === `slip-${p.code}`" @click="doSlip(p.code)">补传收讫联</button>
                </template>
                <span v-else-if="p.receipt?.slip_status === '收讫联已入账'" class="muted tiny">已入账</span>
              </td>
            </tr>
            <tr v-if="!photos.length"><td colspan="9" class="empty-state">本轮暂无补证影像登记</td></tr>
          </tbody>
        </table>
      </div>
    </section>

    <div class="grid-2">
      <!-- 档案员：开具移交记录 -->
      <section class="panel" data-testid="handover-panel">
        <div class="panel-head"><h3>档案员开具影像归属移交记录</h3></div>
        <p class="hint">移交以<b>补证项</b>为单位：只改变点名项的本轮补证权限；同一工序的其他补证项（如 P17 / BX-I8-02）不跟着换人。相同移交重送幂等。</p>
        <form class="work-form" @submit.prevent="doHandover">
          <label class="create-field"><span>补证项</span>
            <select v-model="handoverForm.item_code" data-testid="handover-item">
              <option v-for="i in items" :key="i.code" :value="i.code">
                {{ i.code }}｜当前权限 {{ i.permission.holder_name }}（{{ i.permission.source }}）
              </option>
            </select>
          </label>
          <div class="form-row">
            <label class="create-field"><span>交出人</span>
              <select v-model="handoverForm.from_actor" data-testid="handover-from">
                <option value="A">监理A（旧监理）</option>
                <option value="B">监理B（新监理）</option>
              </select>
            </label>
            <label class="create-field"><span>接收人</span>
              <select v-model="handoverForm.to_actor" data-testid="handover-to">
                <option value="B">监理B（新监理）</option>
                <option value="A">监理A（旧监理）</option>
              </select>
            </label>
          </div>
          <label class="create-field"><span>移交说明</span>
            <input v-model="handoverForm.reason" data-testid="handover-reason" placeholder="例如：A 离场，P16 所属补证项由 B 接续" />
          </label>
          <button class="btn primary" type="submit" data-testid="btn-handover" :disabled="busy === 'handover'">
            {{ busy === 'handover' ? '办理中…' : '开具移交记录并生效' }}
          </button>
        </form>
        <div class="table-scroll compact">
          <table class="data-table" data-testid="handover-table">
            <thead><tr><th>移交记录号</th><th>补证项</th><th>交出→接收</th><th>档案员</th><th>生效时间</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="h in handovers" :key="h.code" :data-testid="`handover-row-${h.code}`">
                <td>{{ h.code }}</td><td>{{ h.item_code }}</td>
                <td>{{ h.from_name }} → {{ h.to_name }}</td><td>{{ h.archivist_name }}</td>
                <td class="nowrap">{{ h.effective_at }}</td><td><span class="badge badge-green">{{ h.status }}</span></td>
              </tr>
              <tr v-if="!handovers.length"><td colspan="6" class="empty-state">尚无移交记录</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 监理：补证登记 / 两个入口提交 -->
      <section class="panel" data-testid="photo-submit-panel">
        <div class="panel-head"><h3>补证影像登记（按当前补证权限）</h3></div>
        <p class="hint">
          当前身份 <b>{{ actorName(actor) }}</b>。只有补证项的当前权限人能登记；
          移交生效后 A 对已移交项只剩只读，无论从交接台、现场影像还是工序验收入口提交都会被拒。
        </p>
        <form class="work-form" @submit.prevent="submitCanonical">
          <div class="form-row">
            <label class="create-field"><span>补证项</span>
              <select v-model="photoForm.item_code" data-testid="photo-item">
                <option v-for="i in items" :key="i.code" :value="i.code">
                  {{ i.code }}｜现权限 {{ i.permission.holder_name }}
                </option>
              </select>
            </label>
            <label class="create-field"><span>影像编号（留空自动 P 码）</span>
              <input v-model="photoForm.code" data-testid="photo-code" placeholder="如 P18" />
            </label>
          </div>
          <div class="form-row">
            <label class="create-field"><span>种类</span>
              <select v-model="photoForm.kind" data-testid="photo-kind">
                <option value="原件">原件（需收件台核收）</option>
                <option value="近景">近景（直接补传）</option>
              </select>
            </label>
            <label class="create-field"><span>存储位置 / 文件登记</span>
              <input v-model="photoForm.file_ref" data-testid="photo-file" placeholder="影像库/2026-12/I8/P18.jpg" />
            </label>
          </div>
          <label class="create-field"><span>影像描述</span>
            <input v-model="photoForm.description" data-testid="photo-desc" placeholder="如：B 补 P16 同项近景" />
          </label>
          <div class="entry-actions">
            <button class="btn primary" type="submit" data-testid="btn-submit-photo" :disabled="busy === 'photo'">
              交接台补证登记
            </button>
            <button class="btn" type="button" data-testid="btn-generic-photo_log"
              :disabled="busy === 'generic-photo_log'" @click="submitVia('photo_log')">
              从现场影像入口提交
            </button>
            <button class="btn" type="button" data-testid="btn-generic-inspection"
              :disabled="busy === 'generic-inspection'" @click="submitVia('inspection')">
              从工序验收入口提交
            </button>
          </div>
        </form>
        <div class="table-scroll compact">
          <table class="data-table">
            <thead><tr><th>照片</th><th>上传人</th><th>来源入口</th><th>登记时间</th></tr></thead>
            <tbody>
              <tr v-for="p in photos" :key="`src-${p.code}`">
                <td>{{ p.code }}</td><td>{{ p.uploader_name }}</td>
                <td>{{ sourceLabel(p.source_entry) }}</td><td class="nowrap">{{ p.registered_at }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>

    <div class="grid-2">
      <!-- 影像收件台 -->
      <section class="panel" data-testid="receipt-panel">
        <div class="panel-head"><h3>现场影像收件台 · 原件核收与收讫联</h3></div>
        <p class="hint">原件实际封存记录与补证权限分开保存；核收/入账始终按登记时的提交人归属，迟到回执不改写上传人、不恢复旧权限。</p>
        <div class="table-scroll compact">
          <table class="data-table" data-testid="receipt-table">
            <thead><tr><th>核收单</th><th>照片</th><th>文件登记</th><th>原提交人</th><th>核收封存</th><th>收讫联</th></tr></thead>
            <tbody>
              <tr v-for="r in receipts" :key="r.code" :data-testid="`receipt-row-${r.photo_code}`">
                <td>{{ r.code }}</td><td>{{ r.photo_code }}</td><td class="nowrap">{{ r.file_registration }}</td>
                <td>{{ r.original_submitter_name }}</td>
                <td>
                  <span :class="r.receipt_status === '已核收封存' ? 'ok-text' : 'muted'">{{ r.receipt_status }}</span>
                  <div v-if="r.seal_no" class="muted tiny">{{ r.seal_no }} · {{ r.sealed_at }}</div>
                </td>
                <td>
                  <span :class="r.slip_status === '收讫联已入账' ? 'ok-text' : 'error-text'">{{ r.slip_status }}</span>
                  <div v-if="r.slip_no" class="muted tiny">{{ r.slip_no }} · {{ r.posted_at }}</div>
                </td>
              </tr>
              <tr v-if="!receipts.length"><td colspan="6" class="empty-state">暂无原件核收记录</td></tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 签认与归档 -->
      <section class="panel" data-testid="signoff-archive-panel">
        <div class="panel-head"><h3>工序签认与归档</h3></div>
        <div class="action-line">
          <button class="btn primary" type="button" data-testid="btn-signoff"
            :disabled="busy === 'signoff'" @click="doSignoff">
            B 从工序验收提交本轮签认
          </button>
          <button class="btn" type="button" data-testid="btn-archive"
            :disabled="busy === 'archive'" @click="doArchive">
            档案员归档签认（核对影像与提交人）
          </button>
        </div>
        <div v-if="latestSignoff" class="recon-box" data-testid="recon-box">
          <div><b>最近签认 {{ latestSignoff.code }}</b>（{{ latestSignoff.actor_name }} · {{ latestSignoff.submitted_at }}）</div>
          <div>核对影像 {{ latestSignoff.reconciliation?.photo_count ?? '—' }} 张；
            提交人分布 {{ JSON.stringify(latestSignoff.reconciliation?.by_submitter ?? {}) }}</div>
          <div v-if="latestSignoff.reconciliation?.unposted_slips?.length" class="warn-text">
            签认时未同步收讫联：{{ latestSignoff.reconciliation.unposted_slips.map((x: any) => x.photo_code).join('、') }}（可补传后继续本轮）
          </div>
        </div>
        <div class="table-scroll compact">
          <table class="data-table" data-testid="archive-table">
            <thead><tr><th>原归档号</th><th>轮次</th><th>影像数</th><th>提交人</th><th>归档时间</th><th>读取</th></tr></thead>
            <tbody>
              <tr v-for="a in archives" :key="a.archive_no" :data-testid="`archive-row-${a.archive_no}`">
                <td><strong>{{ a.archive_no }}</strong></td><td>{{ a.round_code }}</td>
                <td>{{ a.photo_count }}</td>
                <td>{{ JSON.stringify(a.submitters) }}</td><td class="nowrap">{{ a.archived_at }}</td>
                <td><button class="link" type="button" :data-testid="`btn-view-archive-${a.archive_no}`"
                  @click="openArchive(a.archive_no)">按原号读取</button></td>
              </tr>
            </tbody>
          </table>
        </div>
        <form class="archive-lookup" @submit.prevent="openArchive(archiveNoInput)">
          <input v-model="archiveNoInput" data-testid="archive-no-input" placeholder="输入原归档号，如 DA-I8-R0-01" />
          <button class="btn" type="submit" data-testid="btn-lookup-archive">读取归档快照</button>
        </form>
      </section>
    </div>

    <footer class="page-foot">
      <span>数据来自 FastAPI 影像归属交接领域服务；所有写操作幂等且按补证项鉴权</span>
      <span v-if="board?.round?.archive_no">本轮已归档：{{ board.round.archive_no }}（只读）</span>
    </footer>

    <!-- 归档快照只读弹窗 -->
    <div v-if="archiveViewer" class="modal-backdrop" data-testid="archive-modal" @click.self="closeArchive">
      <div class="modal archive-modal">
        <h3>归档快照 · {{ archiveViewer.archive_no }} <span class="badge badge-green">只读</span></h3>
        <p class="hint">{{ archiveViewer.title }}｜归档人 {{ archiveViewer.archived_by_name }}｜{{ archiveViewer.archived_at }}</p>
        <div class="table-scroll">
          <table class="data-table" data-testid="archive-snapshot-table">
            <thead><tr><th>照片</th><th>补证项</th><th>种类</th><th>当时上传人</th><th>待核状态</th><th>收讫联</th></tr></thead>
            <tbody>
              <tr v-for="p in archiveViewer.snapshot?.photos ?? []" :key="p.code">
                <td>{{ p.code }}</td><td>{{ p.item_code }}</td><td>{{ p.kind }}</td>
                <td>{{ p.uploader_name }}（{{ p.uploader_actor }}）</td>
                <td>{{ p.check_status }}</td><td>{{ p.posting_code ?? '—' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <p class="hint">
          归档核对：影像 {{ archiveViewer.snapshot?.reconciliation?.photo_count }} 张，
          提交人 {{ JSON.stringify(archiveViewer.snapshot?.reconciliation?.by_submitter) }}。
          归档后只能按原归档号读取当时文件，任何入口的后续操作都不改写本快照。
        </p>
        <div class="page-actions">
          <button class="btn primary" type="button" data-testid="close-archive-modal" @click="closeArchive">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'

import {
  archiveRound,
  createHandover,
  genericAction,
  genericCreate,
  getArchive,
  getBoard,
  postSlip,
  receiveOriginal,
  registerPhoto,
  submitSignoff,
  type Board,
  type WorkflowResult,
} from '@/api/handover'
import { ACTOR_STORAGE_KEY } from '@/api/client'

const ACTORS = [
  { id: 'archivist', name: '档案员' },
  { id: 'A', name: '监理A' },
  { id: 'B', name: '监理B' },
  { id: 'intake', name: '影像收件台' },
]

const actor = ref<string>(window.localStorage.getItem(ACTOR_STORAGE_KEY) || 'A')
const board = ref<Board | null>(null)
const loading = ref(false)
const loadError = ref('')
const busy = ref('')
const notice = ref<{ kind: 'ok' | 'err'; text: string } | null>(null)
const slipNo = reactive<Record<string, string>>({})
const archiveNoInput = ref('DA-I8-R0-01')
const archiveViewer = ref<Record<string, any> | null>(null)

const handoverForm = reactive({
  item_code: 'BX-I8-01',
  from_actor: 'A',
  to_actor: 'B',
  reason: '',
})
const photoForm = reactive({
  item_code: 'BX-I8-01',
  code: '',
  kind: '原件',
  description: '',
  file_ref: '',
})

const photos = computed(() => board.value?.todo.photos ?? [])
const items = computed(() => board.value?.items ?? [])
const handovers = computed(() => board.value?.handovers ?? [])
const receipts = computed(() => board.value?.receipts ?? [])
const signoffs = computed(() => board.value?.signoffs ?? [])
const archives = computed(() => board.value?.archives ?? [])
const latestSignoff = computed(() => signoffs.value[signoffs.value.length - 1] ?? null)

const stats = computed(() => ({
  photos: photos.value.length,
  pendingCheck: photos.value.filter((p) => p.check_status === '待核').length,
  sealed: receipts.value.filter((r) => r.receipt_status === '已核收封存').length,
  posted: (board.value?.postings ?? []).length,
  handovers: handovers.value.length,
  archiveNo: board.value?.round?.archive_no ?? '',
}))

function actorName(id: string): string {
  return ACTORS.find((a) => a.id === id)?.name ?? id
}

function sourceLabel(source: string): string {
  return ({ handover: '交接台登记', photo_log: '现场影像入口', inspection: '工序验收入口' } as Record<string, string>)[source] ?? source
}

function setActor(id: string) {
  actor.value = id
  try {
    window.localStorage.setItem(ACTOR_STORAGE_KEY, id)
  } catch {
    /* 隐私模式下忽略 */
  }
  notice.value = null
}

function flash(res: WorkflowResult) {
  notice.value = {
    kind: res.ok ? 'ok' : 'err',
    text: res.message || (res.ok ? '操作完成' : '操作被拒绝'),
  }
}

async function reload() {
  loading.value = true
  loadError.value = ''
  try {
    board.value = await getBoard('I8')
  } catch (error) {
    loadError.value = error instanceof Error ? error.message : '看板读取失败'
  } finally {
    loading.value = false
  }
}

async function withBusy(key: string, fn: () => Promise<WorkflowResult | void>): Promise<void> {
  busy.value = key
  try {
    const res = await fn()
    if (res && typeof res === 'object' && 'ok' in res) flash(res as WorkflowResult)
    await reload()
  } catch (error) {
    notice.value = { kind: 'err', text: error instanceof Error ? error.message : '操作失败' }
  } finally {
    busy.value = ''
  }
}

async function doHandover() {
  await withBusy('handover', () =>
    createHandover({
      actor: actor.value,
      item_code: handoverForm.item_code,
      to_actor: handoverForm.to_actor,
      from_actor: handoverForm.from_actor || undefined,
      reason: handoverForm.reason,
    }),
  )
}

async function submitCanonical() {
  if (!photoForm.description.trim()) {
    notice.value = { kind: 'err', text: '请填写影像描述' }
    return
  }
  await withBusy('photo', () =>
    registerPhoto({
      actor: actor.value,
      item_code: photoForm.item_code,
      code: photoForm.code.trim() || undefined,
      kind: photoForm.kind,
      description: photoForm.description,
      file_ref: photoForm.file_ref,
    }),
  )
}

function today(): string {
  return new Date().toISOString().slice(0, 10)
}

async function submitVia(moduleKey: 'photo_log' | 'inspection') {
  const code = photoForm.code.trim()
  const linkage = {
    工序编号: 'I8',
    补证轮次: board.value?.round?.code ?? 'I8-R1',
    补证项编号: photoForm.item_code,
    影像编号: code || '',
  }
  const values: Record<string, string> =
    moduleKey === 'photo_log'
      ? {
          拍摄日期: today(),
          拍摄部位: `I8 / ${photoForm.item_code}`,
          影像描述: photoForm.description || `经现场影像入口提交 ${code || '新照片'}`,
          存储位置: photoForm.file_ref || `影像库/2026-12/I8/${code || 'new'}.jpg`,
          ...(code ? { 登记编号: code } : {}),
          ...linkage,
        }
      : {
          工序名称: 'I8 主体结构钢筋工序',
          验收日期: today(),
          验收结果: '本轮补证',
          影像描述: photoForm.description || `经工序验收入口提交 ${code || '新照片'}`,
          ...linkage,
        }
  await withBusy(`generic-${moduleKey}`, () => genericCreate(moduleKey, actor.value, values))
}

async function doReceive(code: string) {
  await withBusy(`receive-${code}`, () => receiveOriginal({ actor: actor.value, photo_code: code }))
}

async function doSlip(code: string) {
  await withBusy(`slip-${code}`, () =>
    postSlip({ actor: actor.value, photo_code: code, slip_no: slipNo[code]?.trim() || undefined }),
  )
}

async function doSignoff() {
  await withBusy('signoff', () => submitSignoff(actor.value, '影像归属交接台提交本轮签认'))
}

async function doArchive() {
  await withBusy('archive', () => archiveRound(actor.value))
}

async function openArchive(no: string) {
  const archiveNo = no?.trim()
  if (!archiveNo) return
  try {
    archiveViewer.value = await getArchive(archiveNo)
  } catch (error) {
    notice.value = { kind: 'err', text: error instanceof Error ? error.message : '归档读取失败' }
  }
}

function closeArchive() {
  archiveViewer.value = null
}

onMounted(reload)
</script>

<style scoped>
.actor-switch { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.actor-label { font-size: 12px; color: var(--muted); }
.actor-btn { min-height: 32px; padding: 4px 12px; font-size: 13px; }
.notice { border-radius: 8px; padding: 10px 14px; margin: 10px 0; font-size: 13px; border: 1px solid; }
.notice.ok { background: #ecfdf3; border-color: #86efac; color: #166534; }
.notice.err { background: #fef3f2; border-color: #fda29b; color: #b42318; }
.panel { background: #fff; border: 1px solid var(--border); border-radius: 12px; padding: 16px; margin-bottom: 16px; min-width: 0; }
.panel-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; margin-bottom: 8px; }
.panel-head h3 { margin: 0; font-size: 16px; }
.hint { font-size: 12.5px; color: var(--muted); line-height: 1.7; margin: 6px 0 12px; }
.grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(420px, 1fr)); gap: 16px; align-items: start; }
.work-form { display: flex; flex-direction: column; gap: 4px; margin-bottom: 12px; }
.form-row { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; }
.work-form select, .archive-lookup input, .slip-input {
  width: 100%; border: 1px solid #9eafa4; border-radius: 6px; padding: 8px; font: inherit; font-size: 13px; background: #fff;
}
.entry-actions { display: flex; gap: 8px; flex-wrap: wrap; margin-top: 6px; }
.entry-actions .btn { min-height: 38px; font-size: 13px; }
.table-scroll.compact { max-height: 320px; overflow-y: auto; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-green { background: #e6f4ea; color: #1e6b3a; }
.badge-blue { background: #e8f0fe; color: #174ea6; }
.badge-amber { background: #fef3c7; color: #92400e; }
.muted { color: var(--muted); }
.tiny { font-size: 11px; line-height: 1.5; }
.nowrap { white-space: nowrap; }
.ok-text { color: #166534; font-weight: 600; }
.warn-text { color: #92400e; font-size: 12.5px; margin-top: 6px; }
.action-line { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
.recon-box { background: #f6f8fb; border: 1px dashed var(--border); border-radius: 8px; padding: 10px 12px; font-size: 12.5px; line-height: 1.8; margin-bottom: 12px; }
.archive-lookup { display: flex; gap: 8px; margin-top: 12px; }
.archive-lookup input { flex: 1; }
.archive-modal { width: min(900px, 100%); }
.stat-value.small { font-size: 15px; word-break: break-all; }
@media (max-width: 720px) {
  .grid-2 { grid-template-columns: 1fr; }
  .form-row { grid-template-columns: 1fr; }
}
</style>
