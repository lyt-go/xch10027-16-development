/**
 * 真实浏览器 UI 走查：在隔离栈（Vite :5174 → 后端 :8016，临时库）上，
 * 用 data-testid 驱动「站点登记缺项筛选 → 派补采单（重复派发幂等）→ 补采人领单 →
 * 提交 20℃ → 水质登记原班迟报 19℃ → 打开原补采单核对双记录/转向 → 水质时间轴核对
 * 采用 20、下午 21 不受影响 → 补采工作单独立路由」全流程，并截图留证。
 *
 * 运行（需要本机已安装 playwright 与 chromium 依赖库）：
 *   LD_LIBRARY_PATH=/tmp/pw-libs/root/usr/lib/aarch64-linux-gnu:/tmp/pw-libs/root/lib/aarch64-linux-gnu \
 *   node /workspace/scripts/ui_walkthrough.mjs
 */
import { chromium } from '/tmp/pw-tool/node_modules/playwright/index.mjs'

const BASE = process.env.UI_BASE ?? 'http://127.0.0.1:5174'
const EXE = '/tmp/pw-browsers/chromium_headless_shell-1255/chrome-headless-shell-linux-arm64/chrome-headless-shell'
const SHOT_DIR = '/tmp/ui-shots'

let pass = 0
let fail = 0
const consoleErrors = []
const pageErrors = []

