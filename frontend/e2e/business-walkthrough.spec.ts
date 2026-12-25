import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const SHOTS = path.resolve(process.cwd(), '..', 'docs', 'verification', 'screenshots')

test('数据中台业务链路与现代 MCP 2026-07-28 端到端验收', async ({ page }) => {
  fs.mkdirSync(SHOTS, { recursive: true })
  await page.setViewportSize({ width: 1440, height: 900 })

  const pageErrors: string[] = []
  const serverErrors: string[] = []
  page.on('pageerror', (e) => pageErrors.push(e.message))
  page.on('response', (res) => {
    if (res.status() >= 500) {
      serverErrors.push(`${res.status()} ${res.url()}`)
    }
  })

  // 1. 管理员登录进入数据中台工作台
  await page.goto('/staff/login')
  await page.getByRole('button', { name: '进入数据中台' }).click()
  await page.getByRole('heading', { name: '数据中台工作台' }).waitFor()
  await page.waitForTimeout(800)

  const bodyText = await page.locator('body').innerText()
  expect(bodyText).toContain('MCP 2026-07-28')
  expect(bodyText).toContain('Rust v0.2.0')
  expect(bodyText).not.toContain('2025-03-26')
  await page.screenshot({ path: path.join(SHOTS, 'hub-workbench.png'), fullPage: false })

  // 打开 Agent 调用与 MCP 链路透视抽屉
  await page.getByRole('button', { name: /安全护栏与网关/ }).click()
  await page.getByText('Agent 对话回复与 MCP 链路透视').waitFor()
  await page.waitForTimeout(600)
  await page.screenshot({ path: path.join(SHOTS, 'hub-trace-drawer.png'), fullPage: false })
  await page.getByRole('button', { name: '关闭对话透视抽屉' }).click()

  // 2. 知识检索：先查「根管治疗」再查不存在词，验证追踪与结果独立更新
  await page.goto('/?page=knowledge&tab=search')
  await page.locator('main').waitFor()
  await page.waitForTimeout(500)
  const searchInput = page.locator('main input[type="text"], main input[type="search"]').first()
  await searchInput.fill('根管治疗')
  await searchInput.press('Enter')
  await expect(page.getByText('正在执行检索与权威溯源查询')).toBeHidden({ timeout: 15000 })
  await page.waitForTimeout(300)
  const firstResultText = await page.locator('main').innerText()
  expect(firstResultText).toContain('根管')
  await page.screenshot({ path: path.join(SHOTS, 'hub-knowledge-search.png'), fullPage: false })

  await searchInput.fill('不存在火星牙科词xyz999')
  await searchInput.press('Enter')
  await expect(page.getByText('正在执行检索与权威溯源查询')).toBeHidden({ timeout: 15000 })
  await page.waitForTimeout(300)
  const secondResultText = await page.locator('main').innerText()
  expect(secondResultText).not.toEqual(firstResultText)
  await page.screenshot({ path: path.join(SHOTS, 'hub-knowledge-refusal.png'), fullPage: false })

  // 3. 自动清洗记录三栏解剖视图
  await page.goto('/?page=review')
  await page.locator('main').waitFor()
  await page.waitForTimeout(900)
  await expect(page.getByRole('heading', { name: '自动清洗记录' })).toBeVisible()
  await page.screenshot({ path: path.join(SHOTS, 'hub-cleaning-review.png'), fullPage: false })

  // 4. 患者列表与 3D 牙位数字孪生
  await page.goto('/?page=patients')
  await page.locator('main').waitFor()
  await page.waitForTimeout(900)
  await page.screenshot({ path: path.join(SHOTS, 'hub-patients.png'), fullPage: false })

  // 5. 测试与诊断：核对现代 MCP 发现配置与探测（无旧 initialize 握手文案）
  await page.goto('/?page=diagnostics')
  await page.locator('main').waitFor()
  await page.waitForTimeout(800)
  const diagText = await page.locator('main').innerText()
  expect(diagText).not.toContain('2025-03-26')
  await page.screenshot({ path: path.join(SHOTS, 'hub-diagnostics.png'), fullPage: false })

  expect(pageErrors).toEqual([])
  expect(serverErrors).toEqual([])
})

