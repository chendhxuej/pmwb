<template>
  <div class="mi-page">
    <PageHeader title="市场资讯" subtitle="政策 · 规划 · 指标 · 宣传｜只收商客/政企市场，外省经验供对标｜原文可溯源，AI 不生成事实">
      <template #actions>
        <el-button :loading="syncing" @click="doSync('incremental')">增量采集</el-button>
        <el-button :loading="syncing" @click="doFullSync">首次/全量采集</el-button>
        <el-button :loading="rescreening" @click="doRescreen">按新口径重筛存量</el-button>
        <el-button type="primary" @click="openCreate">手工录入</el-button>
      </template>
    </PageHeader>

    <div class="mi-stat-row">
      <div class="mi-stat" v-for="c in meta.categories" :key="c.code" :class="{ active: filter.category === c.code }" @click="pickCategory(c.code)">
        <div class="mi-stat__num">{{ stats[c.code] || 0 }}</div>
        <div class="mi-stat__label">{{ c.name }}</div>
      </div>
      <div class="mi-stat" :class="{ active: filter.category === 'all' }" @click="pickCategory('all')">
        <div class="mi-stat__num">{{ stats.total || 0 }}</div>
        <div class="mi-stat__label">全部</div>
      </div>
    </div>

    <div class="mi-sync-bar" v-if="syncStatus">
      <span>在用 <b>{{ stats.total || 0 }}</b> 条 · 库内原始 {{ syncStatus.total }} 条（含已排除噪音，可切「已排除」回看）· 已抓全文 {{ syncStatus.with_detail }} 条</span>
      <span v-if="syncStatus.latest_publish_date">最新发布日期 {{ syncStatus.latest_publish_date }}</span>
      <span v-if="syncStatus.last_captured_at">最近采集 {{ syncStatus.last_captured_at.replace('T', ' ').slice(0, 19) }}</span>
    </div>

    <el-card class="mi-filter-card" shadow="never">
      <el-form :inline="true" size="small">
        <el-form-item label="关键词">
          <el-input v-model="filter.keyword" placeholder="标题 / 摘要 / 来源" clearable style="width: 220px" @keyup.enter="reload" />
        </el-form-item>
        <el-form-item label="层级">
          <el-select v-model="filter.org_level" style="width: 120px">
            <el-option label="全部" value="all" />
            <el-option v-for="o in meta.org_levels" :key="o.code" :label="o.name" :value="o.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="条线">
          <el-select v-model="filter.biz_line" style="width: 120px">
            <el-option label="全部" value="all" />
            <el-option v-for="b in meta.biz_lines" :key="b.code" :label="b.name" :value="b.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="状态">
          <el-select v-model="filter.status" style="width: 130px">
            <el-option label="在用（默认）" value="active" />
            <el-option label="全部" value="all" />
            <el-option v-for="s in meta.process_status" :key="s.code" :label="s.name" :value="s.code" />
          </el-select>
        </el-form-item>
        <el-form-item>
          <el-checkbox v-model="filter.starred" @change="reload">只看星标</el-checkbox>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="reload">查询</el-button>
          <el-button @click="resetFilter">重置</el-button>
        </el-form-item>
      </el-form>
    </el-card>

    <el-card class="mi-list-card" shadow="never" v-loading="loading">
      <el-table :data="rows" row-key="id" @row-click="openDetail" style="width: 100%">
        <el-table-column width="44">
          <template #default="{ row }">
            <el-button link :type="row.is_starred ? 'warning' : 'info'" @click.stop="toggleStar(row)">
              {{ row.is_starred ? '★' : '☆' }}
            </el-button>
          </template>
        </el-table-column>
        <el-table-column label="标题" min-width="380">
          <template #default="{ row }">
            <div class="mi-title">{{ row.title }}</div>
            <div class="mi-sub" v-if="row.summary">{{ row.summary.slice(0, 90) }}...</div>
          </template>
        </el-table-column>
        <el-table-column label="分类" width="100">
          <template #default="{ row }"><el-tag size="small" :type="tagType(row.category)">{{ catName(row.category) }}</el-tag></template>
        </el-table-column>
        <el-table-column label="层级" width="100">
          <template #default="{ row }">
            <el-tag v-if="row.org_level === 'other_province'" size="small" type="warning">{{ orgName(row.org_level) }}</el-tag>
            <span v-else>{{ orgName(row.org_level) }}</span>
          </template>
        </el-table-column>
        <el-table-column label="条线" width="90">
          <template #default="{ row }">{{ bizName(row.biz_line) }}</template>
        </el-table-column>
        <el-table-column label="来源" min-width="150">
          <template #default="{ row }">{{ row.source_name || originName(row.origin) }}</template>
        </el-table-column>
        <el-table-column label="发布日期" width="110">
          <template #default="{ row }">{{ row.publish_date || '—' }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">{{ statusName(row.process_status) }}</template>
        </el-table-column>
      </el-table>
      <div class="mi-pager">
        <el-pagination background layout="total, sizes, prev, pager, next" :total="total" v-model:current-page="filter.page" v-model:page-size="filter.page_size" :page-sizes="[20, 50, 100]" @current-change="load" @size-change="reload" />
      </div>
    </el-card>

    <!-- 详情抽屉：原文与 AI 整理分区，事实永远优先 -->
    <el-drawer v-model="detailVisible" size="62%" :with-header="false">
      <div class="mi-detail" v-if="detail">
        <div class="mi-detail__head">
          <h2>{{ detail.title }}</h2>
          <div class="mi-detail__meta">
            <el-tag size="small" :type="tagType(detail.category)">{{ catName(detail.category) }}</el-tag>
            <span>{{ orgName(detail.org_level) }} · {{ bizName(detail.biz_line) }}</span>
            <span v-if="detail.publish_date">发布日期 {{ detail.publish_date }}</span>
            <span>来源 {{ detail.source_name || originName(detail.origin) }}</span>
          </div>
          <div class="mi-detail__actions">
            <el-button v-if="detail.source_url" link type="primary" @click="openSource(detail.source_url)">打开原文 ↗</el-button>
            <el-button link type="primary" @click="startEdit">编辑</el-button>
            <el-button link type="danger" @click="removeItem">删除</el-button>
          </div>
        </div>

        <el-alert v-if="detail.quote" type="info" :closable="false" class="mi-quote">
          <template #title>关键原文（AI 加工依据，不得脱离此片段）</template>
          <div>{{ detail.quote }}</div>
        </el-alert>

        <el-alert v-if="detail.ai_summary" type="success" :closable="false" class="mi-ai">
          <template #title>AI 整理摘要（仅供起草参考，非事实原文）</template>
          <div>{{ detail.ai_summary }}</div>
        </el-alert>

        <div class="mi-metrics" v-if="detail.category === 'metric' && (detail.metric_name || detail.target_value)">
          <div><span>指标</span><b>{{ detail.metric_name || '—' }}</b></div>
          <div><span>基线</span><b>{{ detail.baseline_value || '—' }}</b></div>
          <div><span>目标</span><b>{{ detail.target_value || '—' }}</b></div>
          <div><span>期限</span><b>{{ detail.target_period || '—' }}</b></div>
        </div>

        <div class="mi-detail__body">
          <h3>原文内容</h3>
          <div v-if="detail.raw_text" class="mi-raw">{{ detail.raw_text }}</div>
          <div v-else-if="detail.summary" class="mi-raw">{{ detail.summary }}</div>
          <el-empty v-else description="未抓全文（仅入库列表元数据）" />
        </div>
      </div>
    </el-drawer>

    <!-- 新增/编辑 -->
    <el-dialog v-model="formVisible" :title="editing ? '编辑资讯' : '手工录入资讯'" width="640px">
      <el-form :model="form" label-width="90px" size="small">
        <el-form-item label="标题" required><el-input v-model="form.title" /></el-form-item>
        <el-form-item label="分类">
          <el-select v-model="form.category"><el-option v-for="c in meta.categories" :key="c.code" :label="c.name" :value="c.code" /></el-select>
        </el-form-item>
        <el-form-item label="层级">
          <el-select v-model="form.org_level"><el-option v-for="o in meta.org_levels" :key="o.code" :label="o.name" :value="o.code" /></el-select>
        </el-form-item>
        <el-form-item label="条线">
          <el-select v-model="form.biz_line"><el-option v-for="b in meta.biz_lines" :key="b.code" :label="b.name" :value="b.code" /></el-select>
        </el-form-item>
        <el-form-item label="来源"><el-input v-model="form.source_name" placeholder="集团/省公司/部门/分公司" /></el-form-item>
        <el-form-item label="原文链接"><el-input v-model="form.source_url" placeholder="http://..." /></el-form-item>
        <el-form-item label="发布日期"><el-date-picker v-model="form.publish_date" type="date" value-format="YYYY-MM-DD" /></el-form-item>
        <el-form-item label="关键原文"><el-input v-model="form.quote" type="textarea" :rows="2" placeholder="用于 AI 加工的原文片段" /></el-form-item>
        <el-form-item label="正文/摘要"><el-input v-model="form.raw_text" type="textarea" :rows="5" /></el-form-item>
        <el-form-item label="指标名称"><el-input v-model="form.metric_name" /></el-form-item>
        <el-form-item label="基线/目标"><el-input v-model="form.baseline_value" style="width:45%" placeholder="基线" /> <el-input v-model="form.target_value" style="width:45%" placeholder="目标" /></el-form-item>
        <el-form-item label="目标期限"><el-input v-model="form.target_period" /></el-form-item>
        <el-form-item label="标签"><el-input v-model="form.tags" placeholder="逗号分隔" /></el-form-item>
        <el-form-item label="备注"><el-input v-model="form.note" type="textarea" :rows="2" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="saveForm">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import PageHeader from '@/components/Common/PageHeader.vue'
