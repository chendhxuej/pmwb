/**
 * verify_extension_recipients.mjs —— 插件收件人分层选择 真实浏览器 DOM 回归
 *
 * 场景：全量同步人员中台后，默认只展示常用 SA（roleHint=SA），
 *       其他人员（含 DI、手工联系人）折叠按需展开；支持全量搜索、已选条、按上次发送预选。
 *
 * 验证方式：真实 Chrome 加载 popup/popup.html（file:// + chrome.* 桩），
 *   注入含 roleHint 的测试联系人后调用页面真实函数并断言 DOM。
 *
 * 用法：node scripts/verify_extension_recipients.mjs
 */
import { existsSync } from 'node:fs'
import { spawn } from 'node:child_process'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const POPUP_URL = 'file:///D:/' + encodeURIComponent('项目') + '/%E4%B8%AA%E4%BA%BA%E5%B7%A5%E4%BD%9C%E5%8F%B0%E7%B3%BB%E7%BB%9F/extension/popup/popup.html'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let pass = 0
let fail = 0
const ok = (name) => { pass++; console.log(`  ✅ ${name}`) }
const bad = (name, extra) => { fail++; console.log(`  ❌ ${name} — ${JSON.stringify(extra)}`) }
const check = (name, cond, extra) => cond ? ok(name) : bad(name, extra)

const CHROME_STUB = `
window.__pmwbStore = {};
window.chrome = {
  storage: {
    local: {
      async get(keys) {
        const out = {};
        if (typeof keys === 'string') keys = [keys];
        else if (!Array.isArray(keys)) keys = Object.keys(keys || {});
        for (const k of keys) if (k in window.__pmwbStore) out[k] = window.__pmwbStore[k];
        return out;
      },
      async set(obj) { Object.assign(window.__pmwbStore, obj); },
      async remove(keys) { for (const k of [].concat(keys)) delete window.__pmwbStore[k]; },
    },
  },
  runtime: { getURL: (p) => 'chrome-extension://stub/' + p },
  tabs: { async query() { return [{ url: 'http://example.invalid/' }] } },
};
true;
`

const TEST_CONTACTS = [
  { name: '吴雨霜', system: 'CRM', email: 'wu@example.com', roleHint: 'SA' },
  { name: '郑文东', system: 'CRM', email: 'zheng@example.com', roleHint: 'SA' },
  { name: '王辅松', system: '订单中心', email: 'wangfs@example.com', roleHint: 'SA' },
  { name: '秦新', system: '电子协议', email: 'qin@example.com', roleHint: 'SA' },
  { name: '陈增明', system: 'BOSS', email: 'chenzm@example.com', roleHint: 'SA' },
  { name: '汪成亮', system: '政企工作台', email: 'wangcl@example.com', roleHint: 'SA' },
  { name: '帅敏', system: 'DI', email: 'shuai@example.com', roleHint: '产品经理' },
  { name: '谢张', system: 'DI', email: 'xie@example.com', roleHint: '产品经理' },
  { name: '王姣', system: 'DI', email: 'wangjiao@example.com', roleHint: '组长' },
  { name: '陈体壮', system: '能运', email: 'chentz@example.com', roleHint: '' },
]