test('中台按目标 ID 搜索命中、选中患者请求一致及四档宽度换行与不遮挡验收', async ({ page }) => {
  fs.mkdirSync(SHOTS, { recursive: true })
  const pageErrors: string[] = []
  const serverErrors: string[] = []
  page.on('pageerror', (e) => pageErrors.push(e.message))
  page.on('response', (res) => {
    if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`)
  })

  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/staff/login')
  await page.getByRole('button', { name: '进入数据中台' }).click()
  await page.getByRole('heading', { name: '数据中台工作台' }).waitFor()

  // 1. 捕获患者列表真实数据，挑选明确目标 ID 做搜索验证
  const listPromise = page.waitForResponse(
    (res) => res.url().includes('/governance/patients') && !res.url().includes('/dental-twin') && res.request().method() === 'GET' && res.status() === 200,
  )
  await page.goto('/?page=patients')
  const listResp = await listPromise
  const listJson = await listResp.json()
  const dirItems: Array<{ patient_uuid: string; display_name?: string; patient_code?: string; external_code?: string }> = listJson.items || []
  expect(dirItems.length).toBeGreaterThan(0)
  const target = dirItems[Math.min(1, dirItems.length - 1)]
  const targetUuid = String(target.patient_uuid)
  const searchToken = String(target.patient_code || target.external_code || targetUuid.slice(-8))

  // 在搜索框输入目标 ID，校验请求参数和返回列表精准命中目标 patient_uuid
  const searchInput = page.locator('main input[type="text"], main input[type="search"]').first()
  const searchRespPromise = page.waitForResponse(
    (res) => res.url().includes('/governance/patients') && res.url().includes(encodeURIComponent(searchToken)) && res.status() === 200,
  )
  await searchInput.fill(searchToken)
  const searchResp = await searchRespPromise
  const searchJson = await searchResp.json()
  const matchedIds = (searchJson.items || []).map((x: { patient_uuid: string }) => String(x.patient_uuid))
  expect(matchedIds).toContain(targetUuid)
  await page.waitForTimeout(400)

  // 点击打开该目标患者，核对实际发出的患者详情请求 UUID 与选中目标 100% 一致
  const detailReqPromise = page.waitForRequest(
    (req) => req.url().includes(`/governance/patients/${targetUuid}`) && req.method() === 'GET',
  )
  const targetRow = page.locator('main button, main tr, main [role="button"]').filter({ hasText: searchToken }).first()
  if ((await targetRow.count()) > 0) {
    await targetRow.click()
  } else {
    await page.locator('main tbody tr').first().click()
  }
  const detailReq = await detailReqPromise
  expect(detailReq.url()).toContain(targetUuid)
  await page.waitForTimeout(600)

  // 2. 四档宽度（1440 / 1280 / 1024 / 390）验证无水平溢出、长文换行与元素不遮挡
  for (const width of [1440, 1280, 1024, 390]) {
    await page.setViewportSize({ width, height: width === 390 ? 844 : 900 })
    await page.goto('/?page=review')
    await page.locator('main').waitFor()
    await page.waitForTimeout(550)
    const layoutMetrics = await page.evaluate(() => {
      const overflowPx = document.documentElement.scrollWidth - window.innerWidth
      const longParas = Array.from(document.querySelectorAll('main p, main pre, main blockquote')).filter(
        (el) => (el.textContent || '').trim().length > 24,
      )
      const clipped = longParas
        .map((el) => {
          const r = el.getBoundingClientRect()
          return { text: (el.textContent || '').slice(0, 20), sw: el.scrollWidth, cw: el.clientWidth, rightOver: r.right - window.innerWidth }
        })
        .filter((m) => m.cw > 0 && (m.sw > m.cw + 4 || m.rightOver > 4))
      return { overflowPx, clipped }
    })
    expect(layoutMetrics.overflowPx, `hub review overflow at ${width}`).toBeLessThanOrEqual(2)
    expect(layoutMetrics.clipped, `hub review long-text wrapping at ${width}`).toEqual([])
    await page.screenshot({ path: path.join(SHOTS, `hub-task6-review-${width}.png`), fullPage: false })
  }

  expect(pageErrors).toEqual([])
  expect(serverErrors).toEqual([])
})