import {
  getMarketIntelMeta, getSyncStatus, runSync, runRescreen, listMarketIntel,
  getMarketIntel, createMarketIntel, updateMarketIntel, deleteMarketIntel,
} from '@/api/marketIntel.js'

const meta = ref({ categories: [], org_levels: [], biz_lines: [], process_status: [], origins: [] })
const rows = ref([])
const total = ref(0)
const stats = ref({})
const syncStatus = ref(null)
const loading = ref(false)
const syncing = ref(false)
const rescreening = ref(false)
const saving = ref(false)
const detailVisible = ref(false)
const detail = ref(null)
const formVisible = ref(false)
const editing = ref(false)
const editingId = ref(null)

const filter = reactive({ category: 'all', org_level: 'all', biz_line: 'all', status: 'active', keyword: '', starred: false, page: 1, page_size: 20 })
const form = reactive({ title: '', category: 'promo', org_level: 'province', biz_line: 'market', source_name: '', source_url: '', publish_date: '', quote: '', raw_text: '', metric_name: '', baseline_value: '', target_value: '', target_period: '', tags: '', note: '' })

const emptyForm = () => Object.assign(form, { title: '', category: 'promo', org_level: 'province', biz_line: 'market', source_name: '', source_url: '', publish_date: '', quote: '', raw_text: '', metric_name: '', baseline_value: '', target_value: '', target_period: '', tags: '', note: '' })

