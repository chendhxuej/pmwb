/**
 * verify_meeting_row_actions.mjs —— 会议日程「日列表行内操作」真实 DOM 回归
 *
 * 覆盖：
 *   A1 日列表每行渲染「状态下拉 + ✉通知 + ✉纪要」三个按钮
 *   A2 状态下拉展示注册表全部状态，点选后调 PUT 更新并刷新列表
 *   A3 点「✉ 通知」直接打开邮件弹窗（无需先进详情抽屉），主题含【会议通知】
 *   A4 点「✉ 纪要」直接打开邮件弹窗，主题含【会议纪要】
 *   A5 全流程零 JS 异常；只打开邮件弹窗，绝不点击发送（邮件安全红线）
 *
 * 用法：node scripts/verify_meeting_row_actions.mjs [BASE]，BASE 默认 http://127.0.0.1:8000
 */
import { existsSync, readFileSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const BASE = process.argv[2] || 'http://127.0.0.1:8000'
const ENV_TXT = readFileSync(new URL('../backend/.env', import.meta.url), 'utf-8')
const USER = ENV_TXT.match(/^AUTH_USERNAME=(.*)$/m)?.[1]?.trim() || 'chendh'
const PASS = ENV_TXT.match(/^AUTH_PASSWORD=(.*)$/m)?.[1]?.trim() || ''

const results = []
const check = (name, cond, extra = '') => {
  results.push([name, !!cond, extra])
  console.log(`  ${cond ? '✅' : '❌'} ${name}${extra ? ' — ' + extra : ''}`)
}
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let createdId = null
let chrome = null
let profile = null

async function main() {
  const loginRes = await fetch(`${BASE}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ username: USER, password: PASS }),
  }).then((r) => r.json())
  if (loginRes.code !== 0) throw new Error('登录失败: ' + JSON.stringify(loginRes))
  const token = loginRes.data.token
  const H = { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }

  // 建今日临时会议，保证右栏「今日会议」有可操作行
  const today = new Date()
  const pad = (n) => String(n).padStart(2, '0')
  const todayStr = `${today.getFullYear()}-${pad(today.getMonth() + 1)}-${pad(today.getDate())}`
  const created = await fetch(`${BASE}/api/v1/meetings`, {
    method: 'POST',
    headers: H,
    body: JSON.stringify({
      meeting_id: `MEET-VERIFY-ROW-${Date.now()}`,
      title: '验证-日列表行内操作(可删)',
      meeting_type: '需求讨论',
      status: 'planned',
      start_time: `${todayStr} 16:30:00`,
      end_time: `${todayStr} 17:00:00`,
      host: '陈大海',
      attendees: [{ name: '陈大海', is_required: 1 }],
    }),
  }).then((r) => r.json())
  if (created.code !== 0) throw new Error('创建临时会议失败: ' + JSON.stringify(created))
  createdId = created.data.id
  console.log(`  准备：临时会议 id=${createdId} (${todayStr} 16:30)`)

  const CHROME = [
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  ].find(existsSync)
  if (!CHROME) throw new Error('Chrome/Edge not found')
  profile = await mkdtemp(join(tmpdir(), 'pmwb-meet-row-'))
  chrome = spawn(CHROME, [
    '--remote-debugging-port=9351',
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--headless=new',
    '--window-size=1600,1000',
    'about:blank',
  ], { stdio: 'ignore' })

  let wsUrl
  for (let i = 0; i < 40; i++) {
    try {
      const targets = await (await fetch('http://127.0.0.1:9351/json/list')).json()
      const page = targets.find((x) => x.type === 'page')
      if (page) { wsUrl = page.webSocketDebuggerUrl; break }
    } catch {}
    await sleep(400)
  }
  if (!wsUrl) throw new Error('CDP not reachable')
  const ws = new WebSocket(wsUrl)
  await new Promise((res, rej) => {
    ws.addEventListener('open', res, { once: true })
    ws.addEventListener('error', rej, { once: true })
  })
  let id = 0
  const pend = new Map()
  const jsErrors = []
  ws.addEventListener('message', (ev) => {
    const m = JSON.parse(ev.data)
    if (m.method === 'Runtime.exceptionThrown') {
      jsErrors.push((m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text || '').slice(0, 300))
    }
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id) }
  })
  const send = (method, params = {}) => new Promise((r) => {
    const i = ++id
    pend.set(i, r)
    ws.send(JSON.stringify({ id: i, method, params }))
  })
  const evalJs = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true })
    if (r.result?.exceptionDetails) throw new Error('page eval error: ' + JSON.stringify(r.result.exceptionDetails.exception?.description || r.result.exceptionDetails.text))
    return r.result?.result?.value
  }
  const nav = async (url) => {
    await send('Page.navigate', { url })
    for (let i = 0; i < 60; i++) {
      if (await evalJs(`document.readyState === 'complete'`)) break
      await sleep(300)
    }
    await sleep(600)
  }
  const waitFor = async (expr, ms = 10000) => {
    const end = Date.now() + ms
    while (Date.now() < end) {
      const v = await evalJs(expr)
      if (v) return v
      await sleep(300)
    }
    return null
  }

  await send('Page.enable')
  await send('Runtime.enable')
  await nav(`${BASE}/login`)
  await evalJs(`localStorage.setItem('pmwb_token', ${JSON.stringify(token)}); localStorage.setItem('pmwb_username', ${JSON.stringify(USER)}); true`)
  await nav(`${BASE}/meeting/list`)
  const loaded = await waitFor(`!!document.querySelector('.meeting-view .today-card .mt-row')`)
  check('A0 会议日程日列表加载', loaded)

  const rowInfo = await evalJs(`(() => {
    const rows = [...document.querySelectorAll('.today-card .mt-row')]
    const target = rows.find((r) => r.textContent.includes('验证-日列表行内操作'))
    if (!target) return { rowCount: rows.length, found: false }
    const acts = [...target.querySelectorAll('.mt-actions .mt-act')].map((b) => b.textContent.trim())
    return { rowCount: rows.length, found: true, acts, allRowsHaveActions: rows.every((r) => r.querySelectorAll('.mt-actions .mt-act').length === 3) }
  })()`)
  check('A1 每个会议行都有 3 个行内操作按钮', rowInfo.found && rowInfo.allRowsHaveActions, JSON.stringify(rowInfo))
  if (process.env.PMWB_SHOT) {
    const { writeFileSync } = await import('node:fs')
    const shot = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false })
    writeFileSync(process.env.PMWB_SHOT, Buffer.from(shot.result.data, 'base64'))
    console.log('  截图：' + process.env.PMWB_SHOT)
  }

  // A2 状态下拉：打开并选「已召开」
  const statusOpened = await evalJs(`(() => {
    const target = [...document.querySelectorAll('.today-card .mt-row')].find((r) => r.textContent.includes('验证-日列表行内操作'))
    target?.querySelector('.mt-act-status')?.click()
    return !!target
  })()`)
  await sleep(500)
  const statusOpts = await evalJs(`(() => {
    const pops = [...document.querySelectorAll('.el-dropdown__popper')]
    const visible = pops.find((p) => p.style.display !== 'none' && p.offsetParent !== null)
    return visible ? [...visible.querySelectorAll('.el-dropdown-menu__item')].map((x) => x.textContent.trim()) : []
  })()`)
  check('A2a 状态下拉含注册表状态', statusOpened && statusOpts.includes('已计划') && statusOpts.includes('已召开') && statusOpts.includes('已取消'), JSON.stringify(statusOpts))
  await evalJs(`(() => {
    const pops = [...document.querySelectorAll('.el-dropdown__popper')]
    const visible = pops.find((p) => p.style.display !== 'none' && p.offsetParent !== null)
    const item = [...(visible?.querySelectorAll('.el-dropdown-menu__item') || [])].find((x) => x.textContent.trim() === '已召开')
    item?.click()
    return !!item
  })()`)
  const statusChanged = await waitFor(`(() => {
    const target = [...document.querySelectorAll('.today-card .mt-row')].find((r) => r.textContent.includes('验证-日列表行内操作'))
    return target?.querySelector('.mt-act-status')?.textContent.includes('已召开')
  })()`)
  const detail = await fetch(`${BASE}/api/v1/meetings/${createdId}`, { headers: H }).then((r) => r.json())
  check('A2b 点选状态后落库并刷新行内显示', statusChanged && detail.data?.status === 'held', `backend=${detail.data?.status}`)

  // A3 通知邮件弹窗（不点发送）
  await evalJs(`(() => {
    const target = [...document.querySelectorAll('.today-card .mt-row')].find((r) => r.textContent.includes('验证-日列表行内操作'))
    return [...target.querySelectorAll('.mt-act')].find((b) => b.textContent.includes('通知'))?.click(), true
  })()`)
  const noticeDlg = await waitFor(`(() => {
    const d = [...document.querySelectorAll('.el-dialog')].find((x) => x.offsetParent !== null && x.textContent.includes('发送会议通知'))
    return !!d && (d.querySelector('input[placeholder="邮件主题"]')?.value || '').includes('【会议通知】')
  })()`)
  const drawerClosed = await evalJs(`!document.querySelector('.el-drawer.open')`)
  check('A3 「✉ 通知」直达通知邮件弹窗且未打开详情抽屉', noticeDlg && drawerClosed, `dlg=${noticeDlg}, drawerClosed=${drawerClosed}`)
  await evalJs(`(() => {
    const d = [...document.querySelectorAll('.el-dialog')].find((x) => x.offsetParent !== null && x.textContent.includes('发送会议通知'))
    return d?.querySelector('.el-dialog__headerbtn')?.click(), true
  })()`)
  await waitFor(`![...document.querySelectorAll('.el-dialog')].some((x) => x.offsetParent !== null && x.textContent.includes('发送会议通知'))`)

  // A4 纪要邮件弹窗（不点发送）
  await evalJs(`(() => {
    const target = [...document.querySelectorAll('.today-card .mt-row')].find((r) => r.textContent.includes('验证-日列表行内操作'))
    return [...target.querySelectorAll('.mt-act')].find((b) => b.textContent.includes('纪要'))?.click(), true
  })()`)
  const minutesDlg = await waitFor(`(() => {
    const d = [...document.querySelectorAll('.el-dialog')].find((x) => x.offsetParent !== null && x.textContent.includes('发送会议纪要'))
    return !!d && (d.querySelector('input[placeholder="邮件主题"]')?.value || '').includes('【会议纪要】')
  })()`)
  check('A4 「✉ 纪要」直达纪要邮件弹窗', minutesDlg)

  check('A5 零 JS 运行时异常', jsErrors.length === 0, jsErrors.join(' | '))
  ws.close()
  const failed = results.filter((r) => !r[1])
  console.log(`\n结果：${results.length - failed.length}/${results.length} 通过`)
  if (failed.length) process.exitCode = 1
}

main()
  .catch((e) => { console.error('❌ 异常:', e.message); process.exitCode = 1 })
  .finally(async () => {
    if (chrome) chrome.kill()
    if (profile) await rm(profile, { recursive: true, force: true }).catch(() => {})
    if (createdId) {
      try {
        const env = readFileSync(new URL('../backend/.env', import.meta.url), 'utf-8')
        const u = env.match(/^AUTH_USERNAME=(.*)$/m)?.[1]?.trim() || 'chendh'
        const p = env.match(/^AUTH_PASSWORD=(.*)$/m)?.[1]?.trim() || ''
        const lr = await fetch(`${BASE}/api/v1/auth/login`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ username: u, password: p }),
        }).then((r) => r.json())
        await fetch(`${BASE}/api/v1/meetings/${createdId}`, {
          method: 'DELETE',
          headers: { Authorization: `Bearer ${lr.data.token}` },
        })
        console.log(`  清理：临时会议 id=${createdId} 已删除`)
      } catch (e) { console.warn('  清理失败:', e.message) }
    }
  })
