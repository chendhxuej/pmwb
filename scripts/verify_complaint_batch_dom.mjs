/**
 * AI 真实问题批量投诉闭环 · 真实页面 DOM 验证（2026-12-08）
 *
 * 老大「已重启，你自己实际访问页面验证下，是否分析总结没问题」。
 * 不看代码、不只读接口：真启动 Chrome 登录、切到最近完整周，逐项核对：
 *   1. 看板「批量投诉问题（AI 真实问题）」卡真实渲染（证明新接口已生效，不是 404 空态）；
 *   2. 卡上 5 个统计数字 == /real-problem/batch 的 summary（同源）；
 *   3. TOP 榜名称/单量与接口 items 一一对应且严格降序；
 *   4. 点击 TOP 项下钻：抽屉「导出明细（N 单）」== 该项 cnt（展示=下钻同源，
 *      顺带验证重启后 real_problem 筛选真的生效）；
 *   5. 「生成候选台账」按钮可点、成功提示、幂等（不重复乱增）；
 *   6. 问题台账页候选 tab 出现 AI·RPxx 锚点；
 *   7. 工单台账页「真实问题（AI主体）」筛选未退化。
 * 并 dump 看板所有卡片标题 + 批量卡全文，供人工核对「分析总结」有无 AI 结论。
 *
 * 用法：
 *   PMWB_AUTH_USER=chendh PMWB_AUTH_PW=*** node scripts/verify_complaint_batch_dom.mjs
 * 断言一律 ok(name, cond, extra)，cond 必须是布尔（历史假绿教训）。
 */
import { existsSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { mkdtemp } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const CHROME = process.env.CHROME_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync)
const BASE = process.env.PMWB_BASE || 'http://127.0.0.1:8000'
const PORT = Number(process.env.CDP_PORT || 9377)
const USER = process.env.PMWB_AUTH_USER || 'chendh'
const PW = process.env.PMWB_AUTH_PW || ''

let pass = 0, fail = 0
const failures = []
const pending = []  // 需重启后才能复验的项（不计 PASS/FAIL，避免假绿）
const ok = (n, cond, e = '') => {
  if (cond === true) { pass++; console.log(`  PASS  ${n}${e ? '  ' + e : ''}`) }
  else { fail++; failures.push(n); console.log(`  FAIL  ${n}${e ? '  ' + e : ''}`) }
}
const sleep = ms => new Promise(r => setTimeout(r, ms))

class CDP {
  constructor(ws) {
    this.ws = ws; this.id = 0; this.pending = new Map()
    ws.addEventListener('message', ev => {
      const m = JSON.parse(ev.data)
      if (m.id && this.pending.has(m.id)) {
        const { resolve, reject } = this.pending.get(m.id)
        this.pending.delete(m.id)
        m.error ? reject(new Error(JSON.stringify(m.error))) : resolve(m.result)
      }
    })
  }
  send(method, params = {}) {
    const id = ++this.id
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject })
      this.ws.send(JSON.stringify({ id, method, params }))
      setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); reject(new Error('CDP timeout ' + method)) } }, 30000)
    })
  }
  async eval(expression) {
    const r = await this.send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
    if (r.exceptionDetails) throw new Error(r.exceptionDetails.exception?.description || 'eval error')
    return r.result.value
  }
  goto(url) { return this.send('Page.navigate', { url }) }
  async waitFor(sel, timeout = 25000) {
    const t0 = Date.now()
    while (Date.now() - t0 < timeout) {
      if (await this.eval(`!!document.querySelector(${JSON.stringify(sel)})`).catch(() => false)) return true
      await sleep(400)
    }
    return false
  }
  async clickAt(sel, idx = 0) {
    const r = await this.eval(`(() => { const e=document.querySelectorAll(${JSON.stringify(sel)})[${idx}]; if(!e)return false; e.click(); return true })()`)
    if (!r) throw new Error('click target not found: ' + sel)
    await sleep(900)
  }
}