const catName = (c) => meta.value.categories.find(x => x.code === c)?.name || c
const orgName = (c) => meta.value.org_levels.find(x => x.code === c)?.name || c
const bizName = (c) => meta.value.biz_lines.find(x => x.code === c)?.name || c
const statusName = (c) => meta.value.process_status.find(x => x.code === c)?.name || c
const originName = (c) => meta.value.origins.find(x => x.code === c)?.name || c
const tagType = (c) => ({ policy: 'danger', plan: 'warning', metric: 'success', promo: 'info' })[c] || 'info'

async function loadMeta() {
  meta.value = await getMarketIntelMeta()
}
async function loadStatus() {
  syncStatus.value = await getSyncStatus()
}
async function load() {
  loading.value = true
  try {
    const r = await listMarketIntel({ ...filter })
    rows.value = r.items || []
    total.value = r.total || 0
    stats.value = r.stats || {}
  } finally {
    loading.value = false
  }
}
function reload() { filter.page = 1; load() }
function resetFilter() { Object.assign(filter, { category: 'all', org_level: 'all', biz_line: 'all', status: 'active', keyword: '', starred: false, page: 1 }); load() }
function pickCategory(code) { filter.category = code; reload() }

async function doSync(mode) {
  syncing.value = true
  try {
    const r = await runSync({ mode, with_detail: true, detail_limit: 200 })
    ElMessage.success(`采集完成：新增 ${r.created} 条，命中 ${r.hit} 条，抓全文 ${r.detail_fetched} 条`)
    if (r.errors?.length) ElMessage.warning(`部分失败 ${r.errors.length} 项，详见控制台`)
    if (r.errors?.length) console.warn('[market-intel sync]', r.errors)
    await Promise.all([load(), loadStatus()])
  } finally {
    syncing.value = false
  }
}
function doFullSync() {
  ElMessageBox.confirm('首次/全量采集会分页扫描 OA 新闻列表（约 5.7 万条元数据），可能耗时数分钟。是否继续？', '确认全量采集', { type: 'warning' })
    .then(() => doSync('full')).catch(() => {})
}
async function doRescreen() {
  try {
    await ElMessageBox.confirm('按新口径（三级栏目白名单 + 商客/政企主题词 + 外省对标）重筛全部存量。保留所有行与原文，只重新打标；预计数分钟。是否继续？', '确认重筛存量', { type: 'warning' })
  } catch { return }
  rescreening.value = true
  try {
    const r = await runRescreen({})
    ElMessage.success(`重筛完成：扫描 ${r.scanned} 条 · 新排除 ${r.to_irrelevant} 条 · 新入选 ${r.to_relevant} 条`)
    if (r.errors?.length) { ElMessage.warning(`部分失败 ${r.errors.length} 项`); console.warn('[market-intel rescreen]', r.errors) }
    await Promise.all([load(), loadStatus()])
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || e?.message || '重筛失败')
  } finally {
    rescreening.value = false
  }
}

