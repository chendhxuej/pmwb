/**
 * 市场资讯模块 · 真实运行态 DOM 冒烟（2026-12-03）
 *
 * 验证：8010 新构建入口、路由可达、侧栏菜单、四分类统计卡、列表真实数据行、
 *       详情抽屉、增量采集按钮存在。API 走真实后端，不喂 fixture。
 *
 * 用法： node scripts/verify_market_intel_dom.mjs
 * 可覆盖： PMWB_BASE=http://127.0.0.1:8010  CDP_PORT=9383
 *
 * 铁律：ok(name, cond, extra)；断言必须能真失败。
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
const BASE = process.env.PMWB_BASE || 'http://127.0.0.1:8010'
const PORT = Number(process.env.CDP_PORT || 9383)

let pass = 0, fail = 0
const failures = []
const ok = (n, cond, e = '') => {
  if (cond) { pass++; console.log(`  PASS  ${n}${e ? '  ' + e : ''}`) }
  else { fail++; failures.push(n); console.log(`  FAIL  ${n}${e ? '  ' + e : ''}`) }
}
const sleep = ms => new Promise(r => setTimeout(r, ms))

class CDP {
  constructor(ws, onEvent) {
    this.ws = ws; this.id = 0; this.pending = new Map()
    ws.addEventListener('message', ev => {
      const msg = JSON.parse(ev.data)
      if (msg.id && this.pending.has(msg.id)) {
        const { res, rej } = this.pending.get(msg.id); this.pending.delete(msg.id)
        msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result)
      } else if (msg.method && onEvent) onEvent(msg)
    })
  }
  send(method, params = {}) {
    const id = ++this.id
    return new Promise((res, rej) => {
      this.pending.set(id, { res, rej })
      this.ws.send(JSON.stringify({ id, method, params }))
      setTimeout(() => { if (this.pending.has(id)) { this.pending.delete(id); rej(new Error('CDP timeout ' + method)) } }, 30000)
    })
  }
  goto(url) { return this.send('Page.navigate', { url }) }
  async eval(expr) {
    const r = await this.send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
    return r.result?.value
  }
}

async function fetchWsUrl() {
  for (let i = 0; i < 40; i++) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/list`)
      const list = await r.json()
      const page = list.find(x => x.type === 'page')
      if (page?.webSocketDebuggerUrl) return page.webSocketDebuggerUrl
    } catch {}
    await sleep(250)
  }
  throw new Error('CDP endpoint not ready')
}

let chrome, ws
try {
  if (!CHROME || !existsSync(CHROME)) throw new Error('未找到 Chrome/Edge')
  const userDataDir = await mkdtemp(join(tmpdir(), 'mi-dom-'))
  chrome = spawn(CHROME, [
    `--remote-debugging-port=${PORT}`, `--user-data-dir=${userDataDir}`,
    '--no-first-run', '--no-default-browser-check', '--headless=new',
    '--disable-gpu', '--no-sandbox', '--window-size=1440,900', 'about:blank',
  ], { stdio: 'ignore' })

  ws = new WebSocket(await fetchWsUrl())
  const cdp = new CDP(ws)
  await new Promise((res, rej) => {
    ws.addEventListener('open', res, { once: true })
    ws.addEventListener('error', rej, { once: true })
  })
  await cdp.send('Page.enable')
  await cdp.send('Runtime.enable')
  await cdp.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false })

  console.log('[1/3] 导航与构建入口')
  await cdp.goto(`${BASE}/market-intel`)
  await sleep(1800)
  let title = await cdp.eval('document.title')
  ok('页面标题为 PMWB', /PMWB|工作台/.test(title || ''), String(title))
  const hasNewChunk = await cdp.eval(`performance.getEntriesByType('resource').some(r => /MarketIntelView/.test(r.name))`)
  ok('入口加载市场资讯 chunk', hasNewChunk === true)

  console.log('[2/3] 菜单与真实数据')
  const menuText = await cdp.eval(`document.body.innerText`)
  const sideText = await cdp.eval(`(() => { const n=document.querySelector('.el-menu')||document.querySelector('.pm-sidebar')||document.querySelector('aside'); return n ? n.innerText : '' })()`)
  ok('侧栏出现「市场资讯」', (sideText || '').includes('市场资讯'), `sidebarLen=${(sideText||'').length}`)
  ok('页头出现四分类说明', (menuText || '').includes('政策') && (menuText || '').includes('规划'))
  for (const label of ['市场政策', '业务规划', '市场指标', '市场宣传']) {
    ok(`统计卡「${label}」存在`, (menuText || '').includes(label))
  }
  await sleep(1200)
  const rowCount = await cdp.eval(`document.querySelectorAll('.el-table__body tbody tr').length`)
  ok('列表渲染真实数据行', rowCount >= 2, `rows=${rowCount}`)
  const statNum = await cdp.eval(`(() => { const els=document.querySelectorAll('.mi-stat__num'); return els.length ? Math.max(...Array.from(els).map(e=>parseInt(e.textContent||'0')||0)) : 0 })()`)
  ok('统计数字来自真实库（>100）', statNum > 100, `max=${statNum}`)

  console.log('[3/3] 交互控件')
  const btnText = await cdp.eval(`Array.from(document.querySelectorAll('button')).map(b=>b.innerText).join('|')`)
  ok('存在增量采集按钮', (btnText || '').includes('增量采集'))
  ok('存在手工录入按钮', (btnText || '').includes('手工录入'))
  ok('存在按新口径重筛按钮', (btnText || '').includes('重筛存量'))
  const statusSelectText = await cdp.eval(`(() => { const els=document.querySelectorAll('.el-select'); for(const e of els){ if(e.innerText.includes('在用')||e.innerText.includes('状态')) return e.innerText } return '' })()`)
  ok('状态筛选默认「在用」', (statusSelectText || '').includes('在用'), `sel=${(statusSelectText||'').replace(/\n/g,' ').slice(0,40)}`)
  const subtitleText = await cdp.eval(`document.body.innerText`)
  ok('副标题标注外省对标口径', (subtitleText || '').includes('外省经验供对标'))
  ok('同步条明确区分在用/库内原始口径', (subtitleText || '').includes('库内原始') && (subtitleText || '').includes('含已排除'))
  // 层级下拉展开应含「外省对标」选项
  await cdp.eval(`(() => { const items=document.querySelectorAll('.el-form-item'); for(const it of items){ if(it.innerText.includes('层级')){ const s=it.querySelector('.el-select'); if(s){ s.click(); return true } } } return false })()`)
  await sleep(500)
  const dropdownText = await cdp.eval(`(() => { const ds=document.querySelectorAll('.el-select-dropdown'); let t=''; for(const d of ds){ const st=getComputedStyle(d); if(st.display!=='none'&&st.visibility!=='hidden') t+=d.innerText } return t })()`)
  ok('层级下拉含「外省对标」', (dropdownText || '').includes('外省对标'), `dd=${(dropdownText||'').replace(/\n/g,' ').slice(0,60)}`)
  await cdp.eval(`document.body.click()`)
  await cdp.eval(`(() => { const r=document.querySelector('.el-table__body tbody tr'); if(r) r.click(); return !!r })()`)
  await sleep(1000)
  const detailText = await cdp.eval(`document.body.innerText`)
  ok('详情抽屉展示原文分区', (detailText || '').includes('原文内容'))

  console.log('\n结果: %d PASS, %d FAIL', pass, fail)
  if (failures.length) { console.log('失败项: ' + failures.join(' / ')); process.exitCode = 1 }
} catch (e) {
  console.error('验证异常:', e.message)
  process.exitCode = 1
} finally {
  try { ws?.close() } catch {}
  try { chrome?.kill() } catch {}
}