async function main() {
  const CHROME = [
    'C:/Program Files/Google/Chrome/Application/chrome.exe',
    'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  ].find(existsSync)
  if (!CHROME) throw new Error('Chrome/Edge not found')

  const profile = await mkdtemp(join(tmpdir(), 'pmwb-ext-rc-'))
  const chrome = spawn(CHROME, [
    '--remote-debugging-port=9346',
    `--user-data-dir=${profile}`,
    '--no-first-run',
    '--disable-web-security',
    '--disable-features=BlockInsecurePrivateNetworkRequests',
    'about:blank',
  ], { stdio: 'ignore' })

  try {
    let wsUrl
    for (let i = 0; i < 40; i++) {
      try {
        const targets = await (await fetch('http://127.0.0.1:9346/json/list')).json()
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
    ws.addEventListener('message', (ev) => {
      const m = JSON.parse(ev.data)
      if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id) }
    })
    const send = (method, params = {}) => new Promise((r) => {
      const i = ++id
      pend.set(i, r)
      ws.send(JSON.stringify({ id: i, method, params }))
    })
    const evalp = async (expr) => {
      const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
      if (r.result?.exceptionDetails) {
        throw new Error('page eval error: ' + JSON.stringify(r.result.exceptionDetails.exception?.description || '').slice(0, 300))
      }
      return r.result?.result?.value
    }

    await send('Page.enable')
    await send('Page.addScriptToEvaluateOnNewDocument', { source: CHROME_STUB })
    await send('Page.navigate', { url: POPUP_URL })
    await sleep(2500)

    const saOrgs = new Set(TEST_CONTACTS.filter((c) => c.roleHint === 'SA').map((c) => c.system)).size
    const saCnt = TEST_CONTACTS.filter((c) => c.roleHint === 'SA').length
    const otherCnt = TEST_CONTACTS.length - saCnt
    const init = await evalp(`(() => {
      window._cachedContacts = ${JSON.stringify(TEST_CONTACTS)};
      window._contactsFromDb = true;
      _selectedContactKeys.clear();
      _recipientUiState.keyword = '';
      _recipientUiState.othersExpanded = false;
      _recipientUiState.preselected = false;
      renderRecipientOptions(window._cachedContacts);
      return {
        saCards: document.querySelectorAll('.recipient-card-header').length,
        names: Array.from(document.querySelectorAll('.recipient-grid-name')).map(x => x.textContent),
        hasToggle: !!document.getElementById('btn-toggle-others'),
        toggleText: document.getElementById('btn-toggle-others')?.textContent || '',
        hasAllSa: !!document.getElementById('btn-select-all-sa'),
      };
    })()`)
    check(`默认只展示常用 SA 卡片（${saCnt} 人 / ${saOrgs} 组织）`,
      init.saCards === saOrgs && init.names.length === saCnt && !init.names.includes('帅敏'), init)
    check('其他人员折叠入口存在且标数量', init.hasToggle && init.toggleText.includes(`${otherCnt} 人`), init)
    check('全选 SA 按钮存在', init.hasAllSa, init)

    const expanded = await evalp(`(() => {
      document.getElementById('btn-toggle-others').click();
      return {
        names: Array.from(document.querySelectorAll('.recipient-grid-name')).map(x => x.textContent),
        toggleText: document.getElementById('btn-toggle-others')?.textContent || '',
      };
    })()`)
    check('展开后展示 DI 及手工联系人',
      expanded.names.includes('帅敏') && expanded.names.includes('谢张') && expanded.names.includes('陈体壮') && expanded.toggleText.includes('收起'), expanded)

    const searched = await evalp(`(() => {
      document.getElementById('btn-toggle-others').click(); // 收起
      const input = document.getElementById('recipient-search');
      input.value = '谢张';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      return {
        names: Array.from(document.querySelectorAll('.recipient-grid-name')).map(x => x.textContent),
        head: document.querySelector('.recipient-section-head')?.textContent || '',
      };
    })()`)
    check('搜索命中折叠区内的 DI 人员（谢张）',
      searched.names.length === 1 && searched.names[0] === '谢张' && searched.head.includes('搜索结果'), searched)

    const selected = await evalp(`(() => {
      document.querySelector('.recipient-grid-item').click();
      const afterSelect = {
        selectedCount: getSelectedRecipients().length,
        bar: document.getElementById('recipient-selected-bar').textContent,
        barVisible: document.getElementById('recipient-selected-bar').style.display === 'flex',
      };
      const input = document.getElementById('recipient-search');
      input.value = '';
      input.dispatchEvent(new Event('input', { bubbles: true }));
      afterSelect.afterClearSearch = getSelectedRecipients().length;
      afterSelect.barAfterClear = document.getElementById('recipient-selected-bar').textContent;
      document.querySelector('.recipient-chip').click();
      afterSelect.afterRemove = getSelectedRecipients().length;
      return afterSelect;
    })()`)
    check('勾选即时反映到已选条且跨搜索保持',
      selected.selectedCount === 1 && selected.barVisible && selected.bar.includes('谢张') &&
      selected.afterClearSearch === 1 && selected.barAfterClear.includes('谢张'), selected)
    check('点击已选 chip 可移除', selected.afterRemove === 0, selected)

    const allSa = await evalp(`(() => {
      document.getElementById('btn-select-all-sa').click();
      const n = getSelectedRecipients().length;
      const btnText = document.getElementById('btn-select-all-sa').textContent;
      document.getElementById('btn-select-all-sa').click();
      return { n, btnText, afterUncheck: getSelectedRecipients().length };
    })()`)
    check('全选 SA / 取消全选正常', allSa.n === saCnt && allSa.btnText === '取消全选' && allSa.afterUncheck === 0, allSa)

    const preselect = await evalp(`(async () => {
      _selectedContactKeys.clear();
      window.__pmwbStore.lastRecipientEmails = ['qin@example.com', 'wu@example.com'];
      await applyHistoryPreselect();
      return {
        names: getSelectedRecipients().map(x => x.name).sort(),
        bar: document.getElementById('recipient-selected-bar').textContent,
      };
    })()`)
    check('按上次发送预选并明示可取消',
      preselect.names.length === 2 && preselect.names.includes('秦新') && preselect.bar.includes('按上次发送预选'), preselect)

    const fallback = await evalp(`(() => {
      const legacy = ${JSON.stringify(TEST_CONTACTS.map(({ roleHint, ...rest }) => rest))};
      _selectedContactKeys.clear();
      _recipientUiState.keyword = '';
      _recipientUiState.othersExpanded = false;
      renderRecipientOptions(legacy);
      return {
        names: document.querySelectorAll('.recipient-grid-name').length,
        hasTip: !!document.querySelector('.recipient-fallback-tip'),
        hasToggle: !!document.getElementById('btn-toggle-others'),
        tip: document.querySelector('.recipient-fallback-tip')?.textContent || '',
      };
    })()`)
    check('旧后端无 roleHint 时降级平铺全部人员并提示重启',
      fallback.names === TEST_CONTACTS.length && fallback.hasTip && !fallback.hasToggle && fallback.tip.includes('重启'), fallback)

    console.log(`\n========== 结果: ${pass} PASS / ${fail} FAIL ==========`)
    process.exitCode = fail > 0 ? 1 : 0
  } finally {
    try { chrome.kill() } catch {}
    await rm(profile, { recursive: true, force: true }).catch(() => {})
    process.exit(process.exitCode || 0)
  }
}

main().catch((e) => { console.error('FATAL:', e.message); process.exit(1) })