async function openDetail(row) {
  detail.value = await getMarketIntel(row.id)
  detailVisible.value = true
}
function openSource(url) {
  if (!/^https?:\/\//i.test(url || '')) { ElMessage.warning('仅支持 http/https 原文链接'); return }
  window.open(url, '_blank', 'noopener,noreferrer')
}
async function toggleStar(row) {
  await updateMarketIntel(row.id, { is_starred: !row.is_starred })
  row.is_starred = !row.is_starred
}
function openCreate() { editing.value = false; editingId.value = null; emptyForm(); formVisible.value = true }
function startEdit() {
  const d = detail.value
  editing.value = true; editingId.value = d.id
  Object.assign(form, {
    title: d.title, category: d.category, org_level: d.org_level, biz_line: d.biz_line,
    source_name: d.source_name || '', source_url: d.source_url || '', publish_date: d.publish_date || '',
    quote: d.quote || '', raw_text: d.raw_text || '', metric_name: d.metric_name || '',
    baseline_value: d.baseline_value || '', target_value: d.target_value || '', target_period: d.target_period || '',
    tags: d.tags || '', note: d.note || '',
  })
  formVisible.value = true
}
async function saveForm() {
  if (!form.title?.trim()) { ElMessage.warning('请填写标题'); return }
  saving.value = true
  try {
    const payload = { ...form }
    if (!payload.publish_date) delete payload.publish_date
    // 未抓全文的记录不得把摘要写成原文：正文为空时不提交该字段
    if (!editing.value && !payload.raw_text) delete payload.raw_text
    if (editing.value) await updateMarketIntel(editingId.value, payload)
    else await createMarketIntel(payload)
    ElMessage.success('已保存')
    formVisible.value = false
    await Promise.all([load(), loadStatus()])
  } catch (e) {
    ElMessage.error(e?.response?.data?.message || e?.message || '保存失败')
  } finally {
    saving.value = false
  }
}
async function removeItem() {
  await ElMessageBox.confirm('确认删除这条资讯？原文快照不会被删除。', '提示', { type: 'warning' })
  await deleteMarketIntel(detail.value.id)
  detailVisible.value = false
  ElMessage.success('已删除')
  await Promise.all([load(), loadStatus()])
}

onMounted(async () => { await Promise.all([loadMeta(), load(), loadStatus()]) })
</script>

<style scoped>
.mi-page { padding: 4px 2px 20px; }
.mi-stat-row { display: flex; gap: 12px; margin-bottom: 14px; flex-wrap: wrap; }
.mi-stat { flex: 1; min-width: 110px; border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px; cursor: pointer; background: var(--surface); transition: .18s; }
.mi-stat:hover, .mi-stat.active { border-color: var(--accent); box-shadow: var(--shadow-card); }
.mi-stat__num { font-size: 22px; font-weight: 600; color: var(--text-primary); }
.mi-stat__label { font-size: 12px; color: var(--text-secondary); margin-top: 2px; }
.mi-sync-bar { display: flex; gap: 20px; font-size: 12px; color: var(--text-secondary); margin-bottom: 12px; flex-wrap: wrap; }
.mi-filter-card, .mi-list-card { border-radius: 12px; }
.mi-title { font-weight: 500; color: var(--text-primary); }
.mi-sub { font-size: 12px; color: var(--text-secondary); margin-top: 3px; }
.mi-pager { display: flex; justify-content: flex-end; margin-top: 14px; }
.mi-detail__head h2 { margin: 0 0 10px; font-size: 18px; line-height: 1.45; }
.mi-detail__meta { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 12px; color: var(--text-secondary); }
.mi-detail__actions { margin: 14px 0; display: flex; gap: 8px; }
.mi-quote, .mi-ai { margin-bottom: 14px; }
.mi-metrics { display: flex; gap: 16px; padding: 12px 16px; border: 1px solid var(--border); border-radius: 10px; margin-bottom: 14px; flex-wrap: wrap; }
.mi-metrics div { display: flex; flex-direction: column; gap: 4px; }
.mi-metrics span { font-size: 12px; color: var(--text-secondary); }
.mi-metrics b { font-size: 14px; }
.mi-detail__body h3 { font-size: 14px; margin: 16px 0 8px; }
.mi-raw { white-space: pre-wrap; line-height: 1.8; font-size: 14px; color: var(--text-primary); }
</style>