function check(name, condition, detail = '') {
  if (condition) {
    pass += 1
    console.log(`  ✅ ${name}`)
  } else {
    fail += 1
    console.log(`  ❌ ${name} ${detail}`)
  }
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function main() {
  const browser = await chromium.launch({ executablePath: EXE, headless: true, args: ['--no-sandbox'] })
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 } })
  const page = await context.newPage()
  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })
  page.on('pageerror', (err) => pageErrors.push(String(err)))

  // ── 1. 站点登记页：缺项面板自动查出 stat_a61 上午水温空缺 ──
  console.log('\n[UI-1] 打开站点登记页，等待缺项面板')
  await page.goto(`${BASE}/station_register`, { waitUntil: 'networkidle' })
  await page.waitForSelector('[data-testid="supplement-panel"]', { timeout: 15000 })
  await page.waitForSelector('[data-testid="gap-result"]', { timeout: 15000 })
  await page.waitForSelector('tr[data-gap-key]', { timeout: 15000 })

  const morningRow = page.locator('tr[data-gap-key]').filter({ hasText: '上午' }).first()
  await morningRow.waitFor({ timeout: 10000 })
  check('上午缺口行 data-status=空缺', (await morningRow.getAttribute('data-status')) === '空缺')
  check('缺项表单默认站点 stat_a61', (await page.inputValue('[data-testid="gap-station"]')) === 'stat_a61')
  check('缺项表单默认时段 上午', (await page.inputValue('[data-testid="gap-slot"]')) === '上午')
  check('上午行有「派补采单」按钮', await morningRow.locator('[data-testid="gap-dispatch"]').count() === 1)
  await page.screenshot({ path: `${SHOT_DIR}/01-station-gap.png`, fullPage: true })

  // ── 2. 点击派发；再用浏览器内 fetch 重复派发一次，验证幂等 ──
  console.log('\n[UI-2] 派发补采工作单并重复派发')
  await morningRow.locator('[data-testid="gap-dispatch"]').click()
  await page.waitForSelector('[data-testid="order-list"] tr[data-status="已派发"]', { timeout: 15000 })
  const orderRow = page.locator('[data-testid="order-list"] tr[data-testid^="order-row-"]').first()
  const orderTestId = await orderRow.getAttribute('data-testid')
  const orderId = Number(orderTestId.replace('order-row-', ''))
  check('工单清单出现 1 张已派发工单', orderId > 0, orderTestId)
  const orderNoText = await orderRow.locator('button.link').first().textContent()
  const orderNo = (orderNoText || '').trim()
  check('工单号形如 BC-日期-序号', /^BC\d{8}-\d{4}$/.test(orderNo), orderNo)
  await page.waitForFunction(
    (id) => document.querySelector(`[data-testid="gap-open-order-${id}"]`) !== null
      || document.querySelector(`[data-testid="gap-view-active-${id}"]`) !== null,
    orderId,
    { timeout: 10000 },
  )
  check('缺项表已关联新工单（行内出现打开工单入口）', true)

  // 重复派发（同一缺口）——经浏览器同源请求打后端，应返回同一工单
  const dup = await page.evaluate(async () => {
    const res = await fetch('/api/supplement/orders', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ station: 'stat_a61', date: '2026-12-03', slot: '上午', item: '水温' }),
    })
    return res.json()
  })
  check('重复派发 ok 且 duplicated=true', dup.ok === true && dup.duplicated === true, JSON.stringify(dup).slice(0, 200))
  check('重复派发返回同一工单 id', dup.order?.id === orderId, `${dup.order?.id} vs ${orderId}`)
  const orderCount = await page.locator('[data-testid="order-list"] tbody tr').count()
  check('工单清单仍只有 1 行（筛选无状态时）', orderCount === 1, `rows=${orderCount}`)
  await page.screenshot({ path: `${SHOT_DIR}/02-order-dispatched.png`, fullPage: true })

  // ── 3. 打开原补采单 → 领单 ──
  console.log('\n[UI-3] 打开工单并由补采人领单')
  await page.click(`[data-testid="order-open-${orderId}"]`)
  await page.waitForSelector('[data-testid="order-detail-modal"]', { timeout: 10000 })
  await page.waitForSelector(`[data-testid="order-assignee-${orderId}"]`, { timeout: 10000 })
  check('弹窗状态徽标为 已派发', (await page.textContent('[data-testid="order-detail-status"]'))?.includes('已派发'))
  await page.fill(`[data-testid="order-assignee-${orderId}"]`, '补采人')
  await page.click(`[data-testid="order-claim-${orderId}"]`)
  await page.waitForSelector('[data-testid="submit-box"]', { timeout: 10000 })
  check('领单后出现补采提交区', await page.locator('[data-testid="submit-box"]').count() === 1)
  check('状态徽标变为 已领单', (await page.textContent('[data-testid="order-detail-status"]'))?.includes('已领单'))
  check('领单反馈消息', (await page.textContent('[data-testid="order-action-message"]'))?.includes('已领取'))

  // ── 4. 已领单的人提交补采 20 度（输入裸 20，验证归一为 20℃）──
  console.log('\n[UI-4] 凭单提交补采 20')
  await page.fill(`[data-testid="order-reporter-${orderId}"]`, '补采人')
  await page.fill(`[data-testid="order-submit-value-${orderId}"]`, '20')
  await page.click(`[data-testid="order-submit-${orderId}"]`)
  await page.waitForSelector('[data-testid="order-closed-banner"]', { timeout: 15000 })
  const banner = await page.textContent('[data-testid="order-closed-banner"]')
  check('关闭横幅含采纳值 20℃', banner?.includes('20℃'), banner || '')
  check('关闭横幅指向采纳记录 #9（种子8条+本单1条）', banner?.includes('#9'), banner || '')
  await page.waitForSelector('[data-testid="order-detail-records"] [data-testid="order-record-9"]', { timeout: 10000 })
  const card9 = page.locator(`[data-testid="order-record-9"]`)
  check('补采记录 #9 徽标=已采纳', (await card9.textContent())?.includes('已采纳'))
  check('补采记录 #9 显示 20℃', (await card9.textContent())?.includes('20℃'))
  await page.screenshot({ path: `${SHOT_DIR}/03-order-adopted20.png`, fullPage: true })
  await page.click('[data-testid="order-detail-close"]')
  await page.waitForSelector('[data-testid="order-detail-modal"]', { state: 'detached' })

  // ── 5. 水质监测页：原班通过通用登记入口迟报同窗 19 度 ──
  console.log('\n[UI-5] 水质监测页登记原班迟报 19℃')
  await page.goto(`${BASE}/water_quality`, { waitUntil: 'networkidle' })
  await page.waitForSelector('[data-testid="gap-timeline-panel"]', { timeout: 15000 })
  await page.waitForSelector('[data-testid="timeline-result"]', { timeout: 15000 })
  await page.click('[data-testid="open-create"]')
  await page.waitForSelector('[data-testid="create-modal"]', { timeout: 10000 })
  await page.fill('[data-testid="create-监测站点"]', 'stat_a61')
  await page.fill('[data-testid="create-水温读数"]', '19℃')
  await page.fill('[data-testid="create-盐度读数"]', '31.7psu')
  await page.fill('[data-testid="create-监测时间"]', '2026-12-03 09:00')
  await page.click('[data-testid="submit-create"]')
  await page.waitForSelector('[data-testid="create-modal"]', { state: 'detached', timeout: 15000 })
  await page.waitForSelector('[data-testid="row-10"]', { timeout: 15000 })
  const row10 = page.locator('[data-testid="row-10"]')
  const row10Text = await row10.textContent()
  check('水质列表出现迟报记录 #10（19℃）', row10Text?.includes('19℃') ?? false)
  check('#10 跨模块链接展示「未采用→转向」到工单与 #9/20℃',
    (row10Text || '').includes('转向') && (row10Text || '').includes('#9') && (row10Text || '').includes(orderNo),
    (row10Text || '').slice(0, 400))
  await page.screenshot({ path: `${SHOT_DIR}/04-water-quality-late19.png`, fullPage: true })

  // 刷新时间轴，让刚到的 19 进入原始记录与转向标注（等待刷新后的 #10 渲染）
  await page.click('[data-testid="timeline-query"]')
  await page.waitForSelector('[data-testid="timeline-slot-上午"] [data-testid="timeline-raw-10"]', { timeout: 15000 })
  await page.waitForFunction(() => {
    const el = document.querySelector('[data-testid="timeline-slot-上午"]')
    return el && el.getAttribute('data-value') === '20℃' && (el.textContent || '').includes('记录#9')
  }, { timeout: 15000 })

  // ── 6. 水质时间轴核对：上午只采 20、19 转向；下午 21 不受影响 ──
  console.log('\n[UI-6] 核对水质时间轴')
  const am = page.locator('[data-testid="timeline-slot-上午"]')
  const pm = page.locator('[data-testid="timeline-slot-下午"]')
  check('上午时段 data-value=20℃（只计采纳份）', (await am.getAttribute('data-value')) === '20℃')
  const amText = await am.textContent()
  check('上午原始记录同时含 #9(20) 与 #10(19)', amText?.includes('#9') && amText?.includes('#10'), (amText || '').slice(0, 500))
  check('上午 #10 标注未采用·转向到 #9/20℃', amText?.includes('未采用·转向') && amText?.includes('记录#9') && amText?.includes('20℃'))
  check('下午时段 data-value=21℃（不受上午补采影响）', (await pm.getAttribute('data-value')) === '21℃', await pm.getAttribute('data-value'))
  check('下午原始记录为种子 #8（21℃）', (await pm.textContent())?.includes('#8') ?? false)
  const chartValues = await page.locator('[data-testid="timeline-chart"] .gt-bar-value').allTextContents()
  check('柱状序列只含采纳值（上午20、下午21，无19）', chartValues.includes('20') && chartValues.includes('21') && !chartValues.includes('19'),
    JSON.stringify(chartValues))
  await page.screenshot({ path: `${SHOT_DIR}/05-gap-timeline.png`, fullPage: true })

  // ── 7. 独立补采工作单路由 + 原单双记录复核 ──
  console.log('\n[UI-7] /supplement-orders 独立工作台与原补采单复核')
  await page.goto(`${BASE}/supplement-orders`, { waitUntil: 'networkidle' })
  await page.waitForSelector('[data-testid="supplement-orders-page"]', { timeout: 15000 })
  await page.waitForSelector(`[data-testid="order-row-${orderId}"]`, { timeout: 15000 })
  check('补采工作单独立路由可打开且列出原单', true)
  await page.click(`[data-testid="order-open-${orderId}"]`)
  await page.waitForSelector('[data-testid="order-detail-modal"]', { timeout: 10000 })
  const recordsBox = page.locator('[data-testid="order-detail-records"]')
  await recordsBox.waitFor()
  check('工单内两份关联记录卡片', await recordsBox.locator('[data-testid^="order-record-"]').count() === 2)
  const card10 = page.locator(`[data-testid="order-record-10"]`)
  const card10Text = await card10.textContent()
  check('原班19记录卡片徽标=未采用·转向', card10Text?.includes('未采用·转向') ?? false)
  check('19卡片可见转向工单与对应记录 #9（20℃）',
    card10Text?.includes(orderNo) && card10Text?.includes('#9') && card10Text?.includes('20℃'),
    (card10Text || '').slice(0, 500))
  const eventsText = await page.textContent('[data-testid="order-events"]')
  check('事件流含派发/领单/采纳/迟报转向',
    ['派发', '领单', '提交补采并采纳', '迟报记录转向'].every((t) => eventsText?.includes(t)),
    (eventsText || '').slice(0, 600))
  await page.screenshot({ path: `${SHOT_DIR}/06-order-both-records.png`, fullPage: true })
  await page.click('[data-testid="order-detail-close"]')

  // 导航入口
  await page.goto(`${BASE}/station_register`, { waitUntil: 'networkidle' })
  await page.waitForSelector('[data-testid="nav-supplement-orders"]', { timeout: 10000 })
  await page.click('[data-testid="nav-supplement-orders"]')
  await page.waitForURL('**/supplement-orders', { timeout: 10000 })
  check('侧栏「补采工作单」导航可达独立页', page.url().includes('/supplement-orders'), page.url())

  // ── 8. 控制台健康度 ──
  await sleep(500)
  const meaningfulErrors = consoleErrors.filter((t) => !/favicon|vite\.svg|Failed to load resource.*404/i.test(t))
  check('无未捕获页面异常', pageErrors.length === 0, pageErrors.join(' | '))
  check('无意外控制台错误', meaningfulErrors.length === 0, meaningfulErrors.slice(0, 5).join(' | '))
  if (consoleErrors.length) console.log('  （控制台 error 原文，含可能的静态资源 404）:\n   - ' + consoleErrors.join('\n   - ').slice(0, 800))

  await browser.close()
  console.log(`\n== UI 走查结果：${pass} 通过 / ${fail} 失败；截图见 ${SHOT_DIR} ==`)
  process.exit(fail ? 1 : 0)
}

main().catch((err) => {
  console.error('UI 走查脚本异常:', err)
  process.exit(2)
})