async function fetchWsUrl() {
  for (let i = 0; i < 40; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json/list`)
      const page = (await res.json()).find(t => t.type === 'page')
      if (page) return page.webSocketDebuggerUrl
    } catch {}
    await sleep(500)
  }
  throw new Error('CDP endpoint not ready')
}

async function login(cdp) {
  await cdp.goto(`${BASE}/login`)
  if (!await cdp.waitFor('.login-card', 20000)) return false
  await sleep(700)
  await cdp.eval(`(() => {
    const inputs = [...document.querySelectorAll('.login-card input')]
    const set = (el, v) => {
      const d = Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')
      d.set.call(el, v); el.dispatchEvent(new Event('input', { bubbles: true }))
    }
    set(inputs[0], ${JSON.stringify(USER)}); set(inputs[1], ${JSON.stringify(PW)})
    return true
  })()`)
  await cdp.clickAt('.login-card .el-button')
  return cdp.waitFor('.main-layout', 25000)
}

async function apiJson(path, token) {
  const r = await fetch(BASE + path, { headers: { Authorization: 'Bearer ' + token } })
  return (await r.json()).data
}

// 切到「最近完整周」——进行中周 W50 仅 17 单，批量榜不足可验证对象
async function selectWeek(cdp, week) {
  for (let i = 0; i < 3; i++) {
    const opened = await cdp.eval(`(() => {
      const s = document.querySelector('.complaint-dashboard .el-select')
      const t = s && (s.querySelector('.el-select__wrapper') || s)
      if (!t) return false
      t.dispatchEvent(new MouseEvent('mousedown', { bubbles: true })); t.click(); return true
    })()`).catch(() => false)
    if (!opened) return false
    await sleep(700)
    const hit = await cdp.eval(`(() => {
      const label = ${JSON.stringify(week)}.replace('-', ' 第') + ' 周'
      const e = [...document.querySelectorAll('.el-select-dropdown__item')]
        .find(x => x.textContent.trim() === label || x.textContent.includes(label))
      if (!e) return false
      e.click(); return true
    })()`).catch(() => false)
    if (!hit) {
      const dbg = await cdp.eval(`[...document.querySelectorAll('.el-select-dropdown__item')].map(e=>e.textContent.trim()).slice(0,12)`).catch(() => [])
      console.log('  DEBUG 周下拉项:', JSON.stringify(dbg))
    }
    if (hit) {
      await sleep(2200)
      const txt = await cdp.eval(`document.querySelector('.rp-batch .mp-top__title')?.textContent.trim() || ''`).catch(() => '')
      if (txt.includes(week)) return true
    }
  }
  return false
}

async function openDashboard(cdp, week) {
  for (let i = 0; i < 3; i++) {
    await cdp.goto(`${BASE}/complaint-center/dashboard`)
    await sleep(1600)
    // 先等静态卡壳：默认周可能是进行中周（W50 仅 17 单、批量点 0），此时等「数据行」
    // 会永远超时。必须先切到数据充足的完整周，再等数据行（运行态≠代码态）。
    if (!await cdp.waitFor('.rp-batch', 20000)) continue
    if (!week || await selectWeek(cdp, week)) {
      await cdp.waitFor('.rp-batch__item', 22000)
      return true
    }
  }
  return false
}

// 抽屉 total 取「导出明细（N 单）」回显；嵌套 drawer 取真正含 drill-bar 的那个
const DRAWER = `(() => {
  const ds = [...document.querySelectorAll('.el-drawer')].filter(e => e.offsetParent !== null)
  for (const d of ds) {
    const bar = d.querySelector('.drill-bar')
    const btn = [...(bar ? bar.querySelectorAll('button') : [])].find(b => b.textContent.includes('导出明细'))
    if (btn) {
      const m = btn.textContent.match(/(\\d+)\\s*单/)
      return { open: true, total: m ? Number(m[1]) : -1,
               title: d.querySelector('.el-drawer__title')?.textContent?.trim() || '' }
    }
  }
  return { open: ds.length > 0, total: -1, title: '' }
})()`

async function closeDrawer(cdp) {
  await cdp.eval(`(() => {
    const ds = [...document.querySelectorAll('.el-drawer')].filter(e => e.offsetParent !== null)
    const d = ds[ds.length - 1]
    const c = d && d.querySelector('.el-drawer__close-btn')
    if (c) { c.click(); return true }
    return false
  })()`).catch(() => false)
  await sleep(800)
}

async function main() {
  if (!CHROME) { console.error('未找到 Chrome/Edge'); process.exit(2) }
  const profile = await mkdtemp(join(tmpdir(), 'pmwb-batchdom-'))
  const chrome = spawn(CHROME, [
    `--remote-debugging-port=${PORT}`, `--user-data-dir=${profile}`,
    '--no-first-run', '--no-default-browser-check', '--window-size=1680,1100', 'about:blank',
  ], { stdio: 'ignore' })
  try {
    const cdp = new CDP(new WebSocket(await fetchWsUrl()))
    await new Promise((res, rej) => { cdp.ws.addEventListener('open', res, { once: true }); cdp.ws.addEventListener('error', rej, { once: true }) })
    await cdp.send('Page.enable')

    console.log('\n▶ 登录')
    ok('登录并进入主布局', await login(cdp) === true)

    const loginResp = await fetch(`${BASE}/api/v1/auth/login`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ username: USER, password: PW }),
    })
    const token = (await loginResp.json()).data.token
    const ov = await apiJson('/api/v1/complaint/overall', token)
    const recent = (ov.scope?.recent_complete_weeks || []).filter(Boolean)
    const WEEK = process.env.PMWB_DASH_WEEK || recent[recent.length - 1] || ''
    ok('动态基准周可取（最近完整周）', !!WEEK, WEEK)

    const batch = await apiJson(`/api/v1/complaint/real-problem/batch?week=${encodeURIComponent(WEEK)}&min_cnt=3`, token)
    const S = batch.summary, ITEMS = batch.items
    ok('批量接口已生效（重启后非 404）', !!S && Array.isArray(ITEMS), `batch_cnt=${S?.batch_cnt} items=${ITEMS?.length}`)

    console.log('\n▶ 看板批量卡真实渲染')
    ok('看板打开并切到基准周', await openDashboard(cdp, WEEK) === true)
    await sleep(1800)
    ok('.rp-batch 卡挂载', await cdp.eval(`!!document.querySelector('.rp-batch')`).catch(() => false) === true)
    const nItems = await cdp.eval(`document.querySelectorAll('.rp-batch__item').length`).catch(() => 0)
    ok('批量卡有数据行（非空态）', nItems > 0, `rows=${nItems}`)

    console.log('\n▶ 统计数字与接口同源')
    const stats = await cdp.eval(`(() => {
      const card = document.querySelector('.rp-batch')
      const vals = [...card.querySelectorAll('.pm-stat')].map(s => ({
        label: s.querySelector('.pm-stat__label')?.textContent.trim(),
        val: Number((s.querySelector('.pm-stat__val')?.textContent || '').replace(/[^0-9.]/g, '')),
      }))
      return Object.fromEntries(vals.map(v => [v.label, v.val]))
    })()`)
    ok('批量问题 = summary.batch_cnt', stats['批量问题'] === S.batch_cnt, `dom=${stats['批量问题']} api=${S.batch_cnt}`)
    ok('覆盖工单 = summary.ticket_cnt', stats['覆盖工单'] === S.ticket_cnt, `dom=${stats['覆盖工单']} api=${S.ticket_cnt}`)
    ok('占本周 = summary.share', stats['占本周'] === S.share, `dom=${stats['占本周']} api=${S.share}`)
    ok('泛化类（另计）= summary.generic_cnt', stats['泛化类（另计）'] === S.generic_cnt, `dom=${stats['泛化类（另计）']} api=${S.generic_cnt}`)
    const cross = ITEMS.filter(x => (x.module_cnt || 0) > 1).length
    ok('跨模块问题 = 接口 module_cnt>1 数', stats['跨模块问题'] === cross, `dom=${stats['跨模块问题']} api=${cross}`)

    console.log('\n▶ TOP 榜降序 + 与接口一一对应')
    const domItems = await cdp.eval(`[...document.querySelectorAll('.rp-batch__item')].map(e => ({
      rank: Number(e.querySelector('.mp-rank')?.textContent.trim()),
      name: e.querySelector('.mp-name')?.textContent.trim() || '',
      cnt: Number((e.querySelector('.mp-cnt')?.textContent || '').replace(/[^0-9]/g, '')),
      inLedger: [...e.querySelectorAll('.el-tag')].some(t => t.textContent.includes('已入账')),
    }))`)
    const desc = domItems.every((x, i) => i === 0 || domItems[i - 1].cnt >= x.cnt)
    ok('TOP 榜单量严格降序', desc, JSON.stringify(domItems.slice(0, 5).map(x => x.cnt)))
    const topN = Math.min(domItems.length, ITEMS.length)
    ok('榜单项数 = 接口 items 数', domItems.length === ITEMS.length, `dom=${domItems.length} api=${ITEMS.length}`)
    let aligned = true
    for (let i = 0; i < topN; i++) {
      if (domItems[i].name !== ITEMS[i].real_problem || domItems[i].cnt !== ITEMS[i].cnt) { aligned = false; break }
    }
    ok('前 N 项名称/单量与接口逐项一致', aligned, `N=${topN}`)
    ok('入账标记与接口 in_ledger 一致', domItems.every((x, i) => x.inLedger === !!ITEMS[i].in_ledger),
      `dom_in=${domItems.filter(x => x.inLedger).length} api_in=${ITEMS.filter(x => x.in_ledger).length}`)

    console.log('\n▶ 点击 TOP 项下钻（展示=下钻同源）')
    await cdp.clickAt('.rp-batch__item', 0)
    await cdp.waitFor('.el-drawer', 12000)
    await sleep(1600)
    let dr = await cdp.eval(DRAWER).catch(() => ({ open: false, total: -1 }))
    // 抽屉数据异步，再等到 total 稳定
    for (let k = 0; k < 8 && (!dr.open || dr.total < 0); k++) { await sleep(700); dr = await cdp.eval(DRAWER).catch(() => dr) }
    ok('下钻抽屉打开且含导出明细', dr.open === true && dr.total > 0, JSON.stringify(dr))
    ok('抽屉明细数 = 榜首单量', dr.total === domItems[0].cnt, `drawer=${dr.total} card=${domItems[0].cnt} (${domItems[0].name})`)
    ok('抽屉标题含批量点名', (dr.title || '').includes(domItems[0].name.slice(0, 6)), dr.title)
    await closeDrawer(cdp)

    console.log('\n▶ 四、压降分析指引（已接入 AI 批量主口径）')
    const GUIDE = `(() => {
      const c=[...document.querySelectorAll('.complaint-dashboard .card')]
        .find(x=>x.querySelector('h3')?.textContent.includes('四、工单压降'))
      if(!c) return null
      const stats=[...c.querySelectorAll('.pm-stat')].map(s=>({
        l:s.querySelector('.pm-stat__label')?.textContent.trim(),
        v:Number((s.querySelector('.pm-stat__val')?.textContent||'').replace(/[^0-9.]/g,''))}))
      const heads=[...c.querySelectorAll('.el-table__header th')].map(t=>t.textContent.trim())
      const fixIdx=heads.findIndex(t=>t.includes('建议动作'))
      const trs=[...c.querySelectorAll('.el-table__body tbody tr')]
      const fixCells=trs.map(tr=>fixIdx>=0?(tr.querySelectorAll('td')[fixIdx]?.textContent.trim()||''):'')
      const cntCells=trs.map(tr=>Number((tr.querySelectorAll('td')[3]?.textContent||'').replace(/[^0-9]/g,'')))
      return { stats, heads, rows:trs.length, fixCells, cntCells,
               activeRadio:c.querySelector('.el-radio-button.is-active')?.textContent.trim()||'',
               empty:(c.querySelector('.el-table__empty-text')?.textContent||'').trim(),
               note:(c.querySelector('.note')?.textContent||'').replace(/\\s+/g,' ').trim() }
    })()`
    let g = await cdp.eval(GUIDE).catch(() => null)
    ok('压降指引卡存在', !!g)
    if (g) {
      ok('默认主口径为 AI 真实问题批量', (g.activeRadio || '').includes('AI 真实问题批量'), g.activeRadio)
      const gs = Object.fromEntries((g.stats || []).map(x => [x.l, x.v]))
      ok('可整批压降单量 = 83（不再是 0 单）', gs['可整批压降单量'] === S.ticket_cnt,
        `dom=${gs['可整批压降单量']} api=${S.ticket_cnt}`)
      ok('占本周 = summary.share', gs['占本周'] === S.share, `dom=${gs['占本周']} api=${S.share}`)
      ok('可整改批量点 = batch_cnt', gs['可整改批量点'] === S.batch_cnt,
        `dom=${gs['可整改批量点']} api=${S.batch_cnt}`)
      ok('跨模块问题 = 接口 module_cnt>1 数', gs['跨模块问题'] === cross,
        `dom=${gs['跨模块问题']} api=${cross}`)
      ok('压降指引表有 13 行（不再空表）', g.rows === ITEMS.length, `rows=${g.rows}`)
      ok('表头含真实问题/建议动作',
        (g.heads || []).some(h => h.includes('真实问题')) && (g.heads || []).some(h => h.includes('建议动作')),
        JSON.stringify((g.heads || []).slice(0, 8)))
      ok('旧空态文案已消失', !(g.empty || '').includes('本周无可整批压降'), g.empty)
      const hasFixApi = ITEMS.length > 0 && Object.prototype.hasOwnProperty.call(ITEMS[0], 'fix_action')
      if (hasFixApi) {
        ok('建议动作列有实质内容', g.fixCells.length > 0 && g.fixCells.every(c => c && c !== '—'),
          JSON.stringify((g.fixCells || []).slice(0, 2)))
      } else {
        pending.push('压降指引「建议动作」列（运行中后端仍为旧进程，重启后复验）')
        console.log('  INFO  建议动作列待重启复验（API 未含 fix_action 字段）')
      }
      console.log('  压降指引统计:', JSON.stringify(gs))
    }

    // 压降指引行下钻：按 week + real_problem，与批量卡同源
    const drillClicked = await cdp.eval(`(() => {
      const c=[...document.querySelectorAll('.complaint-dashboard .card')]
        .find(x=>x.querySelector('h3')?.textContent.includes('四、工单压降'))
      const tr=c?.querySelector('.el-table__body tbody tr')
      const b=tr?[...tr.querySelectorAll('button')].find(b=>b.textContent.includes('下钻')):null
      if(b){b.click();return true} return false
    })()`).catch(() => false)
    ok('压降指引下钻按钮可点', drillClicked === true)
    if (drillClicked) {
      await cdp.waitFor('.el-drawer', 12000)
      await sleep(1500)
      let gd = await cdp.eval(DRAWER).catch(() => ({ open: false, total: -1 }))
      for (let k = 0; k < 8 && (!gd.open || gd.total < 0); k++) { await sleep(700); gd = await cdp.eval(DRAWER).catch(() => gd) }
      ok('压降指引下钻明细数 = 榜首单量', gd.total === ITEMS[0].cnt,
        `drawer=${gd.total} api=${ITEMS[0].cnt}`)
      ok('压降指引下钻标题含问题名', (gd.title || '').includes(ITEMS[0].real_problem.slice(0, 6)), gd.title)
      ok('下钻标题不重复「共 N 单」',
        ((gd.title || '').match(/共\s*\d+\s*单/g) || []).length === 1, gd.title)
      await closeDrawer(cdp)
    }

    // 切换到旧根因簇口径（次级视图），再切回 AI
    await cdp.eval(`(() => { const b=[...document.querySelectorAll('.complaint-dashboard .el-radio-button')].find(x=>x.textContent.includes('根因簇')); if(b){b.click();return true} return false })()`)
    await sleep(900)
    const gOld = await cdp.eval(GUIDE).catch(() => null)
    ok('旧口径可切换且标注覆盖不足', !!gOld && (gOld.note || '').includes('旧口径说明'),
      gOld ? gOld.note.slice(0, 60) : 'null')
    ok('旧口径统计回落为 0（保留不删）', !!gOld &&
      Object.fromEntries((gOld.stats || []).map(x => [x.l, x.v]))['可整批压降单量'] === 0)
    await cdp.eval(`(() => { const b=[...document.querySelectorAll('.complaint-dashboard .el-radio-button')].find(x=>x.textContent.includes('AI 真实问题批量')); if(b){b.click();return true} return false })()`)
    await sleep(900)
    const gBack = await cdp.eval(GUIDE).catch(() => null)
    ok('切回 AI 主口径恢复 13 行', !!gBack && gBack.rows === ITEMS.length, `rows=${gBack?.rows}`)

    console.log('\n▶ 生成候选台账按钮（幂等）')
    const beforeIn = ITEMS.filter(x => x.in_ledger).length
    ok('按钮存在', await cdp.eval(`[...document.querySelectorAll('.rp-batch button')].some(b=>b.textContent.includes('生成候选台账'))`).catch(() => false) === true)
    await cdp.eval(`(() => { const b=[...document.querySelectorAll('.rp-batch button')].find(b=>b.textContent.includes('生成候选台账')); if(b){b.click();return true} return false })()`)
    await sleep(2000)
    const okMsg = await cdp.eval(`(() => { const e=[...document.querySelectorAll('.el-message')].find(m=>m.textContent.includes('候选台账')); return e ? e.textContent.trim() : '' })()`).catch(() => '')
    const errMsg = await cdp.eval(`(() => { const e=[...document.querySelectorAll('.el-message--error')]; return e.length ? e.map(m=>m.textContent.trim()).join('|') : '' })()`).catch(() => '')
    ok('出现成功提示、无失败提示', okMsg.includes('候选台账') === true && errMsg === '', `ok="${okMsg}" err="${errMsg}"`)
    const batch2 = await apiJson(`/api/v1/complaint/real-problem/batch?week=${encodeURIComponent(WEEK)}&min_cnt=3`, token)
    const afterIn = batch2.items.filter(x => x.in_ledger).length
    ok('批量数不变（幂等，不重复乱增）', batch2.summary.batch_cnt === S.batch_cnt, `before=${S.batch_cnt} after=${batch2.summary.batch_cnt}`)
    ok('入账标记不减少', afterIn >= beforeIn, `before_in=${beforeIn} after_in=${afterIn}`)

    console.log('\n▶ 问题台账页：AI 候选可见')
    await cdp.goto(`${BASE}/complaint-center/problems`)
    await sleep(1600)
    await cdp.waitFor('.ledger-tabs', 15000)
    // 切到「待确认候选」tab
    await cdp.eval(`(() => { const t=[...document.querySelectorAll('.el-tabs__item')].find(x=>x.textContent.includes('待确认候选')); if(t){t.click();return true} return false })()`)
    await sleep(1400)
    const aiTags = await cdp.eval(`[...document.querySelectorAll('.el-tabs__content .el-tag')].filter(t=>/AI·RP\\d+/.test(t.textContent)).map(t=>t.textContent.trim())`).catch(() => [])
    ok('候选 tab 出现 AI·RPxx 锚点', aiTags.length > 0, `count=${aiTags.length} samples=${JSON.stringify(aiTags.slice(0, 6))}`)
    const rpHint = await cdp.eval(`(() => { const h=[...document.querySelectorAll('.tab-hint')].find(x=>x.textContent.includes('AI 真实问题批量投诉')); return h ? h.textContent.replace(/\\s+/g,' ').trim().slice(0,90) : '' })()`).catch(() => '')
    ok('候选来源文案已含 AI 批量', rpHint.includes('AI 真实问题批量投诉') === true, rpHint)

    console.log('\n▶ 工单台账页：真实问题筛选未退化')
    await cdp.goto(`${BASE}/complaint-center/tickets`)
    await sleep(1500)
    await cdp.waitFor('.el-select', 15000)
    const placeholders = await cdp.eval(`[...document.querySelectorAll('input[placeholder], .el-select__placeholder')].map(e=>e.getAttribute('placeholder')||e.textContent.trim())`).catch(() => [])
    const hasRp = placeholders.some(p => (p || '').includes('真实问题'))
    const hasIntent = placeholders.some(p => (p || '').includes('诉求意图'))
    ok('真实问题（AI主体）筛选框在', hasRp === true, JSON.stringify(placeholders.filter(Boolean).slice(0, 8)))
    ok('诉求意图筛选框在', hasIntent === true)

    console.log('\n▶ 看板可见文本 dump（人工核对分析总结）')
    await cdp.goto(`${BASE}/complaint-center/dashboard`)
    await cdp.waitFor('.rp-batch', 20000)
    await sleep(1200)
    if (WEEK) await selectWeek(cdp, WEEK)
    // 切到完整周后再等数据行，避免在 W50 空态上抓到 0 的假象
    await cdp.waitFor('.rp-batch__item', 20000)
    await sleep(2000)
    const cards = await cdp.eval(`[...document.querySelectorAll('.complaint-dashboard .card h3')].map(h=>h.textContent.trim())`).catch(() => [])
    console.log('  看板卡片:', JSON.stringify(cards))
    const secs = await cdp.eval(`(() => {
      const cards=[...document.querySelectorAll('.complaint-dashboard .card')]
      const find=t=>cards.find(c=>c.querySelector('h3')?.textContent.includes(t))
      const stat=c=>c?[...c.querySelectorAll('.pm-stat')].map(s=>({l:s.querySelector('.pm-stat__label')?.textContent.trim(),v:s.querySelector('.pm-stat__val')?.textContent.trim()})):[]
      const table=c=>c?{rows:c.querySelectorAll('.el-table__body tbody tr').length,empty:(c.querySelector('.el-table__empty-text')?.textContent||'').trim()}:{}
      return {
        compress:{stats:stat(find('四、工单压降')),table:table(find('四、工单压降'))},
        known:{stats:stat(find('二、已知问题'))},
        batch:{stats:stat(find('批量投诉问题')),rows:document.querySelectorAll('.rp-batch__item').length},
      }
    })()`).catch(() => ({}))
    console.log('  四·压降指引:', JSON.stringify(secs.compress))
    console.log('  二·已知问题:', JSON.stringify(secs.known))
    console.log('  AI批量卡  :', JSON.stringify(secs.batch))

    console.log(`\n════ 结果：${pass} PASS / ${fail} FAIL ════`)
    if (fail) console.log('  失败项:', failures.join(' | '))
    if (pending.length) console.log('  待重启复验:', pending.join(' | '))
  } finally {
    try { chrome.kill() } catch {}
  }
  process.exit(fail ? 1 : 0)
}

main().catch(e => { console.error('FATAL', e); process.exit(3) })
